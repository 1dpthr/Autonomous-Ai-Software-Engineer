import tempfile
import unittest
from pathlib import Path

from app import store


class ProjectStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.original_data_dir = store.DATA_DIR
        self.original_database_path = store.DATABASE_PATH
        store.DATA_DIR = Path(self.temporary_directory.name)
        store.DATABASE_PATH = store.DATA_DIR / "test.sqlite3"
        store.initialize()
        self.requirements = [
            {
                "id": "FR-001",
                "text": "The system shall save drafts.",
                "acceptance_criteria": [],
            }
        ]

    def tearDown(self):
        store.DATA_DIR = self.original_data_dir
        store.DATABASE_PATH = self.original_database_path
        self.temporary_directory.cleanup()

    def test_approval_is_blocked_until_latest_revision_is_generated(self):
        project = store.create_project(
            "Example", "example.txt", "FR-001: The system shall save drafts.", self.requirements
        )
        with self.assertRaisesRegex(ValueError, "Generate files for the current SRS revision"):
            store.approve_project(project["id"])

        store.save_generated_files(
            project["id"],
            {"backend/app.py": "pass"},
            self.requirements,
            "local_template",
        )
        approved = store.approve_project(project["id"])
        self.assertTrue(approved["approved"])

    def test_srs_revision_invalidates_previous_approval(self):
        project = store.create_project(
            "Example", "example.txt", "FR-001: The system shall save drafts.", self.requirements
        )
        store.save_generated_files(
            project["id"],
            {"backend/app.py": "pass"},
            self.requirements,
            "local_template",
        )
        store.approve_project(project["id"])
        revised = [
            {
                "id": "FR-001",
                "text": "The system shall save drafts and reports.",
                "acceptance_criteria": [],
            }
        ]

        updated = store.update_revision(
            project["id"], "new.txt", "FR-001: The system shall save drafts and reports.",
            revised, [], "local_template", "",
        )

        self.assertFalse(updated["approved"])
        with self.assertRaisesRegex(ValueError, "Generate files for the current SRS revision"):
            store.approve_project(project["id"])


if __name__ == "__main__":
    unittest.main()
