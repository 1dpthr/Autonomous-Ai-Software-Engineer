import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException, UploadFile

from app import main, store
from app.llm import ProviderError


class LocalAgentApiTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.original_data_dir = store.DATA_DIR
        self.original_database_path = store.DATABASE_PATH
        store.DATA_DIR = Path(self.temporary_directory.name)
        store.DATABASE_PATH = store.DATA_DIR / "test.sqlite3"
        store.initialize()
        self.source = "FR-001: The system shall display a searchable project list."

    def tearDown(self):
        store.DATA_DIR = self.original_data_dir
        store.DATABASE_PATH = self.original_database_path
        self.temporary_directory.cleanup()

    def test_srs_upload_falls_back_to_local_parser_and_surfaces_reason(self):
        upload = UploadFile(
            filename="sample.txt",
            file=io.BytesIO(self.source.encode("utf-8")),
        )
        with patch(
            "app.main.extract_requirements_with_ai",
            side_effect=ProviderError("Ollama is not running"),
        ):
            project = main.create_project(upload)

        self.assertEqual(project["extraction_mode"], "local_template")
        self.assertIn("Ollama is not running", project["provider_notice"])
        self.assertEqual(project["requirements"][0]["id"], "FR-001")

    def test_requirement_classifier_annotations_are_included_in_extraction(self):
        requirements = [
            {
                "id": "FR-001",
                "text": "The system shall validate email addresses.",
                "acceptance_criteria": [],
            }
        ]
        categories = [{"code": "1.1.1", "name": "Input validation", "confidence": 0.9}]
        with patch(
            "app.main.extract_requirements_with_ai",
            return_value=(requirements, "local", ""),
        ), patch(
            "app.main.classify_requirements",
            return_value=([{**requirements[0], "predicted_categories": categories}], "ready"),
        ):
            extracted, mode, notice = main._extract_requirements("FR-001: Validate emails.")

        self.assertEqual(mode, "local_agent")
        self.assertEqual(extracted[0]["predicted_categories"], categories)
        self.assertEqual(notice, "")

    def test_public_project_hides_legacy_online_provider_errors(self):
        project = store.create_project(
            "Sample",
            "sample.txt",
            self.source,
            [],
            provider_notice="Cloud model quota was exhausted.",
        )

        public = main._public_project(project)

        self.assertNotIn("cloud", public["provider_notice"].casefold())
        self.assertIn("predates the current local generation workflow", public["provider_notice"])

    def test_generation_falls_back_to_local_template_with_notice(self):
        requirements = [
            {
                "id": "FR-001",
                "text": "The system shall display a searchable project list.",
                "acceptance_criteria": [],
            }
        ]
        project = store.create_project(
            "Sample", "sample.txt", self.source, requirements
        )
        with patch(
            "app.main.generate_with_ai",
            side_effect=ProviderError("Ollama is not running"),
        ):
            generated = main.generate_project(project["id"])

        self.assertEqual(generated["generation_mode"], "local_template")
        self.assertEqual(generated["generation_status"], "ready")
        self.assertIn("SRS-driven project app and UI preview were generated locally", generated["provider_notice"])
        self.assertIn("frontend/src/App.tsx", generated["generated_file_paths"])

    def test_preview_uses_sandbox_headers_and_storyboard_fallback(self):
        requirement = {
            "id": "FR-001",
            "text": "The system shall display a searchable project list.",
            "acceptance_criteria": [],
        }
        project = store.create_project(
            "Sample", "sample.txt", self.source, [requirement]
        )
        store.save_generated_files(
            project["id"],
            {"backend/app.py": "app = None"},
            [requirement],
            "local_template",
        )

        response = main.preview_project(project["id"])
        public = main._public_project(store.get_project(project["id"]))

        preview = response.body.decode("utf-8")
        self.assertNotIn("FR-001", preview)
        self.assertIn("01 Search &amp; Browse", preview)
        self.assertIn("searchable project list", preview.lower())
        self.assertIn("Search", preview)
        self.assertIn("default-src 'none'", response.headers["content-security-policy"])
        self.assertEqual(response.headers["x-content-type-options"], "nosniff")
        self.assertEqual(public["preview_mode"], "requirement_storyboard")

    def test_chat_change_saves_files_and_requires_new_approval(self):
        requirements = [
            {
                "id": "FR-001",
                "text": "The system shall display a searchable project list.",
                "acceptance_criteria": [],
            }
        ]
        created = store.create_project(
            "Sample", "sample.txt", self.source, requirements
        )
        files = {
            "frontend/preview.html": "<html><body>Old preview</body></html>",
            "frontend/src/App.tsx": "export default function App() { return null; }",
        }
        store.save_generated_files(created["id"], files, requirements, "local_agent")
        store.approve_project(created["id"])
        changed_files = {
            **files,
            "frontend/preview.html": "<html><body>New preview</body></html>",
        }

        with patch(
            "app.main.apply_project_change",
            return_value=(changed_files, "Updated the project preview."),
        ):
            result = main.chat_project(
                created["id"],
                main.ProjectChangeRequest(message="Update the preview."),
            )

        self.assertEqual(result["summary"], "Updated the project preview.")
        self.assertFalse(result["project"]["approved"])
        self.assertEqual(result["project"]["generation_status"], "ready")

    def test_corpus_index_worker_persists_failed_status(self):
        store.begin_dataset_index()
        with patch(
            "app.main.index_corpus",
            side_effect=ValueError("No SRS documents found."),
        ):
            with self.assertRaisesRegex(ValueError, "No SRS documents"):
                main._run_dataset_index()

        state = store.get_dataset_state()
        self.assertEqual(state["status"], "failed")
        self.assertEqual(state["last_error"], "No SRS documents found.")

    def test_github_publish_requires_approval(self):
        requirements = [
            {
                "id": "FR-001",
                "text": "The system shall display a searchable project list.",
                "acceptance_criteria": [],
            }
        ]
        created = store.create_project(
            "Sample", "sample.txt", self.source, requirements
        )
        store.save_generated_files(
            created["id"], {"backend/app.py": "app = None"}, requirements, "local_template"
        )

        with patch("app.main.GITHUB_TOKEN", "test-token"), patch(
            "app.main.publish_project_to_github"
        ) as publish:
            with self.assertRaises(HTTPException) as error:
                main.publish_project(
                    created["id"], main.PublishRequest(repository="owner/repo")
                )

        self.assertEqual(error.exception.status_code, 409)
        publish.assert_not_called()

    def test_github_publish_uses_approved_generated_version(self):
        requirements = [
            {
                "id": "FR-001",
                "text": "The system shall display a searchable project list.",
                "acceptance_criteria": [],
            }
        ]
        created = store.create_project(
            "Sample", "sample.txt", self.source, requirements
        )
        store.save_generated_files(
            created["id"], {"backend/app.py": "app = None"}, requirements, "local_template"
        )
        store.approve_project(created["id"])
        pull_request = {
            "repository": "owner/repo",
            "branch": "aise/sample",
            "base_branch": "main",
            "pull_request_url": "https://github.com/owner/repo/pull/1",
        }

        with patch("app.main.GITHUB_TOKEN", "test-token"), patch(
            "app.main.publish_project_to_github", return_value=pull_request
        ) as publish:
            result = main.publish_project(
                created["id"], main.PublishRequest(repository="owner/repo")
            )

        self.assertEqual(result, pull_request)
        publish.assert_called_once_with(
            "owner/repo", "Sample", created["id"], {"backend/app.py": "app = None"}
        )


if __name__ == "__main__":
    unittest.main()
