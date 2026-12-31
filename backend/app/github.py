import json
import re
import shutil
import subprocess
import zipfile
from io import BytesIO
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4

from .settings import GITHUB_TOKEN


class GitHubError(Exception):
    pass


def parse_repository(value: str) -> tuple[str, str]:
    candidate = value.strip()
    if candidate.startswith(("https://", "http://")):
        parsed = urlsplit(candidate)
        if parsed.scheme != "https" or parsed.netloc.lower() != "github.com":
            raise ValueError("Use a GitHub repository URL or owner/repository.")
        if parsed.query or parsed.fragment:
            raise ValueError("Repository URLs must not include query strings or fragments.")
        candidate = parsed.path.strip("/")
        if candidate.lower().endswith(".git"):
            candidate = candidate[:-4]

    parts = candidate.split("/")
    if (
        len(parts) != 2
        or not all(re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", part) for part in parts)
        or parts[0] in {".", ".."}
        or parts[1] in {".", ".."}
    ):
        raise ValueError("Enter a GitHub repository as owner/repository.")
    return parts[0], parts[1]


def build_bundle(files: dict[str, str], project_name: str) -> bytes:
    """Create the same ZIP package the UI download offers, for the gh CLI path."""
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(files):
            archive.writestr(f"{project_name}/{path}", files[path])
    return buffer.getvalue()


def _request(method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    if not GITHUB_TOKEN:
        raise GitHubError(
            "GitHub publishing is not configured. Set GITHUB_TOKEN in the backend environment, "
            "or authenticate the GitHub CLI with `gh auth login`."
        )
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = Request(
        f"https://api.github.com{path}",
        data=body,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {GITHUB_TOKEN}",
            "Content-Type": "application/json",
            "User-Agent": "AISE",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        method=method,
    )
    try:
        with urlopen(request, timeout=30) as response:
            result = json.loads(response.read())
    except HTTPError as error:
        try:
            response_body = json.loads(error.read(4096))
            detail = response_body.get("message", "GitHub rejected the request.")
        except (json.JSONDecodeError, AttributeError):
            detail = "GitHub rejected the request."
        safe_detail = str(detail).replace(GITHUB_TOKEN, "[redacted]")
        raise GitHubError(
            f"GitHub API request failed ({error.code}): {safe_detail}"
        ) from error
    except (URLError, TimeoutError) as error:
        raise GitHubError(f"Could not reach GitHub: {error}") from error
    except json.JSONDecodeError as error:
        raise GitHubError("GitHub returned an invalid JSON response.") from error
    if not isinstance(result, dict):
        raise GitHubError("GitHub returned an invalid response.")
    return result


def publish_project(
    repository: str,
    project_name: str,
    project_id: str,
    files: dict[str, str],
) -> dict[str, str]:
    owner, name = parse_repository(repository)
    if not files:
        raise ValueError("Generate project files before publishing.")
    if len(files) > 30:
        raise ValueError("A project may contain at most 30 generated files.")

    entries = []
    total_bytes = 0
    for raw_path, content in sorted(files.items()):
        path = PurePosixPath(raw_path)
        if (
            path.is_absolute()
            or not path.parts
            or any(part in {"", ".", ".."} for part in path.parts)
            or "\\" in raw_path
            or ":" in raw_path
            or not isinstance(content, str)
        ):
            raise ValueError(f"Unsafe generated file path: {raw_path}")
        total_bytes += len(content.encode("utf-8"))
        entries.append(
            {"path": path.as_posix(), "mode": "100644", "type": "blob", "content": content}
        )
    if total_bytes > 4 * 1024 * 1024:
        raise ValueError("Generated project files exceed the 4 MiB GitHub publishing limit.")

    safe_name = re.sub(r"[\r\n\x00-\x1f]+", " ", project_name).strip()[:120]
    safe_name = safe_name or "project"
    repository_path = f"/repos/{quote(owner)}/{quote(name)}"
    repo_data = _request("GET", repository_path)
    base_branch = repo_data.get("default_branch")
    if not isinstance(base_branch, str) or not base_branch:
        raise GitHubError("GitHub repository did not provide a default branch.")

    ref = _request(
        "GET",
        f"{repository_path}/git/ref/heads/{quote(base_branch, safe='')}",
    )
    base_sha = ref.get("object", {}).get("sha")
    if not isinstance(base_sha, str) or not base_sha:
        raise GitHubError("Could not resolve the repository's default branch.")
    base_commit = _request("GET", f"{repository_path}/git/commits/{quote(base_sha)}")
    base_tree = base_commit.get("tree", {}).get("sha")
    if not isinstance(base_tree, str) or not base_tree:
        raise GitHubError("Could not resolve the repository's current tree.")

    tree = _request(
        "POST",
        f"{repository_path}/git/trees",
        {"base_tree": base_tree, "tree": entries},
    )
    tree_sha = tree.get("sha")
    if not isinstance(tree_sha, str) or not tree_sha:
        raise GitHubError("GitHub did not create a project tree.")
    commit = _request(
        "POST",
        f"{repository_path}/git/commits",
        {
            "message": f"AISE: generate {safe_name}",
            "tree": tree_sha,
            "parents": [base_sha],
        },
    )
    commit_sha = commit.get("sha")
    if not isinstance(commit_sha, str) or not commit_sha:
        raise GitHubError("GitHub did not create a project commit.")

    branch_name = re.sub(r"[^A-Za-z0-9_-]+", "-", safe_name).strip("-")[:40]
    branch = f"aise/{branch_name or 'project'}-{project_id[:8]}-{uuid4().hex[:6]}"
    _request(
        "POST",
        f"{repository_path}/git/refs",
        {"ref": f"refs/heads/{branch}", "sha": commit_sha},
    )
    try:
        pull_request = _request(
            "POST",
            f"{repository_path}/pulls",
            {
                "title": f"AISE: {safe_name}",
                "head": branch,
                "base": base_branch,
                "body": (
                    "This branch contains generated project files from AISE, "
                    "pushed for the repository CI/CD pipeline. Review the "
                    "implementation and let the GitHub Actions pipeline test "
                    "and build it before merging to publish."
                ),
            },
        )
    except GitHubError as error:
        raise GitHubError(
            f"Branch {branch} was pushed, but creating its pull request failed: {error}"
        ) from error

    pull_request_url = pull_request.get("html_url")
    if not isinstance(pull_request_url, str) or not pull_request_url:
        raise GitHubError(
            f"Branch {branch} was pushed, but GitHub did not return a pull request URL."
        )
    return {
        "repository": f"{owner}/{name}",
        "branch": branch,
        "base_branch": base_branch,
        "pull_request_url": pull_request_url,
    }
