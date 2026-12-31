import unittest

from app.srs import compare_requirements, extract_locally, normalize_requirements


class SrsExtractionTests(unittest.TestCase):
    def test_extracts_more_than_twenty_numbered_requirements(self):
        source = "\n".join(
            f"REQ-{index:03d}: The system shall support feature number {index}."
            for index in range(1, 26)
        )

        requirements = extract_locally(source)

        self.assertEqual(len(requirements), 25)
        self.assertEqual(requirements[0]["id"], "REQ-001")
        self.assertEqual(requirements[-1]["id"], "REQ-025")

    def test_rejects_duplicate_ids_in_local_srs(self):
        with self.assertRaisesRegex(ValueError, "Duplicate requirement ID"):
            extract_locally("FR-001: The system shall create a report.\nFR-001: The system shall send a report.")

    def test_compares_added_changed_removed_and_unchanged_requirements(self):
        old = [
            {"id": "FR-001", "text": "The system shall save drafts.", "acceptance_criteria": []},
            {"id": "FR-002", "text": "The system shall export reports.", "acceptance_criteria": []},
            {"id": "FR-003", "text": "The system shall show status.", "acceptance_criteria": []},
        ]
        new = [
            {"id": "FR-001", "text": "The system shall save drafts.", "acceptance_criteria": []},
            {"id": "FR-002", "text": "The system shall export CSV reports.", "acceptance_criteria": []},
            {"id": "FR-004", "text": "The system shall search records.", "acceptance_criteria": []},
        ]

        changes = {item["id"]: item["status"] for item in compare_requirements(old, new)}

        self.assertEqual(
            changes,
            {
                "FR-001": "unchanged",
                "FR-002": "changed",
                "FR-004": "added",
                "FR-003": "removed",
            },
        )

    def test_acceptance_criteria_only_change_is_marked_changed(self):
        old = [
            {
                "id": "FR-001",
                "text": "The system shall save drafts.",
                "acceptance_criteria": ["A draft is stored."],
            }
        ]
        new = [
            {
                "id": "FR-001",
                "text": "The system shall save drafts.",
                "acceptance_criteria": ["A draft can be reopened."],
            }
        ]

        changes = compare_requirements(old, new)

        self.assertEqual(changes[0]["status"], "changed")

    def test_normalizes_ai_requirements_and_rejects_duplicate_ids(self):
        normalized = normalize_requirements(
            [{"id": "fr-1", "text": "The system shall save drafts.", "acceptance_criteria": ["Saved"]}]
        )
        self.assertEqual(normalized[0]["id"], "FR-1")
        self.assertEqual(normalized[0]["acceptance_criteria"], ["Saved"])
        with self.assertRaisesRegex(ValueError, "duplicate ID"):
            normalize_requirements(
                [
                    {"id": "FR-1", "text": "The system shall save drafts.", "acceptance_criteria": []},
                    {"id": "FR-1", "text": "The system shall send reports.", "acceptance_criteria": []},
                ]
            )

    def test_extracts_multi_segment_ids_and_short_title_continuations(self):
        source = (
            "REQ-CUS-1: The system shall allow customers to register.\n"
            "REQ-TAILOR-2: The system shall allow tailors to send quotations.\n"
            "REQ-ORD-10: The system shall track orders.\n"
            "PERF-01: Response Time\n"
            "The system should load key screens within 3 to 5 seconds.\n"
            "Explanation: Keeps the interface responsive.\n"
        )

        requirements = extract_locally(source)

        self.assertEqual(
            [item["id"] for item in requirements],
            ["REQ-CUS-1", "REQ-TAILOR-2", "REQ-ORD-10", "PERF-01"],
        )
        self.assertIn("3 to 5 seconds", requirements[-1]["text"])


if __name__ == "__main__":
    unittest.main()
