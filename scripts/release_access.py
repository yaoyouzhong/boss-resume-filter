"""Read-only, credential-free reports about release service access.

Only configured clients consume credentials. Neither raw API bodies, exception
messages, headers nor credential-bearing URLs are included in the report.
Passing these checks does not replace the release driver's mutation gates.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))
from subprocess_utils import hidden_subprocess  # noqa: E402

subprocess = hidden_subprocess(subprocess)
REPOSITORY = "yaoyouzhong/boss-resume-filter"
_REPO_PATTERN = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_LOGIN_PATTERN = re.compile(r"[A-Za-z0-9_.-]{1,100}")
_SHA_PATTERN = re.compile(r"[a-f0-9]{40}")
_WRITE_PERMISSIONS = frozenset({"admin", "owner", "maintain", "push", "write"})


class _NoRedirect(HTTPRedirectHandler):
    """Never forward an authentication header to a redirect destination."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _github_json(path: str, cwd: Path) -> tuple[int, Any]:
    """Use the existing gh identity; suppress all raw failure output."""
    try:
        result = subprocess.run(
            ["gh", "api", "--method", "GET", path], cwd=cwd,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return 0, None
    if result.returncode:
        return 0, None
    try:
        return 200, json.loads(result.stdout)
    except (ValueError, TypeError):
        return 200, None


def _gitee_json(path: str, token: str) -> tuple[int, Any]:
    """Perform a fixed-host GET using inherited proxy and CA configuration."""
    request = Request(
        f"https://gitee.com/api/v5/{path}", method="GET",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
    )
    try:
        with build_opener(_NoRedirect()).open(request, timeout=20) as response:
            # Limit malformed responses without putting a remote body in errors.
            payload = response.read(1024 * 1024 + 1)
            if len(payload) > 1024 * 1024:
                return response.status, None
            return response.status, json.loads(payload)
    except HTTPError as exc:
        return exc.code, None
    except (URLError, OSError, ValueError):
        return 0, None


def _safe_login(value: Any) -> str:
    return value if isinstance(value, str) and _LOGIN_PATTERN.fullmatch(value) else ""


def _has_write_permissions(data: dict[str, Any]) -> bool:
    permissions = data.get("permissions")
    return isinstance(permissions, dict) and any(
        permissions.get(key) is True for key in ("push", "admin", "maintain")
    )


def _check_github(repo: str, cwd: Path, run_id: int | None) -> tuple[dict, list[str]]:
    report: dict[str, Any] = {
        "login": "", "repository_writable": False, "actions_readable": False,
        "actions_write_verified": False,
    }
    blockers = []
    status, user = _github_json("user", cwd)
    if status == 200 and isinstance(user, dict):
        report["login"] = _safe_login(user.get("login"))
    if not report["login"]:
        blockers.append("github_identity_unverified")
    status, repository = _github_json(f"repos/{repo}", cwd)
    if status == 200 and isinstance(repository, dict) and repository.get("full_name") == repo:
        report["repository_writable"] = _has_write_permissions(repository)
    if not report["repository_writable"]:
        blockers.append("github_repository_write_unverified")
    status, workflows = _github_json(f"repos/{repo}/actions/workflows?per_page=1", cwd)
    report["actions_readable"] = (
        status == 200 and isinstance(workflows, dict)
        and isinstance(workflows.get("workflows"), list)
    )
    if not report["actions_readable"]:
        blockers.append("github_actions_read_unverified")
    if run_id is None:
        return report, blockers
    status, run = _github_json(f"repos/{repo}/actions/runs/{run_id}", cwd)
    if not (
        status == 200 and isinstance(run, dict) and run.get("id") == run_id
        and isinstance(run.get("repository"), dict)
        and run["repository"].get("full_name") == repo
        and run.get("status") == "completed" and run.get("conclusion") == "success"
        and isinstance(run.get("head_sha"), str) and _SHA_PATTERN.fullmatch(run["head_sha"])
    ):
        blockers.append("github_candidate_run_unverified")
        return report, blockers
    report["candidate_run"] = {"id": run_id, "head_sha": run["head_sha"], "conclusion": "success"}
    status, payload = _github_json(f"repos/{repo}/actions/runs/{run_id}/artifacts?per_page=100", cwd)
    valid = []
    if status == 200 and isinstance(payload, dict) and isinstance(payload.get("artifacts"), list):
        for item in payload["artifacts"]:
            if not isinstance(item, dict) or item.get("name") not in {"windows-release", "macos-release"}:
                continue
            workflow = item.get("workflow_run")
            if (
                type(item.get("id")) is int and item["id"] > 0
                and type(item.get("size_in_bytes")) is int and item["size_in_bytes"] > 0
                and item.get("expired") is False and isinstance(workflow, dict)
                and workflow.get("id") == run_id and workflow.get("head_sha") == run["head_sha"]
            ):
                valid.append({key: item[key] for key in ("id", "name", "size_in_bytes")})
    report["artifacts"] = valid
    report["artifact_bytes_verified"] = False
    if len(valid) != 2 or {item["name"] for item in valid} != {"windows-release", "macos-release"}:
        blockers.append("github_candidate_artifact_metadata_unverified")
    return report, blockers


def _check_gitee(repo: str) -> tuple[dict, list[str]]:
    report: dict[str, Any] = {
        "token_configured": False, "login": "", "repository_readable": False,
        "repository_writable": False, "permission_source": "unverified",
    }
    token = os.environ.get("GITEE_TOKEN", "")
    if not token:
        return report, ["gitee_token_missing"]
    report["token_configured"] = True
    status, user = _gitee_json("user", token)
    if status == 200 and isinstance(user, dict):
        report["login"] = _safe_login(user.get("login"))
    # /user may need user_info. Do not require that unrelated scope when
    # projects-only repository permission/owned-repository evidence suffices.
    status, repository = _gitee_json(f"repos/{repo}", token)
    if not (status == 200 and isinstance(repository, dict) and repository.get("full_name") == repo):
        return report, ["gitee_repository_read_unverified"]
    report["repository_readable"] = True
    if _has_write_permissions(repository):
        report.update(repository_writable=True, permission_source="repository.permissions")
    elif report["login"]:
        status, membership = _gitee_json(f"repos/{repo}/collaborators/{report['login']}/permission", token)
        permission = membership.get("permission") if isinstance(membership, dict) else None
        if (
            status == 200 and isinstance(permission, str) and permission in _WRITE_PERMISSIONS
            and membership.get("login") == report["login"]
        ):
            report.update(repository_writable=True, permission_source="collaborator.permission")
    else:
        # The authenticated owner filter uses the projects scope and proves the
        # caller owns this repository. A public repository.owner field does not.
        for page in range(1, 6):
            status, owned = _gitee_json(f"user/repos?affiliation=owner&per_page=100&page={page}", token)
            if status != 200 or not isinstance(owned, list):
                break
            match = next((item for item in owned if isinstance(item, dict) and item.get("full_name") == repo), None)
            if match is not None:
                owner = match.get("owner")
                login = _safe_login(owner.get("login")) if isinstance(owner, dict) else ""
                if login and login == repo.split("/", 1)[0]:
                    report.update(login=login, repository_writable=True, permission_source="authenticated_owned_repository")
                break
            if len(owned) < 100:
                break
    return report, [] if report["repository_writable"] else ["gitee_repository_write_unverified"]


def check_access(
    repo: str = REPOSITORY, *, cwd: Path, candidate_run_id: int | None = None,
) -> dict[str, Any]:
    """Check safe read-only evidence before the first release mutation.

    Repository role and readable Actions metadata are observable without a
    mutation. Fine-grained token Actions-write grants and actual upload bytes
    remain checked by the normal authorized release stages, not inferred here.
    """
    if not _REPO_PATTERN.fullmatch(repo) or any(part in {".", ".."} for part in repo.split("/")):
        raise ValueError("Invalid repository owner/name")
    if candidate_run_id is not None and (type(candidate_run_id) is not int or candidate_run_id <= 0):
        raise ValueError("candidate_run_id must be a positive integer")
    github, github_blockers = _check_github(repo, Path(cwd), candidate_run_id)
    gitee, gitee_blockers = _check_gitee(repo)
    blockers = github_blockers + gitee_blockers
    return {"ok": not blockers, "read_only": True, "repository": repo, "github": github, "gitee": gitee, "blockers": blockers}


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only release service access preflight")
    parser.add_argument("--repo", default=REPOSITORY)
    parser.add_argument("--cwd", type=Path, default=BASE_DIR)
    parser.add_argument("--candidate-run-id", type=int)
    args = parser.parse_args()
    result = check_access(args.repo, cwd=args.cwd, candidate_run_id=args.candidate_run_id)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
