import unittest
from unittest.mock import patch

from app.github import GitHubError, parse_repository, publish_project


class GitHubPublishingTests(unittest.TestCase):
    def test_accepts_repository_slug_and_https_url(self):
        self.assertEqual(parse_repository("octocat/samples"), ("octocat", "samples"))
        self.assertEqual(
            parse_repository("https://github.com/octocat/samples.git"),
            ("octocat", "samples"),
        )

    def test_rejects_non_github_urls_and_nested_paths(self):
        for repository in (
            "http://github.com/octocat/samples",
            "https://example.com/octocat/samples",
            "octocat/samples/tree/main",
        ):
            with self.subTest(repository=repository):
                with self.assertRaisesRegex(ValueError, "GitHub repository"):
                    parse_repository(repository)

    @patch(
        "app.github._request",
        side_effect=[
            {"default_branch": "main"},
            {"object": {"sha": "base-commit"}},
            {"tree": {"sha": "base-tree"}},
            {"sha": "new-tree"},
            {"sha": "new-commit"},
            {"ref": "refs/heads/aise/sample"},
            {
                "html_url": "https://github.com/octocat/samples/pull/42",
                "number": 42,
            },
        ],
    )
    def test_pushes_files_to_branch_and_opens_pull_request(self, request):
        result = publish_project(
            "octocat/samples",
            "Sample project",
            "12345678-abcd",
            {"backend/app.py": "app = None\n", "frontend/App.tsx": "export {};\n"},
        )

        self.assertEqual(result["repository"], "octocat/samples")
        self.assertEqual(result["base_branch"], "main")
        self.assertEqual(
            result["pull_request_url"],
            "https://github.com/octocat/samples/pull/42",
        )
        self.assertEqual(request.call_count, 7)
        tree_payload = request.call_args_list[3].args[2]
        self.assertEqual(tree_payload["base_tree"], "base-tree")
        self.assertEqual(
            {entry["path"] for entry in tree_payload["tree"]},
            {"backend/app.py", "frontend/App.tsx"},
        )
        pull_payload = request.call_args_list[-1].args[2]
        self.assertEqual(pull_payload["base"], "main")
        self.assertEqual(pull_payload["head"], result["branch"])

    @patch(
        "app.github._request",
        side_effect=[
            {"default_branch": "main"},
            {"object": {"sha": "base-commit"}},
            {"tree": {"sha": "base-tree"}},
            {"sha": "new-tree"},
            {"sha": "new-commit"},
            {},
            GitHubError("pull request permission denied"),
        ],
    )
    def test_reports_branch_when_pull_request_creation_fails(self, request):
        with self.assertRaisesRegex(
            GitHubError, "was pushed, but creating its pull request failed"
        ):
            publish_project(
                "octocat/samples",
                "Sample project",
                "12345678-abcd",
                {"backend/app.py": "app = None\n"},
            )

    def test_rejects_unsafe_generated_paths_before_github_calls(self):
        with patch("app.github._request") as request:
            with self.assertRaisesRegex(ValueError, "Unsafe generated file path"):
                publish_project(
                    "octocat/samples",
                    "Sample project",
                    "12345678-abcd",
                    {"../outside.py": "pass"},
                )
        request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
