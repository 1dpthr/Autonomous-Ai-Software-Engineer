import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.generation import (
    TRUSTED_WORKFLOW,
    _validate_ai_files,
    analyze_changes,
    analyze_changes_with_ai,
    apply_project_change,
    create_bundle,
    create_preview_html,
    extract_requirements_with_ai,
    generate_locally,
    generate_with_ai,
)
from app import store
from app.llm import ModelResponse


class GenerationTests(unittest.TestCase):
    def setUp(self):
        store.initialize()
        self.requirements = [
            {
                "id": "FR-001",
                "text": "The system shall save drafts.",
                "acceptance_criteria": ["A saved draft can be looked up."],
            }
        ]

    def test_local_project_contains_full_stack_and_release_workflow(self):
        files = generate_locally(self.requirements)

        self.assertIn("frontend/src/App.tsx", files)
        self.assertIn("frontend/preview.html", files)
        self.assertIn("backend/app.py", files)
        self.assertIn("tests/test_traceability.py", files)
        self.assertIn("release:", files[".github/workflows/ci.yml"])
        self.assertEqual(
            json.loads(files["traceability.json"])["FR-001"],
            [
                "requirements.json",
                "frontend/src/App.tsx",
                "frontend/preview.html",
                "backend/app.py",
                "tests/test_backend.py",
                "tests/test_traceability.py",
            ],
        )

    def test_generated_test_suite_runs(self):
        files = generate_locally(self.requirements)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for relative_path, content in files.items():
                target = root / relative_path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")

            result = subprocess.run(
                [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
            )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_rejects_path_traversal_and_ai_workflow_injection(self):
        with self.assertRaisesRegex(ValueError, "Unsafe generated file path"):
            _validate_ai_files({"files": {"../outside.py": "pass"}})
        with self.assertRaisesRegex(ValueError, "Unsafe generated file path"):
            _validate_ai_files({"files": {".github/workflows/injected.yml": "run: echo"}})

    def test_preview_template_escapes_requirement_content(self):
        requirement = {
            "id": "FR-001",
            "text": "<script>alert(1)</script>",
            "acceptance_criteria": [],
        }

        preview = create_preview_html([requirement])

        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", preview)
        self.assertNotIn("<script>alert(1)</script>", preview)

    @patch("app.generation.complete_json_local")
    def test_chat_change_merges_validated_files_and_returns_summary(self, complete):
        files = generate_locally(self.requirements)
        complete.return_value = ModelResponse(
            {
                "files": {
                    "frontend/src/style.css": "body { color: black; }",
                    "frontend/preview.html": "<html><body>Updated</body></html>",
                },
                "summary": "Updated the interface colors.",
            },
            "local",
        )

        updated, summary = apply_project_change(
            self.requirements, files, "Make the interface colors darker."
        )

        self.assertEqual(updated["frontend/src/style.css"], "body { color: black; }")
        self.assertEqual(updated["requirements.json"], files["requirements.json"])
        self.assertEqual(summary, "Updated the interface colors.")

    def test_changed_requirement_reports_affected_generated_files(self):
        files = generate_locally(self.requirements)
        changes = analyze_changes(
            [
                {
                    "id": "FR-001",
                    "text": "The system shall save drafts and reports.",
                    "acceptance_criteria": [],
                    "status": "changed",
                }
            ],
            files,
        )

        self.assertEqual(
            changes[0]["affected_files"],
            [
                "backend/app.py",
                "frontend/preview.html",
                "frontend/src/App.tsx",
                "requirements.json",
                "tests/test_backend.py",
                "tests/test_traceability.py",
            ],
        )

    def test_export_is_a_valid_zip_with_project_files(self):
        project = {
            "name": "Sample project",
            "generated_files": generate_locally(self.requirements),
        }

        bundle = create_bundle(project)

        self.assertTrue(bundle.startswith(b"PK"))
        self.assertIn("Test and publish project", TRUSTED_WORKFLOW)

    @patch("app.generation.complete_json")
    def test_ai_impact_analysis_only_accepts_existing_project_paths(self, complete):
        files = generate_locally(self.requirements)
        complete.return_value = ModelResponse(
            {
                "impacts": [
                    {
                        "id": "FR-001",
                        "affected_files": ["backend/app.py", "tests/test_traceability.py"],
                        "reason": "The API and requirement behavior changed.",
                        "recommended_tests": ["Verify changed draft behavior."],
                    }
                ]
            },
            "local",
        )
        changes = [
            {
                "id": "FR-001",
                "text": "The system shall save drafts and reports.",
                "acceptance_criteria": [],
                "status": "changed",
            }
        ]

        result, provider, fallback_reason = analyze_changes_with_ai(changes, files)

        self.assertEqual(provider, "local")
        self.assertEqual(fallback_reason, "")
        self.assertEqual(result[0]["impact_method"], "ai")
        self.assertEqual(
            result[0]["affected_files"],
            ["backend/app.py", "tests/test_traceability.py"],
        )
        complete.return_value.data["impacts"][0]["affected_files"] = ["outside.py"]
        with self.assertRaisesRegex(ValueError, "outside the project"):
            analyze_changes_with_ai(changes, files)

    @patch("app.generation.complete_json")
    def test_revision_extraction_receives_previous_requirements(self, complete):
        complete.return_value = ModelResponse(
            {"requirements": self.requirements}, "local"
        )
        previous = [
            {
                "id": "FR-001",
                "text": "The system shall store draft requests.",
                "acceptance_criteria": [],
            }
        ]

        result, provider, fallback_reason = extract_requirements_with_ai(
            "The system shall save drafts.", previous
        )

        self.assertEqual(provider, "local")
        self.assertEqual(fallback_reason, "")
        self.assertEqual(result[0]["id"], "FR-001")
        prompt = complete.call_args.args[1]
        self.assertIn("previous_requirements", prompt)

    @patch("app.generation.store.search_corpus", return_value=[])
    @patch("app.generation.complete_json_local")
    def test_local_generation_rejects_missing_required_stage_files(
        self, local, search_corpus
    ):
        local.return_value = ModelResponse(
            {"files": {"backend/app.py": "from fastapi import FastAPI\n"}},
            "local",
        )

        with self.assertRaisesRegex(ValueError, "omitted required files"):
            generate_with_ai(self.requirements)
        local.assert_called_once()

    @patch("app.generation.complete_json_local")
    @patch("app.generation.store.search_corpus", return_value=[])
    def test_local_generation_builds_backend_frontend_and_tests_in_stages(
        self, search_corpus, local
    ):
        local.side_effect = [
            ModelResponse(
                {
                    "files": {
                        "backend/app.py": "from fastapi import FastAPI\napp = FastAPI()\n",
                        "backend/requirements.txt": "fastapi>=0.115,<1\n",
                    }
                },
                "local",
            ),
            ModelResponse(
                {
                    "files": {
                        "frontend/index.html": "<div id='root'></div>",
                        "frontend/package.json": '{"scripts":{"build":"tsc"}}',
                        "frontend/src/App.tsx": "export default function App() { return <main />; }",
                        "frontend/src/main.tsx": "import App from './App';",
                        "frontend/src/style.css": "main { display: block; }",
                        "frontend/preview.html": "<html><body>Preview</body></html>",
                    }
                },
                "local",
            ),
            ModelResponse(
                {"files": {"tests/test_backend.py": "import unittest\n"}},
                "local",
            ),
        ]

        files, provider, fallback_reason = generate_with_ai(self.requirements)

        self.assertEqual(provider, "local")
        self.assertEqual(fallback_reason, "")
        self.assertIn("backend/app.py", files)
        self.assertIn("frontend/src/App.tsx", files)
        self.assertIn("tests/test_backend.py", files)
        self.assertEqual(local.call_count, 3)
        self.assertEqual(search_corpus.call_count, 1)

    def test_domain_spec_and_preview_reflect_project_name_roles_and_modules(self):
        requirements = [
            {"id": "REQ-CUS-1", "text": "The system shall allow customers to search tailors.", "acceptance_criteria": []},
            {"id": "REQ-ORD-1", "text": "The system shall allow customers to place orders.", "acceptance_criteria": []},
            {"id": "REQ-PAY-1", "text": "The system shall support 50% advance payment and Cash on Delivery.", "acceptance_criteria": []},
            {"id": "REQ-DEL-1", "text": "The system shall allow customers to track delivery status.", "acceptance_criteria": []},
            {"id": "REQ-ADM-1", "text": "The system shall provide an admin dashboard to approve tailors.", "acceptance_criteria": []},
        ]

        files = generate_locally(requirements, "Smart stitch Documentation 2.0 fnll....")
        preview = files["frontend/preview.html"]
        app_tsx = files["frontend/src/App.tsx"]
        backend_py = files["backend/app.py"]

        self.assertIn("Smart Stitch", preview)
        self.assertIn("Search &amp; Browse", preview)
        self.assertIn("Orders &amp; Workflow", preview)
        self.assertIn("Payments &amp; Billing", preview)
        self.assertIn("Delivery &amp; Tracking", preview)
        self.assertIn("Admin Dashboard", preview)
        self.assertIn("Customer", preview)
        self.assertIn("Tailor", preview)
        self.assertNotIn("REQ-CUS-1", preview)
        self.assertIn("Smart Stitch", app_tsx)
        self.assertIn("/api/items", backend_py)
        self.assertIn("tests/test_backend.py", files)


if __name__ == "__main__":
    unittest.main()
