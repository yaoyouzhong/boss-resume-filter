"""Recover an approved frozen product with independently versioned tools.

This entry point never prepares release prose or builds packages. A new journal
records observations of the existing PR/run and verified cache. On every resume
the remote objects and byte identities are checked again; the journal cannot
authorize a merge, establish acceptance, or stand in for a missing artifact.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

TOOL_ROOT = Path(__file__).resolve().parents[1]
for entry in (TOOL_ROOT, TOOL_ROOT / "scripts"):
    sys.path.insert(0, str(entry))

from release_workspace import select_product_root  # noqa: E402
from subprocess_utils import hidden_subprocess  # noqa: E402

subprocess = hidden_subprocess(subprocess)


class FrozenReleaseError(RuntimeError):
    """Frozen source or release evidence does not satisfy the contract."""


def _run(root, *args):
    result = subprocess.run(list(args), cwd=root, capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=120)
    if result.returncode:
        # Do not print gh/curl stderr: redirects may contain signed download URLs.
        raise FrozenReleaseError(f"{args[0]} read/action failed (exit {result.returncode})")
    return result.stdout.strip()


def _git(root, *args):
    return _run(root, "git", *args)


def _api(root, path):
    match = re.fullmatch(r"repos/yaoyouzhong/boss-resume-filter/releases/tags/(v[0-9.]+)", path)
    if match:
        import build
        release = build._github_release_rest_json(match[1])
        if release is None:
            raise FrozenReleaseError("Actual GitHub Release is unavailable")
        return release
    return json.loads(_run(root, "gh", "api", path))


def _digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


@contextmanager
def _publisher_lock(root):
    """One local publisher; OS releases the lock even after a process crash."""
    common = Path(_git(root, "rev-parse", "--git-common-dir"))
    if not common.is_absolute():
        common = root / common
    path = common.resolve() / "frozen-release-publisher.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        try:
            if os.name == "nt":
                import msvcrt
                stream.seek(0)
                stream.write(b"0")
                stream.flush()
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise FrozenReleaseError("Another publisher holds the product lock") from exc
        try:
            yield
        finally:
            if os.name == "nt":
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)


def _identity(args):
    return {name: getattr(args, name) for name in (
        "version", "repo", "pr", "candidate_sha", "source_tree", "base_sha",
        "candidate_run_id", "approved_content_sha",
    )} | {"candidate_receipt_sha256": _digest(args.candidate_receipt)}


def _journal(root, identity):
    path = root / "dist" / "release-recovery" / "state.json"
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("schema") != 1 or data.get("identity") != identity:
            raise FrozenReleaseError("Existing recovery journal belongs to different evidence")
        return data
    return {"schema": 1, "identity": identity, "events": []}


def _checkpoint(root, journal, phase, **evidence):
    now = datetime.now(timezone.utc).isoformat()
    journal["events"].append({"phase": phase, "observed_at": now, **evidence})
    journal.update(phase=phase, **evidence)
    _write_json(root / "dist" / "release-recovery" / "state.json", journal)


def observe_candidate(args, root):
    """Read original remote objects; never infer success from a local marker."""
    import release_content_review
    import release_dispatch
    import release_ci
    if _git(root, "status", "--porcelain"):
        raise FrozenReleaseError("Product worktree must be clean")
    if _git(root, "remote", "get-url", "origin") != f"https://github.com/{args.repo}.git":
        raise FrozenReleaseError("Product origin is not the approved repository")
    if _git(root, "rev-parse", f"{args.candidate_sha}^{{tree}}") != args.source_tree:
        raise FrozenReleaseError("Candidate commit/tree mismatch")
    pr = _api(root, f"repos/{args.repo}/pulls/{args.pr}")
    if (pr.get("head", {}).get("sha") != args.candidate_sha
            or pr.get("base", {}).get("ref") != "master"
            or pr.get("head", {}).get("repo", {}).get("full_name") != args.repo):
        raise FrozenReleaseError("PR no longer matches the approved candidate")
    if not pr.get("merged"):
        if pr.get("state") != "open" or pr.get("base", {}).get("sha") != args.base_sha:
            raise FrozenReleaseError("PR/base changed before merge")
        if _git(root, "rev-parse", "HEAD") != args.candidate_sha:
            raise FrozenReleaseError("Unmerged product worktree is not the frozen candidate")
    else:
        formal_sha = pr.get("merge_commit_sha")
        _git(root, "fetch", "origin")
        if not formal_sha or _git(root, "rev-parse", f"{formal_sha}^{{tree}}") != args.source_tree:
            raise FrozenReleaseError("Observed merge tree differs from the frozen candidate")
        head = _git(root, "rev-parse", "HEAD")
        # A crash immediately after Squash leaves the candidate checked out;
        # Squash does not make that candidate an ancestor of the formal commit.
        if head != args.candidate_sha:
            release_ci._assert_resume_head_compatible(formal_sha, head)
    review = release_content_review.review_release_candidate(
        args.version, args.candidate_sha, args.source_tree,
    )
    release_content_review.require_approved_content(review, args.approved_content_sha)
    release_dispatch.verify_candidate_run(args.candidate_run_id, args.version, args.candidate_sha)
    return pr, review


def _assert_unpublished(args, root):
    """Fail closed on any target tag/release before the first merge."""
    import release_access
    import release_prepare
    release_prepare.assert_target_tag_available(args.version)
    # Pagination is explicit: a missing first-page match does not prove absence.
    for provider in ("github", "gitee"):
        for page in range(1, 101):
            if provider == "github":
                status, items = release_access._github_json(
                    f"repos/{args.repo}/releases?per_page=100&page={page}", root)
            else:
                status, items = release_access._gitee_json(
                    f"repos/{args.repo}/releases?per_page=100&page={page}",
                    os.environ.get("GITEE_TOKEN", ""))
            if status != 200 or not isinstance(items, list):
                raise FrozenReleaseError(f"Cannot establish {provider} release absence")
            if any(item.get("tag_name") == f"v{args.version}" for item in items):
                raise FrozenReleaseError(f"{provider} target Release already exists before merge")
            if len(items) < 100:
                break
        else:
            raise FrozenReleaseError(f"{provider} release listing exceeds verification bound")


def _verify_formal_stage(args, root, result, template, formal_sha, *, require_draft=True):
    """Bind template provenance to independently observed Actions/tag/Draft."""
    import build
    import release_content_review
    stage_run_id = template.get("stage_run_id")
    if type(stage_run_id) is not int or stage_run_id <= 0:
        raise FrozenReleaseError("Actual stage run ID is missing")
    if result is not None and (result.get("actions_run") or {}).get("databaseId") != stage_run_id:
        raise FrozenReleaseError("Template stage run differs from the driver observation")
    run = _api(root, f"repos/{args.repo}/actions/runs/{stage_run_id}")
    expected = {"id": stage_run_id, "head_sha": formal_sha, "status": "completed",
                "conclusion": "success", "event": "workflow_dispatch",
                "display_title": f"Release v{args.version}",
                "path": ".github/workflows/release.yml"}
    if any(run.get(key) != value for key, value in expected.items()):
        raise FrozenReleaseError("Formal Actions run identity/status differs")
    release = _api(root, f"repos/{args.repo}/releases/tags/v{args.version}")
    if ((require_draft and release.get("draft") is not True)
            or type(release.get("draft")) is not bool
            or release.get("tag_name") != f"v{args.version}"):
        raise FrozenReleaseError("Formal release is not the observed target Draft")
    if build._remote_tag_commit("origin", f"v{args.version}") != formal_sha:
        raise FrozenReleaseError("Actual GitHub tag differs from the formal commit")
    approved = release_content_review.review_release_content(args.version, formal_sha)
    normalize = release_content_review._normalize
    if (release.get("name") != approved["release_title"]
            or normalize(release.get("body") or "") != normalize(approved["release_body"])
            or release.get("prerelease") is not False):
        raise FrozenReleaseError("Actual Release title/body/prerelease differs from approved content")
    return stage_run_id


def _existing_formal_receipt(args, root, candidate, formal_sha):
    """Revalidate prior acceptance before resuming a partially public release."""
    import build
    import release_ci
    import release_native_acceptance
    import release_reuse
    path = root / "dist" / f"approved-native-acceptance-v{args.version}.json"
    if not path.exists():
        if build._remote_tag_commit("origin", f"v{args.version}"):
            info = build._get_github_release_info(f"v{args.version}")
            if info and not info.get("isDraft"):
                raise FrozenReleaseError("Public release has no verified local formal acceptance; inspect before resume")
        return None
    if path.is_symlink():
        raise FrozenReleaseError("Formal receipt must be a regular local file")
    template_path = root / "dist" / f"native-acceptance-v{args.version}.json"
    template = json.loads(template_path.read_text(encoding="utf-8"))
    run_id = _verify_formal_stage(args, root, None, template, formal_sha, require_draft=False)
    assets = build._verify_github_release_assets_complete(f"v{args.version}")
    if assets is None:
        raise FrozenReleaseError("Actual formal assets are incomplete")
    identities = release_native_acceptance.asset_identity(assets,
        release_ci._release_artifacts(args.version), build._asset_digest_sha256)
    expected = release_reuse.bind_formal_receipt(candidate, template, identities,
        args.version, args.candidate_sha, formal_sha, args.source_tree,
        args.candidate_run_id, run_id)
    if json.loads(path.read_text(encoding="utf-8")) != expected:
        raise FrozenReleaseError("Saved formal receipt differs from proven candidate/Draft provenance")
    return path


def _synchronize_formal_masters(args, root, candidate, formal_sha):
    """Recover only the observed formal sync or a proven manifest-only split."""
    from datetime import date
    import build
    import pr_delivery
    import release_ci
    import release_content_review
    origin = pr_delivery._remote_ref("origin", "refs/heads/master")
    gitee = pr_delivery._remote_ref("gitee", "refs/heads/master")
    if origin == formal_sha:
        if gitee not in {args.base_sha, formal_sha}:
            raise FrozenReleaseError("Gitee master moved outside the approved transaction")
        if gitee != formal_sha:
            token = release_ci.require_local_gitee_access()
            release_ci._sanitized_git_push(release_ci._gitee_authenticated_url(token),
                "origin/master:refs/heads/master", token,
                remote_ref="refs/heads/master", expected_commit=formal_sha)
        pr_delivery.synchronize_merged_delivery(formal_sha, origin_already_fetched=True)
        return
    release_ci._assert_resume_head_compatible(formal_sha, origin)
    if gitee != origin:
        # A manifest push can succeed on GitHub and fail on Gitee. Prove the
        # precise public release, receipt, tag, assets and full manifest before
        # syncing that already-published commit; never merge a divergent master.
        _git(root, "fetch", "gitee")
        release_ci._assert_resume_head_compatible(formal_sha, gitee)
        if not pr_delivery._is_ancestor(gitee, origin):
            raise FrozenReleaseError("Gitee master diverged during manifest synchronization")
        if _existing_formal_receipt(args, root, candidate, formal_sha) is None:
            raise FrozenReleaseError("Manifest split has no proven formal acceptance")
        info = build._get_github_release_info(f"v{args.version}")
        if not info or info.get("isDraft"):
            raise FrozenReleaseError("Manifest split does not correspond to a public GitHub release")
        assets = build._verify_github_release_assets_complete(f"v{args.version}")
        if assets is None or build._remote_tag_commit("gitee", f"v{args.version}") != formal_sha:
            raise FrozenReleaseError("Manifest split release/tag identity differs")
        mirrored = build._get_gitee_release_read_only(args.version)
        if not mirrored or not build._verify_gitee_release_assets_complete(
                f"v{args.version}", assets, mirrored[1]):
            raise FrozenReleaseError("Manifest split has incomplete Gitee artifacts")
        document = json.loads(_git(root, "show", f"{origin}:latest.json"))
        release_date = document.get("release_date", "")
        try:
            if date.fromisoformat(release_date).isoformat() != release_date:
                raise ValueError("non-canonical date")
        except (TypeError, ValueError) as exc:
            raise FrozenReleaseError("Manifest split has invalid release date") from exc
        review = release_content_review.review_release_content(args.version, formal_sha)
        expected = {"version": args.version, "release_date": release_date,
            "downloads": build._release_downloads(args.version, source="github"),
            "downloads_cn": build._release_downloads(args.version, source="gitee"),
            "release_notes": review["release_body"],
            "assets": build._release_asset_metadata_from_remote_assets(assets.values())}
        if document != expected:
            raise FrozenReleaseError("Manifest split content differs from the verified release")
        token = release_ci.require_local_gitee_access()
        release_ci._sanitized_git_push(release_ci._gitee_authenticated_url(token),
            "origin/master:refs/heads/master", token,
            remote_ref="refs/heads/master", expected_commit=origin)
    pr_delivery._update_local_master(origin)


def download_originals(args, root):
    """Download exact-run artifacts into temporary directories, without overwrite."""
    import build_runtime
    import release_native_acceptance
    receipt = json.loads(args.candidate_receipt.read_text(encoding="utf-8"))
    assets = receipt.get("assets", {})
    release_native_acceptance.verify_receipt(args.candidate_receipt, args.version,
        args.candidate_sha, args.source_tree, assets)
    if receipt.get("candidate_run_id") != args.candidate_run_id:
        raise FrozenReleaseError("Receipt refers to another candidate run")
    args.cache.mkdir(parents=True, exist_ok=True)
    for platform, names in build_runtime.assets_for_version(args.version).items():
        wanted = (*names, f"runtime-{platform}.json")
        if all((args.cache / name).is_file() for name in wanted):
            continue
        with tempfile.TemporaryDirectory(prefix="release-original-") as temporary:
            subprocess.run(["gh", "run", "download", str(args.candidate_run_id),
                "--repo", args.repo, "--name", f"{platform}-release", "--dir", temporary],
                cwd=root, check=True, capture_output=True, timeout=600)
            staged = Path(temporary)
            build_runtime.verify_staged_manifests(staged, args.candidate_sha,
                args.source_tree, (platform,), version=args.version)
            for name in wanted:
                source, target = staged / name, args.cache / name
                if source.is_symlink() or not source.is_file():
                    raise FrozenReleaseError("Original artifact has an invalid file type")
                if name in assets and {"size": source.stat().st_size, "sha256": _digest(source)} != assets[name]:
                    raise FrozenReleaseError(f"Original artifact differs from approved bytes: {name}")
                if target.exists():
                    if target.is_symlink() or _digest(target) != _digest(source):
                        raise FrozenReleaseError(f"Conflicting cache file: {name}")
                else:
                    # Publish a verified copy atomically; no completion flags are set.
                    staging = target.with_name(target.name + ".partial")
                    import shutil
                    shutil.copyfile(source, staging)
                    if _digest(staging) != _digest(source):
                        raise FrozenReleaseError(f"Copy verification failed: {name}")
                    os.replace(staging, target)


def check(args, root):
    import release_access
    import release_reuse
    pr, review = observe_candidate(args, root)
    if args.download_originals:
        download_originals(args, root)
    receipt = release_reuse.verify_candidate_cache(args.cache, args.candidate_receipt,
        args.version, args.candidate_sha, args.source_tree, args.candidate_run_id)
    access = release_access.check_access(args.repo, cwd=root, candidate_run_id=args.candidate_run_id)
    return {"ok": access["ok"], "access": access, "candidate": {
        "sha": args.candidate_sha, "tree": args.source_tree,
        "pr": args.pr, "merged": bool(pr.get("merged")),
        "six_original_assets_verified": True, "content_sha": review["content_sha"],
    }}, pr, receipt


def execute(args, root):
    """Resume one deterministic transaction after all pre-mutation gates pass."""
    import build
    import pr_delivery
    import release_ci
    import release_content_review
    import release_dispatch
    import release_native_acceptance
    import release_reuse
    release_dispatch.validate_authorization(args.version, args.authorization)
    if _git(TOOL_ROOT, "status", "--porcelain"):
        raise FrozenReleaseError("Release tools must be committed and clean before publication")
    with _publisher_lock(root):
        report, pr, receipt = check(args, root)
        if not report["ok"]:
            raise FrozenReleaseError("Publication access unavailable: " + "; ".join(report["access"]["blockers"]))
        journal = _journal(root, _identity(args))
        _checkpoint(root, journal, "candidate_verified", candidate=report["candidate"],
            tool_commit=_git(TOOL_ROOT, "rev-parse", "HEAD"))
        cache = root / "dist" / "release-mirror" / f"v{args.version}"
        release_reuse.copy_verified_cache(args.cache, cache, receipt["assets"])
        # Existing Git contracts still check Git transport/auth before any merge.
        expected_gitee = f"https://gitee.com/{args.repo}.git"
        if _git(root, "remote", "get-url", "gitee") != expected_gitee:
            raise FrozenReleaseError("Gitee remote differs from the approved repository")
        if not pr.get("merged"):
            _assert_unpublished(args, root)
            branch = pr["head"]["ref"]
            pr_delivery.preflight(branch, run_tests=False)
            if pr_delivery._remote_ref("origin", "refs/heads/master") != args.base_sha or pr_delivery._remote_ref("gitee", "refs/heads/master") != args.base_sha:
                raise FrozenReleaseError("Either master moved before merge")
            if pr.get("draft"):
                _run(root, "gh", "pr", "ready", str(args.pr), "--repo", args.repo)
            checked = pr_delivery.wait_for_pr_checks(args.pr, expected_head_sha=args.candidate_sha)
            if checked.get("headRefOid") != args.candidate_sha:
                raise FrozenReleaseError("PR head changed after checks")
            # Server-side match prevents a concurrent push from changing what merges.
            with tempfile.TemporaryDirectory(prefix="release-squash-") as temporary:
                body_file = Path(temporary) / "body.md"
                body = str(pr.get("body") or "").rstrip()
                trailer = "Co-authored-by: Codex <codex@openai.com>"
                if trailer not in body.splitlines():
                    body = f"{body}\n\n{trailer}".lstrip()
                body_file.write_text(body + "\n", encoding="utf-8")
                _run(root, "gh", "pr", "merge", str(args.pr), "--repo", args.repo,
                    "--squash", "--match-head-commit", args.candidate_sha,
                    "--body-file", str(body_file))
            pr = _api(root, f"repos/{args.repo}/pulls/{args.pr}")
        if not pr.get("merged") or not pr.get("merge_commit_sha"):
            raise FrozenReleaseError("PR has no observed merge commit; inspect before retry")
        formal_sha = pr["merge_commit_sha"]
        _git(root, "fetch", "origin")
        if _git(root, "rev-parse", f"{formal_sha}^{{tree}}") != args.source_tree:
            raise FrozenReleaseError("Squash tree differs; no tag may be created")
        if "Co-authored-by: Codex <codex@openai.com>" not in _git(root, "show", "-s", "--format=%B", formal_sha):
            raise FrozenReleaseError("Observed squash commit lacks required coauthor trailer")
        _checkpoint(root, journal, "merged_observed", formal_sha=formal_sha)
        _synchronize_formal_masters(args, root, receipt, formal_sha)
        if pr_delivery._worktree_for_branch("master") not in (None, root):
            raise FrozenReleaseError("Another worktree owns master; use that explicit product root")
        if _git(root, "branch", "--show-current") != "master":
            _git(root, "switch", "master")
        _checkpoint(root, journal, "masters_synchronized", formal_sha=formal_sha)
        formal_review = release_content_review.review_release_content(args.version, formal_sha)
        candidate_review = release_content_review.review_release_candidate(args.version, args.candidate_sha, args.source_tree)
        if any(formal_review[key] != candidate_review[key] for key in ("release_title", "release_body")):
            raise FrozenReleaseError("Formal release prose differs from approved candidate")
        existing_receipt = _existing_formal_receipt(args, root, receipt, formal_sha)
        result = release_dispatch.dispatch_release(args.version, execute=True,
            authorization=args.authorization, approved_content_sha=formal_review["content_sha"],
            candidate_run_id=args.candidate_run_id,
            **({"acceptance_file": existing_receipt} if existing_receipt else {}))
        if result.get("mode") == "awaiting_native_acceptance":
            template_path = Path(result["template"])
            template = json.loads(template_path.read_text(encoding="utf-8"))
            stage_run_id = _verify_formal_stage(args, root, result, template, formal_sha)
            assets = build._verify_github_release_assets_complete(f"v{args.version}")
            if assets is None:
                raise FrozenReleaseError("Actual GitHub draft assets are incomplete")
            identities = release_native_acceptance.asset_identity(assets,
                release_ci._release_artifacts(args.version), build._asset_digest_sha256)
            formal_receipt = release_reuse.bind_formal_receipt(receipt, template, identities,
                args.version, args.candidate_sha, formal_sha, args.source_tree,
                args.candidate_run_id, stage_run_id)
            receipt_path = root / "dist" / f"approved-native-acceptance-v{args.version}.json"
            if receipt_path.exists() and json.loads(receipt_path.read_text(encoding="utf-8")) != formal_receipt:
                raise FrozenReleaseError("Existing formal receipt differs; preserve it")
            _write_json(receipt_path, formal_receipt)
            release_reuse.copy_verified_cache(args.cache, cache, identities)
            _checkpoint(root, journal, "formal_bytes_bound", formal_sha=formal_sha,
                stage_run_id=stage_run_id, formal_receipt_sha256=_digest(receipt_path))
            result = release_dispatch.dispatch_release(args.version, execute=True,
                authorization=args.authorization, approved_content_sha=formal_review["content_sha"],
                candidate_run_id=args.candidate_run_id, acceptance_file=receipt_path)
        if result.get("mode") not in {"published", "already_published"}:
            raise FrozenReleaseError("Driver has not confirmed complete publication")
        _checkpoint(root, journal, "complete", formal_sha=formal_sha, result=result)
        return result


def _parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--product-root", type=Path, required=True)
    parser.add_argument("--repo", default="yaoyouzhong/boss-resume-filter")
    parser.add_argument("--version", required=True)
    parser.add_argument("--pr", type=int, required=True)
    parser.add_argument("--candidate-sha", required=True)
    parser.add_argument("--source-tree", required=True)
    parser.add_argument("--base-sha", required=True)
    parser.add_argument("--candidate-run-id", type=int, required=True)
    parser.add_argument("--approved-content-sha", required=True)
    parser.add_argument("--candidate-receipt", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--download-originals", action="store_true", help="Read-only download from exact candidate run")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--authorization", default="")
    parser.add_argument("--report", type=Path, help="Write a safe preflight/result report outside product source")
    parser.add_argument("--gitee-network", choices=("environment", "direct"), default="environment",
                        help="Cloud defaults to existing environment proxy/CA; direct is explicit")
    return parser


def main():
    import release_runtime
    # Help and parser errors need no environment setup; all real operations do.
    args = _parser().parse_args()
    os.environ["BOSS_RELEASE_GITEE_NETWORK"] = args.gitee_network
    for name in ("candidate_sha", "source_tree", "base_sha"):
        if not re.fullmatch(r"[0-9a-f]{40}", getattr(args, name)):
            raise SystemExit(f"Invalid {name}; expected a full Git object ID")
    if (not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", args.repo)
            or args.pr <= 0 or args.candidate_run_id <= 0
            or not re.fullmatch(r"[0-9a-f]{64}", args.approved_content_sha)):
        raise SystemExit("Invalid repository, PR, run or content identity")
    release_runtime.run_in_release_venv(__file__)
    root = select_product_root(args.product_root)
    # Gitee can reject anonymous Git even when authenticated API access works.
    # Reuse the publisher's existing credential transport for pre-merge reads;
    # keep the value out of argv, repository configuration and report files.
    if os.environ.get("GITEE_TOKEN"):
        import release_ci
        os.environ.update(release_ci.gitee_git_environment(os.environ["GITEE_TOKEN"]))
    if args.repo != "yaoyouzhong/boss-resume-filter":
        raise SystemExit("This tool version is bound to yaoyouzhong/boss-resume-filter")
    args.candidate_receipt = args.candidate_receipt.resolve(strict=True)
    args.cache = args.cache.resolve()
    started = time.monotonic()
    try:
        result = execute(args, root) if args.execute else check(args, root)[0]
        result = result | {"elapsed_seconds": round(time.monotonic() - started, 3)}
        if args.report:
            report_path = args.report.resolve()
            if report_path == root or (root in report_path.parents and root / "dist" not in report_path.parents):
                raise FrozenReleaseError("Report must not modify product source")
            _write_json(report_path, result)
        print(json.dumps(result,
                         ensure_ascii=False, indent=2))
        return 0 if result.get("ok", result.get("mode") in {"published", "already_published"}) else 2
    except (ValueError, OSError, subprocess.SubprocessError, RuntimeError) as exc:
        detail = str(exc) if isinstance(exc, FrozenReleaseError) else "underlying contract failed; retain checkpoints for diagnosis"
        print(f"Frozen release stopped: {type(exc).__name__}: {detail}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
