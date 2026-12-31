import gzip
import json
import tempfile
import unittest
from pathlib import Path

from app.requirement_classifier import (
    FEATURE_BUCKETS,
    classify_requirements,
    classifier_status,
    feature_bucket,
)


class RequirementClassifierTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.model_path = Path(self.temporary_directory.name) / "model.json.gz"
        bucket = feature_bucket("validate")
        model = {
            "feature_buckets": FEATURE_BUCKETS,
            "labels": ["1.1.1"],
            "label_names": {"1.1.1": "Input validation"},
            "log_priors": {"1.1.1": -2.0},
            "log_likelihood_ratios": {"1.1.1": {str(bucket): 5.0}},
            "decision_threshold": 0.5,
        }
        with gzip.open(self.model_path, "wt", encoding="utf-8") as model_file:
            json.dump(model, model_file)

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_classifier_adds_named_predictions(self):
        requirements = [{"id": "FR-001", "text": "Validate every email address."}]

        classified, status = classify_requirements(requirements, self.model_path)

        self.assertEqual(status, "ready")
        self.assertEqual(
            classified[0]["predicted_categories"],
            [{"code": "1.1.1", "name": "Input validation", "confidence": 0.9526}],
        )

    def test_missing_model_is_reported_without_changing_requirements(self):
        missing_path = self.model_path.with_name("missing.json.gz")
        requirements = [{"id": "FR-001", "text": "A test requirement."}]

        unchanged, status = classify_requirements(requirements, missing_path)

        self.assertEqual(status, "model_missing")
        self.assertEqual(unchanged, requirements)

    def test_invalid_model_has_non_ready_status(self):
        invalid_path = self.model_path.with_name("invalid.json.gz")
        with gzip.open(invalid_path, "wt", encoding="utf-8") as model_file:
            json.dump({}, model_file)

        self.assertEqual(classifier_status(invalid_path), "invalid_model")


if __name__ == "__main__":
    unittest.main()
