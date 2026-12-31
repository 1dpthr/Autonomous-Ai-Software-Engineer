import importlib
import os
import unittest
from unittest.mock import patch

from app import settings


class LocalAgentSettingsTests(unittest.TestCase):
    def tearDown(self):
        importlib.reload(settings)

    def test_local_model_can_be_configured_for_backend_host(self):
        with patch.dict(
            os.environ,
            {
                "AISE_LOCAL_LLM_BASE_URL": "http://model-host:11434",
                "AISE_LOCAL_LLM_MODEL": "qwen3.5:4b",
            },
        ):
            importlib.reload(settings)

        self.assertEqual(settings.LOCAL_LLM_BASE_URL, "http://model-host:11434")
        self.assertEqual(settings.LOCAL_LLM_MODEL, "qwen3.5:4b")

    def test_github_token_is_read_from_backend_environment(self):
        with patch.dict(
            os.environ,
            {"GITHUB_TOKEN": "test-token"},
        ):
            importlib.reload(settings)

        self.assertEqual(settings.GITHUB_TOKEN, "test-token")

    def test_cloud_provider_settings_are_not_exposed(self):
        self.assertFalse(hasattr(settings, "API_KEY"))
        self.assertFalse(hasattr(settings, "LLM_BASE_URL"))


if __name__ == "__main__":
    unittest.main()
