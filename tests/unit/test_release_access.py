"""Release access checks never mutate a service or include raw secrets."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError, URLError


BASE_DIR = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("release_access_tests_target", BASE_DIR / "scripts" / "release_access.py")
assert SPEC and SPEC.loader
access = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(access)
REPO = "yaoyouzhong/boss-resume-filter"
SHA = "a" * 40


def _github(path, cwd):
    if path == "user":
        return 200, {"login": "yaoyouzhong", "email": "must-not-copy"}
    if path == f"repos/{REPO}":
        return 200, {"full_name": REPO, "permissions": {"push": True}}
    if "/actions/workflows?" in path:
        return 200, {"workflows": []}
    if path.endswith("/actions/runs/42"):
        return 200, {"id": 42, "head_sha": SHA, "status": "completed", "conclusion": "success", "repository": {"full_name": REPO}}
    if "/artifacts?" in path:
        return 200, {"artifacts": [{"id": i, "name": name, "size_in_bytes": 10, "expired": False, "workflow_run": {"id": 42, "head_sha": SHA}} for i, name in enumerate(("windows-release", "macos-release"), 1)]}
    raise AssertionError(path)


def _gitee(path, token):
    assert token == "synthetic-only-secret"
    if path == "user":
        return 200, {"login": "yaoyouzhong", "raw_secret": token}
    if path == f"repos/{REPO}":
        return 200, {"full_name": REPO, "permissions": {"push": True}}
    raise AssertionError(path)


def test_missing_gitee_token_blocks_even_when_github_can_push():
    with patch.dict(access.os.environ, {}, clear=True), patch.object(access, "_github_json", side_effect=_github), patch.object(access, "_gitee_json") as gitee:
        report = access.check_access(cwd=BASE_DIR)
    assert report["ok"] is False
    assert report["blockers"] == ["gitee_token_missing"]
    assert report["github"]["repository_writable"] is True
    gitee.assert_not_called()


def test_success_preserves_only_safe_metadata_and_does_not_claim_write_scope_or_bytes():
    with patch.dict(access.os.environ, {"GITEE_TOKEN": "synthetic-only-secret"}, clear=True), patch.object(access, "_github_json", side_effect=_github), patch.object(access, "_gitee_json", side_effect=_gitee):
        report = access.check_access(cwd=BASE_DIR, candidate_run_id=42)
    assert report["ok"] is True
    assert report["read_only"] is True
    assert report["github"]["actions_write_verified"] is False
    assert report["github"]["artifact_bytes_verified"] is False
    assert len(report["github"]["artifacts"]) == 2
    serialized = json.dumps(report)
    assert "synthetic-only-secret" not in serialized
    assert "must-not-copy" not in serialized


def test_public_repository_and_owner_field_do_not_prove_caller_write_permission():
    def gitee(path, token):
        if path == "user":
            return 403, None
        if path == f"repos/{REPO}":
            return 200, {"full_name": REPO, "owner": {"login": "yaoyouzhong"}}
        assert path.startswith("user/repos?affiliation=owner")
        return 200, []
    with patch.dict(access.os.environ, {"GITEE_TOKEN": "synthetic-only-secret"}, clear=True), patch.object(access, "_github_json", side_effect=_github), patch.object(access, "_gitee_json", side_effect=gitee):
        report = access.check_access(cwd=BASE_DIR)
    assert report["blockers"] == ["gitee_repository_write_unverified"]


def test_projects_only_identity_scope_is_optional_when_repository_permissions_prove_write():
    def gitee(path, token):
        return (403, None) if path == "user" else _gitee(path, token)
    with patch.dict(access.os.environ, {"GITEE_TOKEN": "synthetic-only-secret"}, clear=True), patch.object(access, "_github_json", side_effect=_github), patch.object(access, "_gitee_json", side_effect=gitee):
        report = access.check_access(cwd=BASE_DIR)
    assert report["ok"] is True
    assert report["gitee"]["login"] == ""
    assert report["gitee"]["permission_source"] == "repository.permissions"


def test_authenticated_owned_repository_proves_owner_without_user_info_scope():
    def gitee(path, token):
        if path == "user":
            return 403, None
        if path == f"repos/{REPO}":
            return 200, {"full_name": REPO}
        assert path.startswith("user/repos?affiliation=owner")
        return 200, [{"full_name": REPO, "owner": {"login": "yaoyouzhong"}}]
    with patch.dict(access.os.environ, {"GITEE_TOKEN": "synthetic-only-secret"}, clear=True), patch.object(access, "_github_json", side_effect=_github), patch.object(access, "_gitee_json", side_effect=gitee):
        report = access.check_access(cwd=BASE_DIR)
    assert report["ok"] is True
    assert report["gitee"]["permission_source"] == "authenticated_owned_repository"


def test_read_only_membership_does_not_pass_and_unknown_permission_shape_is_safe():
    for permission in ("read", "pull", None, {"admin": True}):
        def gitee(path, token):
            if path == "user":
                return 200, {"login": "reader"}
            if path == f"repos/{REPO}":
                return 200, {"full_name": REPO}
            assert path.endswith("/collaborators/reader/permission")
            return 200, {"permission": permission}
        with patch.dict(access.os.environ, {"GITEE_TOKEN": "synthetic-only-secret"}, clear=True), patch.object(access, "_github_json", side_effect=_github), patch.object(access, "_gitee_json", side_effect=gitee):
            report = access.check_access(cwd=BASE_DIR)
        assert report["blockers"] == ["gitee_repository_write_unverified"]


def test_writable_membership_must_match_the_authenticated_identity():
    for login, writable in (("reader", True), ("another-user", False)):
        def gitee(path, token):
            if path == "user":
                return 200, {"login": "reader"}
            if path == f"repos/{REPO}":
                return 200, {"full_name": REPO}
            return 200, {"login": login, "permission": "push"}
        with patch.dict(access.os.environ, {"GITEE_TOKEN": "synthetic-only-secret"}, clear=True), patch.object(access, "_github_json", side_effect=_github), patch.object(access, "_gitee_json", side_effect=gitee):
            report = access.check_access(cwd=BASE_DIR)
        assert report["ok"] is writable


def test_expired_artifact_and_other_run_are_rejected():
    for field, value in (("expired", True), ("workflow_run", {"id": 43, "head_sha": SHA})):
        def github(path, cwd):
            status, payload = _github(path, cwd)
            if "/artifacts?" in path:
                payload["artifacts"][0][field] = value
            return status, payload
        with patch.dict(access.os.environ, {}, clear=True), patch.object(access, "_github_json", side_effect=github):
            report = access.check_access(cwd=BASE_DIR, candidate_run_id=42)
        assert "github_candidate_artifact_metadata_unverified" in report["blockers"]


def test_run_from_wrong_repository_is_rejected_before_artifacts():
    paths = []
    def github(path, cwd):
        paths.append(path)
        status, payload = _github(path, cwd)
        if path.endswith("/actions/runs/42"):
            payload["repository"]["full_name"] = "other/repository"
        return status, payload
    with patch.dict(access.os.environ, {}, clear=True), patch.object(access, "_github_json", side_effect=github):
        report = access.check_access(cwd=BASE_DIR, candidate_run_id=42)
    assert "github_candidate_run_unverified" in report["blockers"]
    assert not any("/artifacts?" in path for path in paths)


def test_github_client_failure_does_not_return_remote_stderr_or_exception():
    result = SimpleNamespace(returncode=1, stdout="", stderr="raw-token?access_token=secret")
    with patch.object(access.subprocess, "run", return_value=result) as run:
        assert access._github_json("user", BASE_DIR) == (0, None)
    assert run.call_args.args[0] == ["gh", "api", "--method", "GET", "user"]
    with patch.object(access.subprocess, "run", side_effect=OSError("secret")):
        assert access._github_json("user", BASE_DIR) == (0, None)


def test_gitee_token_is_header_only_and_redirects_or_error_bodies_are_not_followed():
    for error in (HTTPError("https://gitee.com/?access_token=secret", 302, "secret", {}, None), URLError("raw-secret")):
        opener = SimpleNamespace(open=lambda *_args, **_kwargs: None)
        with patch.object(access, "build_opener", return_value=opener), patch.object(opener, "open", side_effect=error) as request:
            status, payload = access._gitee_json("user", "synthetic-only-secret")
        assert status in (0, 302) and payload is None
        req = request.call_args.args[0]
        assert req.method == "GET"
        assert req.full_url == "https://gitee.com/api/v5/user"
        assert req.get_header("Authorization") == "Bearer synthetic-only-secret"
    assert access._NoRedirect().redirect_request(None, None, 302, None, None, "https://other.example") is None


def test_invalid_repository_and_run_do_not_start_any_client():
    with patch.object(access, "_github_json") as github, patch.object(access, "_gitee_json") as gitee:
        for repo, run in (("owner/repo?token=secret", None), ("../repo", None), (REPO, True), (REPO, 0)):
            try:
                access.check_access(repo, cwd=BASE_DIR, candidate_run_id=run)
            except ValueError:
                pass
            else:
                raise AssertionError("invalid request should fail before a client call")
    github.assert_not_called()
    gitee.assert_not_called()
