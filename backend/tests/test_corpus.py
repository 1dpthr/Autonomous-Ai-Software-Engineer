import tempfile
import unittest
from pathlib import Path

from app import corpus, store


class CorpusTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.original_data_dir = store.DATA_DIR
        self.original_database_path = store.DATABASE_PATH
        self.original_dataset_dir = corpus.DATASET_DIR
        root = Path(self.temporary_directory.name)
        store.DATA_DIR = root / "database"
        store.DATABASE_PATH = store.DATA_DIR / "test.sqlite3"
        corpus.DATASET_DIR = root / "srs-corpus"
        corpus.DATASET_DIR.mkdir()
        store.initialize()

    def tearDown(self):
        store.DATA_DIR = self.original_data_dir
        store.DATABASE_PATH = self.original_database_path
        corpus.DATASET_DIR = self.original_dataset_dir
        self.temporary_directory.cleanup()

    def test_indexes_srs_files_and_reports_unreadable_documents(self):
        (corpus.DATASET_DIR / "billing.md").write_text(
            "The billing service shall issue monthly invoices in local currency.",
            encoding="utf-8",
        )
        (corpus.DATASET_DIR / "users.txt").write_text(
            "The user portal shall let customers update profile details.",
            encoding="utf-8",
        )
        (corpus.DATASET_DIR / "broken.docx").write_bytes(b"not a valid DOCX")
        (corpus.DATASET_DIR / "ignored.csv").write_text("not an SRS", encoding="utf-8")

        result = corpus.index_corpus()
        matches = store.search_corpus("invoice local currency")

        self.assertEqual(result["document_count"], 2)
        self.assertEqual(result["skipped_count"], 1)
        self.assertEqual(result["error_details"][0].split(":")[0], "broken.docx")
        self.assertEqual(matches[0]["filename"], "billing.md")
        self.assertIn("[[local]]", matches[0]["excerpt"])

    def test_empty_reindex_does_not_replace_previous_corpus(self):
        store.replace_corpus(
            [("existing.md", "The service shall create invoices.")]
        )

        with self.assertRaisesRegex(ValueError, "No readable SRS documents"):
            store.replace_corpus([])

        self.assertEqual(
            store.search_corpus("invoices")[0]["filename"], "existing.md"
        )


if __name__ == "__main__":
    unittest.main()
