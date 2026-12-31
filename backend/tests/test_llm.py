import unittest
from unittest.mock import patch

from app.llm import ModelResponse, ProviderError, _parse_json_object, complete_json, complete_json_local


class LocalModelRoutingTests(unittest.TestCase):
    @patch("app.llm._call_local", return_value={"requirements": []})
    def test_complete_json_uses_local_agent_and_retrieved_examples(self, local):
        examples = [{"filename": "sample.md", "excerpt": "Example requirement."}]
        with patch("app.llm.LOCAL_AGENT_ENABLED", True):
            result = complete_json("system", "user", examples)

        self.assertEqual(result, ModelResponse({"requirements": []}, "local"))
        local.assert_called_once_with("system", "user", examples)

    @patch("app.llm._call_local", return_value={"files": {}})
    def test_explicit_local_generation_never_uses_cloud(self, local):
        with patch("app.llm.LOCAL_AGENT_ENABLED", True):
            result = complete_json_local("system", "user")

        self.assertEqual(result, ModelResponse({"files": {}}, "local"))
        local.assert_called_once_with("system", "user", [])

    @patch("app.llm._call_local", side_effect=ProviderError("Ollama is not running"))
    def test_local_model_errors_are_reported(self, local):
        with patch("app.llm.LOCAL_AGENT_ENABLED", True):
            with self.assertRaisesRegex(ProviderError, "Ollama is not running"):
                complete_json("system", "user")

        local.assert_called_once()

    def test_disabled_local_agent_reports_error(self):
        with patch("app.llm.LOCAL_AGENT_ENABLED", False):
            with self.assertRaisesRegex(ProviderError, "local agent is disabled"):
                complete_json("system", "user")

    def test_parse_json_object_handles_markdown_fences(self):
        parsed = _parse_json_object('```json\n{"files": {"a.py": "x = 1"}}\n```', "local Ollama")
        self.assertEqual(parsed, {"files": {"a.py": "x = 1"}})


if __name__ == "__main__":
    unittest.main()
