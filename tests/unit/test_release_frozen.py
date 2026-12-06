"""Frozen recovery control-plane tests; all provider operations are simulated."""
from argparse import Namespace
from contextlib import ExitStack, contextmanager
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import tempfile
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "boss_release_frozen_tests_target", ROOT / "scripts" / "release_frozen.py",
)
assert SPEC and SPEC.loader
frozen = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(frozen)

import build  # noqa: E402
import pr_delivery  # noqa: E402
import release_access  # noqa: E402
import release_ci  # noqa: E402
import release_content_review  # noqa: E402
import release_dispatch  # noqa: E402
import release_native_acceptance  # noqa: E402
import release_reuse  # noqa: E402


CANDIDATE = "a" * 40
TREE = "b" * 40
FORMAL = "c" * 40
BASE = "d" * 40
CONTENT = "e" * 64
MANIFEST = "9" * 40
RUN, STAGE = 1234, 5678
REPO = "example/product"
ASSET = "BOSS_ResumeFilter.exe"
ASSETS = {ASSET: {"size": 7, "sha256": "f" * 64}}


@contextmanager
def _raises(text):
    try:
        yield
    except frozen.FrozenReleaseError as exc:
        assert text in str(exc), str(exc)
    else:
        raise AssertionError(f"Expected FrozenReleaseError: {text}")


def _args(root):
    receipt = root / "candidate-receipt.json"
    receipt.write_text('{"synthetic": true}', encoding="utf-8")
    return Namespace(
        version="2.37", repo=REPO, pr=111, candidate_sha=CANDIDATE,
        source_tree=TREE, base_sha=BASE, candidate_run_id=RUN,
        approved_content_sha=CONTENT, candidate_receipt=receipt,
        cache=root / "cache", download_originals=False,
        authorization="确认正式发布 v2.37", execute=True,
    )


def _pr(merged=False):
    return {
        "body": "Synthetic approved PR body\n\nLiteral `$(never-run)` text.",
        "merged": merged, "state": "closed" if merged else "open", "draft": True,
        "head": {"sha": CANDIDATE, "ref": "codex/release-v2.37", "repo": {"full_name": REPO}},
        "base": {"ref": "master", "sha": BASE},
        "merge_commit_sha": FORMAL if merged else None,
    }


def _review():
    return {"content_sha": CONTENT, "release_title": "v2.37 — Synthetic test",
            "release_body": "Synthetic approved release body"}


def _run_document():
    return {"id": STAGE, "head_sha": FORMAL, "status": "completed",
            "conclusion": "success", "event": "workflow_dispatch",
            "display_title": "Release v2.37", "path": ".github/workflows/release.yml"}


def _release_document(public=False):
    return {"draft": not public, "tag_name": "v2.37", "prerelease": False,
            "name": _review()["release_title"], "body": _review()["release_body"]}


def _init_test_repo(root):
    root.mkdir(parents=True, exist_ok=True)
    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "dist/" in ignore.splitlines()
    (root / ".gitignore").write_text(ignore, encoding="utf-8")
    frozen._git(root, "init", "--quiet")
    frozen._git(root, "add", ".gitignore")
    hooks = root / ".git" / "no-test-hooks"
    hooks.mkdir()
    frozen._git(root, "-c", "user.name=Release test", "-c", "user.email=release-test@example.invalid",
                "-c", "commit.gpgsign=false", "-c", f"core.hooksPath={hooks}",
                "commit", "--quiet", "-m", "Synthetic ignore fixture")


@contextmanager
def _observations(root, pr=None, git_overrides=None):
    """Exercise the actual candidate observer behind entirely fake Git/API."""
    calls = []
    overrides = git_overrides or {}

    def git(_root, *args):
        calls.append(args)
        if args in overrides:
            value = overrides[args]
            return value() if callable(value) else value
        values = {
            ("status", "--porcelain"): "",
            ("remote", "get-url", "origin"): f"https://github.com/{REPO}.git",
            ("rev-parse", f"{CANDIDATE}^{{tree}}"): TREE,
            ("rev-parse", f"{FORMAL}^{{tree}}"): TREE,
            ("rev-parse", "HEAD"): CANDIDATE,
            ("fetch", "origin"): "",
        }
        assert args in values, args
        return values[args]

    with ExitStack() as stack:
        stack.enter_context(patch.object(frozen, "_git", side_effect=git))
        api = stack.enter_context(patch.object(frozen, "_api", return_value=deepcopy(pr or _pr())))
        stack.enter_context(patch.object(release_content_review, "review_release_candidate", return_value=_review()))
        verify_run = stack.enter_context(patch.object(release_dispatch, "verify_candidate_run"))
        compatible = stack.enter_context(patch.object(release_ci, "_assert_resume_head_compatible"))
        yield {"calls": calls, "api": api, "verify_run": verify_run, "compatible": compatible}


@contextmanager
def _execution(root, args, *, merged=False, access=True, results=None,
               public=False, saved_formal=False):
    """Keep journals real while replacing all provider/mutation dependencies."""
    mutations = []
    (root / ".git").mkdir(exist_ok=True)
    pr = _pr(merged)
    template = root / "dist" / "native-acceptance-v2.37.json"
    template.parent.mkdir(parents=True, exist_ok=True)
    template_document = {"stage_run_id": STAGE, "release_sha": FORMAL,
                         "source_tree": TREE, "assets": deepcopy(ASSETS)}
    template.write_text(json.dumps(template_document), encoding="utf-8")
    formal_document = {"release_sha": FORMAL, "stage_run_id": STAGE, "assets": deepcopy(ASSETS)}
    formal_path = root / "dist" / "approved-native-acceptance-v2.37.json"
    if saved_formal:
        formal_path.write_text(json.dumps(formal_document), encoding="utf-8")
    receipt = {"assets": deepcopy(ASSETS), "candidate_run_id": RUN}
    report = {"ok": access, "access": {"blockers": [] if access else ["Gitee authorization missing"]},
              "candidate": {"sha": CANDIDATE, "tree": TREE, "pr": 111}}

    def git(_root, *arguments):
        values = {
            ("status", "--porcelain"): "",
            ("rev-parse", "HEAD"): "1" * 40,
            ("remote", "get-url", "gitee"): f"https://gitee.com/{REPO}.git",
            ("fetch", "origin"): "",
            ("rev-parse", f"{FORMAL}^{{tree}}"): TREE,
            ("show", "-s", "--format=%B", FORMAL): "Synthetic\n\nCo-authored-by: Codex <codex@openai.com>",
            ("branch", "--show-current"): "master",
            ("rev-parse", "--git-common-dir"): str(root / ".git"),
            ("rev-parse", "--path-format=absolute", "--git-common-dir"): str(root / ".git"),
        }
        assert arguments in values, arguments
        return values[arguments]

    def api(_root, path):
        if path == f"repos/{REPO}/pulls/111":
            return _pr(True)
        if path == f"repos/{REPO}/actions/runs/{STAGE}":
            return _run_document()
        if path == f"repos/{REPO}/releases/tags/v2.37":
            return _release_document(public)
        raise AssertionError(f"Unmocked provider API: {path}")

    def remote_ref(_remote, _ref):
        return FORMAL if merged or mutations else BASE

    def action(_root, *arguments):
        assert arguments[:3] in {("gh", "pr", "ready"), ("gh", "pr", "merge")}, arguments
        if arguments[:3] == ("gh", "pr", "merge"):
            body = Path(arguments[arguments.index("--body-file") + 1]).read_text(encoding="utf-8")
            assert body.startswith(pr["body"])
            assert body.count("Co-authored-by: Codex <codex@openai.com>") == 1
            assert arguments[arguments.index("--match-head-commit") + 1] == CANDIDATE
        mutations.append(arguments)
        return ""

    default_result = {"mode": "published", "verification": {"manifest_sha": FORMAL}}
    with ExitStack() as stack:
        stack.enter_context(patch.object(frozen, "check", return_value=(report, pr, receipt)))
        stack.enter_context(patch.object(frozen, "_git", side_effect=git))
        stack.enter_context(patch.object(frozen, "_api", side_effect=api))
        stack.enter_context(patch.object(frozen, "_run", side_effect=action))
        stack.enter_context(patch.object(frozen, "_assert_unpublished"))
        preflight = stack.enter_context(patch.object(pr_delivery, "preflight"))
        stack.enter_context(patch.object(pr_delivery, "_remote_ref", side_effect=remote_ref))
        stack.enter_context(patch.object(pr_delivery, "wait_for_pr_checks", return_value={"headRefOid": CANDIDATE}))
        sync = stack.enter_context(patch.object(pr_delivery, "synchronize_merged_delivery"))
        stack.enter_context(patch.object(pr_delivery, "_worktree_for_branch", return_value=root))
        stack.enter_context(patch.object(release_content_review, "review_release_content", return_value=_review()))
        stack.enter_context(patch.object(release_content_review, "review_release_candidate", return_value=_review()))
        driver = stack.enter_context(patch.object(release_dispatch, "dispatch_release", side_effect=results or [default_result]))
        copy = stack.enter_context(patch.object(release_reuse, "copy_verified_cache"))
        bind = stack.enter_context(patch.object(release_reuse, "bind_formal_receipt", return_value=formal_document))
        stack.enter_context(patch.object(build, "_verify_github_release_assets_complete", return_value={
            ASSET: {"size": 7, "digest": "sha256:" + "f" * 64},
        }))
        stack.enter_context(patch.object(build, "_asset_digest_sha256", return_value="f" * 64))
        stack.enter_context(patch.object(build, "_remote_tag_commit", return_value=FORMAL))
        stack.enter_context(patch.object(build, "_get_github_release_info", return_value={"isDraft": not public}))
        stack.enter_context(patch.object(release_ci, "_release_artifacts", return_value=(ASSET,)))
        yield {"mutations": mutations, "driver": driver, "sync": sync, "preflight": preflight,
               "copy": copy, "bind": bind, "template": template, "template_document": template_document,
               "receipt": receipt, "formal_path": formal_path, "formal_document": formal_document}


def test_execute_with_missing_access_never_readies_merges_dispatches_or_copies():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        args = _args(root)
        with _execution(root, args, access=False) as observed:
            with _raises("Gitee authorization missing"):
                frozen.execute(args, root)
            assert not observed["mutations"]
            observed["driver"].assert_not_called()
            observed["copy"].assert_not_called()
            observed["preflight"].assert_not_called()
        assert not (root / "dist" / "release-recovery" / "state.json").exists()


def test_observer_rejects_dirty_product_wrong_origin_and_wrong_candidate_tree():
    cases = [
        ({("status", "--porcelain"): " M product.py"}, "must be clean"),
        ({("remote", "get-url", "origin"): "https://github.com/foreign/repo.git"}, "approved repository"),
        ({("rev-parse", f"{CANDIDATE}^{{tree}}"): BASE}, "commit/tree mismatch"),
        ({("rev-parse", "HEAD"): BASE}, "not the frozen candidate"),
    ]
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        args = _args(root)
        for overrides, message in cases:
            with _observations(root, git_overrides=overrides) as observed:
                with _raises(message):
                    frozen.observe_candidate(args, root)
                observed["verify_run"].assert_not_called()


def test_observer_rejects_pr_head_repository_base_or_state_changes():
    variants = []
    for field, replacement in (("sha", BASE), ("repo", {"full_name": "foreign/repo"})):
        pr = _pr()
        pr["head"][field] = replacement
        variants.append((pr, "approved candidate"))
    pr = _pr()
    pr["base"]["sha"] = FORMAL
    variants.append((pr, "PR/base changed"))
    pr = _pr()
    pr["state"] = "closed"
    variants.append((pr, "PR/base changed"))
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        args = _args(root)
        for pr, message in variants:
            with _observations(root, pr) as observed:
                with _raises(message):
                    frozen.observe_candidate(args, root)
                observed["verify_run"].assert_not_called()


def test_observer_can_resume_merged_pr_with_product_still_at_candidate():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        args = _args(root)
        fetched = []

        def formal_tree():
            assert fetched, "Read-only fetch must obtain the formal object before checking its tree"
            return TREE

        overrides = {("fetch", "origin"): lambda: fetched.append(True) or "",
                     ("rev-parse", f"{FORMAL}^{{tree}}"): formal_tree}
        with _observations(root, _pr(True), overrides) as observed:
            def compatible(formal, head):
                assert head != CANDIDATE, "Squash formal need not be an ancestor of candidate HEAD"
            observed["compatible"].side_effect = compatible
            pr, _ = frozen.observe_candidate(args, root)
            assert pr["merged"] is True
            observed["verify_run"].assert_called_once_with(RUN, "2.37", CANDIDATE)


def test_recovery_journal_reopens_identical_evidence_and_rejects_identity_drift():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        args = _args(root)
        identity = frozen._identity(args)
        journal = frozen._journal(root, identity)
        frozen._checkpoint(root, journal, "candidate_verified", observation="synthetic")
        assert frozen._journal(root, deepcopy(identity)) == journal
        changed = deepcopy(identity)
        changed["candidate_run_id"] += 1
        with _raises("different evidence"):
            frozen._journal(root, changed)
        args.candidate_receipt.write_text('{"synthetic": "different acceptance"}')
        with _raises("different evidence"):
            frozen._journal(root, frozen._identity(args))


def test_recovery_lock_and_journal_are_ignored_without_dirtying_product_tree():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        _init_test_repo(root)
        assert frozen._git(root, "status", "--porcelain") == ""
        with frozen._publisher_lock(root):
            journal = frozen._journal(root, {"synthetic": True})
            frozen._checkpoint(root, journal, "observed")
            assert frozen._git(root, "status", "--porcelain") == ""
            assert frozen._git(root, "check-ignore", "dist/release-recovery/state.json")
            with _raises("Another publisher"):
                with frozen._publisher_lock(root):
                    raise AssertionError("Second publisher must never acquire lock")


def test_publisher_lock_excludes_another_product_worktree_of_the_same_repository():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary) / "primary"
        second = Path(temporary) / "secondary"
        _init_test_repo(root)
        frozen._git(root, "worktree", "add", "--detach", str(second), "HEAD")
        first_common = frozen._git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
        second_common = frozen._git(second, "rev-parse", "--path-format=absolute", "--git-common-dir")
        assert first_common == second_common
        with frozen._publisher_lock(root):
            with _raises("Another publisher"):
                with frozen._publisher_lock(second):
                    raise AssertionError("Another worktree must not become a simultaneous publisher")
        with frozen._publisher_lock(second):
            assert frozen._git(second, "status", "--porcelain") == ""
        assert frozen._git(root, "status", "--porcelain") == ""


def test_formal_stage_requires_independent_driver_and_actual_run_identity():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        args = _args(root)
        with patch.object(frozen, "_api") as api:
            with _raises("stage run differs"):
                frozen._verify_formal_stage(args, root, {"actions_run": {"databaseId": RUN}},
                                            {"stage_run_id": STAGE}, FORMAL)
            api.assert_not_called()
        wrong_run = _run_document() | {"head_sha": CANDIDATE}
        with patch.object(frozen, "_api", return_value=wrong_run):
            with _raises("Actions run identity/status differs"):
                frozen._verify_formal_stage(args, root, {"actions_run": {"databaseId": STAGE}},
                                            {"stage_run_id": STAGE}, FORMAL)


def test_formal_stage_requires_actual_draft_tag_and_successful_formal_run():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        args = _args(root)
        result, template = {"actions_run": {"databaseId": STAGE}}, {"stage_run_id": STAGE}
        with patch.object(frozen, "_api", side_effect=[_run_document(), _release_document(public=True)]):
            with _raises("not the observed target Draft"):
                frozen._verify_formal_stage(args, root, result, template, FORMAL)
        with (patch.object(frozen, "_api", side_effect=[_run_document(), _release_document()]),
              patch.object(release_content_review, "review_release_content", return_value=_review()),
              patch.object(build, "_remote_tag_commit", return_value=CANDIDATE)):
            with _raises("tag differs"):
                frozen._verify_formal_stage(args, root, result, template, FORMAL)


def test_execute_stages_binds_accepted_bytes_and_publishes_without_rebuilding():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        args = _args(root)
        template = root / "dist" / "native-acceptance-v2.37.json"
        staged = {"mode": "awaiting_native_acceptance", "template": str(template),
                  "actions_run": {"databaseId": STAGE}}
        with _execution(root, args, results=[staged, {"mode": "published"}]) as observed:
            assert frozen.execute(args, root)["mode"] == "published"
            assert [operation[2] for operation in observed["mutations"]] == ["ready", "merge"]
            observed["bind"].assert_called_once_with(observed["receipt"], observed["template_document"],
                ASSETS, "2.37", CANDIDATE, FORMAL, TREE, RUN, STAGE)
            calls = observed["driver"].call_args_list
            assert len(calls) == 2
            assert calls[0].kwargs["candidate_run_id"] == RUN
            assert "acceptance_file" not in calls[0].kwargs
            receipt_path = calls[1].kwargs["acceptance_file"]
            assert receipt_path.is_file()
            assert calls[1].kwargs["candidate_run_id"] == RUN
            journal = json.loads((root / "dist" / "release-recovery" / "state.json").read_text())
            assert journal["phase"] == "complete"
            assert journal["stage_run_id"] == STAGE
            assert "formal_bytes_bound" in [event["phase"] for event in journal["events"]]


def test_execute_merged_recovery_does_not_repeat_merge_and_accepts_already_published():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        args = _args(root)
        with _execution(root, args, merged=True, public=True, saved_formal=True,
                        results=[{"mode": "already_published"}]) as observed:
            assert frozen.execute(args, root)["mode"] == "already_published"
            assert not observed["mutations"]
            observed["preflight"].assert_not_called()
            observed["sync"].assert_called_once_with(FORMAL, origin_already_fetched=True)
            observed["driver"].assert_called_once()
            observed["bind"].assert_called_once()
            assert observed["driver"].call_args.kwargs["acceptance_file"] == observed["formal_path"]


def test_execute_does_not_call_incomplete_driver_result_published():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        args = _args(root)
        with _execution(root, args, merged=True, results=[{"mode": "preview"}]) as observed:
            with _raises("not confirmed complete publication"):
                frozen.execute(args, root)
            observed["driver"].assert_called_once()
            journal = json.loads((root / "dist" / "release-recovery" / "state.json").read_text())
            assert journal["phase"] != "complete"


def test_execute_resumes_public_github_with_saved_acceptance_on_first_driver_call():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        args = _args(root)
        with _execution(root, args, merged=True, public=True, saved_formal=True,
                        results=[{"mode": "published"}]) as observed:
            result = frozen.execute(args, root)
            assert result["mode"] == "published"
            assert not observed["mutations"]
            observed["driver"].assert_called_once()
            assert observed["driver"].call_args.kwargs["acceptance_file"] == observed["formal_path"]
            observed["bind"].assert_called_once_with(observed["receipt"], observed["template_document"],
                ASSETS, "2.37", CANDIDATE, FORMAL, TREE, RUN, STAGE)


def test_execute_public_github_without_saved_acceptance_stops_before_driver():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        args = _args(root)
        with _execution(root, args, merged=True, public=True) as observed:
            with _raises("no verified local formal acceptance"):
                frozen.execute(args, root)
            observed["driver"].assert_not_called()
            observed["bind"].assert_not_called()
            assert not observed["mutations"]


def test_execute_rejects_saved_formal_receipt_drift_before_public_resume():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        args = _args(root)
        with _execution(root, args, merged=True, public=True, saved_formal=True) as observed:
            changed = observed["formal_document"] | {"stage_run_id": RUN}
            observed["formal_path"].write_text(json.dumps(changed), encoding="utf-8")
            with _raises("Saved formal receipt differs"):
                frozen.execute(args, root)
            observed["driver"].assert_not_called()
            assert not observed["mutations"]


def test_saved_receipt_still_requires_independently_verified_actual_stage_run():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        args = _args(root)
        with _execution(root, args, merged=True, public=True, saved_formal=True) as observed:
            with patch.object(frozen, "_api", return_value=_run_document() | {"head_sha": CANDIDATE}):
                with _raises("Actions run identity/status differs"):
                    frozen.execute(args, root)
            observed["driver"].assert_not_called()
            observed["bind"].assert_not_called()


def test_saved_receipt_revalidates_unmodified_actual_template_using_real_binding():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        args = _args(root)
        dist = root / "dist"
        dist.mkdir()
        assets = {
            name: {"size": 7, "sha256": "f" * 64}
            for names in release_reuse.build_runtime.assets_for_version("2.37").values()
            for name in names
        }
        candidate = release_native_acceptance.template("2.37", CANDIDATE, TREE, deepcopy(assets))
        candidate.update(candidate_run_id=RUN, user_authorization="接受限制，确认发布 v2.37")
        for platform in candidate["platforms"].values():
            platform.update(status="pass", evidence="Approved synthetic scope; real model remains untested")
        template = release_native_acceptance.template("2.37", FORMAL, TREE, deepcopy(assets))
        template.update(candidate_run_id=RUN, stage_run_id=STAGE)
        receipt = release_reuse.bind_formal_receipt(candidate, template, assets,
            "2.37", CANDIDATE, FORMAL, TREE, RUN, STAGE)
        receipt_path = dist / "approved-native-acceptance-v2.37.json"
        receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
        template_path = dist / "native-acceptance-v2.37.json"
        template_path.write_text(json.dumps(template), encoding="utf-8")
        raw_assets = {name: {"size": item["size"], "digest": "sha256:" + item["sha256"]}
                      for name, item in assets.items()}

        def api(_root, path):
            if "/actions/runs/" in path:
                return _run_document()
            return _release_document(public=True)

        with (patch.object(frozen, "_api", side_effect=api),
              patch.object(release_content_review, "review_release_content", return_value=_review()),
              patch.object(build, "_remote_tag_commit", return_value=FORMAL),
              patch.object(build, "_verify_github_release_assets_complete", return_value=raw_assets)):
            assert frozen._existing_formal_receipt(args, root, candidate, FORMAL) == receipt_path
            variants = []
            wrong_sha = deepcopy(template)
            wrong_sha["release_sha"] = CANDIDATE
            variants.append((wrong_sha, "release_sha differs"))
            wrong_tree = deepcopy(template)
            wrong_tree["source_tree"] = BASE
            variants.append((wrong_tree, "source_tree differs"))
            wrong_status = deepcopy(template)
            wrong_status["platforms"]["windows"]["status"] = "pass"
            variants.append((wrong_status, "not unmodified"))
            wrong_run = deepcopy(template)
            wrong_run["candidate_run_id"] = RUN + 1
            variants.append((wrong_run, "candidate_run_id differs"))
            for changed, message in variants:
                template_path.write_text(json.dumps(changed), encoding="utf-8")
                try:
                    frozen._existing_formal_receipt(args, root, candidate, FORMAL)
                except ValueError as exc:
                    assert message in str(exc), str(exc)
                else:
                    raise AssertionError(f"Changed template was accepted: {message}")


def test_formal_stage_rejects_success_from_another_workflow():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        args = _args(root)
        wrong_workflow = _run_document() | {"path": ".github/workflows/native-candidate.yml"}
        with patch.object(frozen, "_api", return_value=wrong_workflow):
            with _raises("Actions run identity/status differs"):
                frozen._verify_formal_stage(args, root, {"actions_run": {"databaseId": STAGE}},
                                            {"stage_run_id": STAGE}, FORMAL)


def test_formal_stage_rejects_unapproved_actual_release_title_body_or_prerelease():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        args = _args(root)
        for changed in (
            _release_document() | {"name": "Unapproved title"},
            _release_document() | {"body": "Different public feature claims"},
            _release_document() | {"prerelease": True},
        ):
            with (patch.object(frozen, "_api", side_effect=[_run_document(), changed]),
                  patch.object(release_content_review, "review_release_content", return_value=_review()),
                  patch.object(build, "_remote_tag_commit", return_value=FORMAL)):
                with _raises(""):
                    frozen._verify_formal_stage(args, root, {"actions_run": {"databaseId": STAGE}},
                                                {"stage_run_id": STAGE}, FORMAL)


def test_formal_stage_accepts_only_normalized_approved_actual_release_prose():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        args = _args(root)
        release = _release_document()
        release["body"] = "\r\n" + release["body"] + "  \r\n"
        with (patch.object(frozen, "_api", side_effect=[_run_document(), release]),
              patch.object(release_content_review, "review_release_content", return_value=_review()),
              patch.object(build, "_remote_tag_commit", return_value=FORMAL)):
            assert frozen._verify_formal_stage(args, root, {"actions_run": {"databaseId": STAGE}},
                                               {"stage_run_id": STAGE}, FORMAL) == STAGE


@contextmanager
def _master_sync(root, *, origin=MANIFEST, gitee=FORMAL):
    """Simulate a manifest commit pushed to GitHub before Gitee sync failed."""
    document = {
        "version": "2.37", "release_date": "2026-12-06",
        "downloads": {"windows": "https://github.example/original.exe"},
        "downloads_cn": {"windows": "https://gitee.example/original.exe"},
        "release_notes": _review()["release_body"], "assets": deepcopy(ASSETS),
    }
    official_downloads = {"github": deepcopy(document["downloads"]),
                          "gitee": deepcopy(document["downloads_cn"])}
    raw_assets = {ASSET: {"size": 7, "digest": "sha256:" + "f" * 64}}

    def git(_root, *arguments):
        if arguments == ("fetch", "gitee"):
            return ""
        assert arguments == ("show", f"{origin}:latest.json"), arguments
        return json.dumps(document)

    with ExitStack() as stack:
        stack.enter_context(patch.object(frozen, "_git", side_effect=git))
        stack.enter_context(patch.object(pr_delivery, "_remote_ref", side_effect=lambda remote, ref:
                                         {"origin": origin, "gitee": gitee}[remote]))
        compatible = stack.enter_context(patch.object(release_ci, "_assert_resume_head_compatible"))
        ancestor = stack.enter_context(patch.object(pr_delivery, "_is_ancestor", return_value=True))
        receipt = stack.enter_context(patch.object(frozen, "_existing_formal_receipt", return_value=root / "approved.json"))
        info = stack.enter_context(patch.object(build, "_get_github_release_info", return_value={"isDraft": False}))
        stack.enter_context(patch.object(build, "_verify_github_release_assets_complete", return_value=raw_assets))
        tag = stack.enter_context(patch.object(build, "_remote_tag_commit", return_value=FORMAL))
        stack.enter_context(patch.object(build, "_get_gitee_release_read_only", return_value=({}, {"assets": []})))
        mirror = stack.enter_context(patch.object(build, "_verify_gitee_release_assets_complete", return_value=True))
        stack.enter_context(patch.object(release_content_review, "review_release_content", return_value=_review()))
        stack.enter_context(patch.object(build, "_release_downloads", side_effect=lambda version, source:
                                        deepcopy(official_downloads[source])))
        stack.enter_context(patch.object(build, "_release_asset_metadata_from_remote_assets", return_value=deepcopy(ASSETS)))
        token = stack.enter_context(patch.object(release_ci, "require_local_gitee_access", return_value="synthetic-identity"))
        stack.enter_context(patch.object(release_ci, "_gitee_authenticated_url", return_value="https://gitee.example/mock.git"))
        push = stack.enter_context(patch.object(release_ci, "_sanitized_git_push"))
        sync = stack.enter_context(patch.object(pr_delivery, "synchronize_merged_delivery"))
        local = stack.enter_context(patch.object(pr_delivery, "_update_local_master"))
        yield {"document": document, "compatible": compatible, "ancestor": ancestor,
               "receipt": receipt, "info": info, "tag": tag, "mirror": mirror,
               "token": token, "push": push, "sync": sync, "local": local}


def test_master_sync_recovers_proven_manifest_only_origin_advance_without_republishing():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        args = _args(root)
        with _master_sync(root) as observed:
            frozen._synchronize_formal_masters(args, root, {"assets": ASSETS}, FORMAL)
            assert observed["compatible"].call_args_list[0].args == (FORMAL, MANIFEST)
            assert observed["compatible"].call_args_list[1].args == (FORMAL, FORMAL)
            observed["ancestor"].assert_called_once_with(FORMAL, MANIFEST)
            observed["receipt"].assert_called_once()
            observed["push"].assert_called_once()
            assert observed["push"].call_args.args[1] == "origin/master:refs/heads/master"
            assert observed["push"].call_args.kwargs["expected_commit"] == MANIFEST
            observed["local"].assert_called_once_with(MANIFEST)
            observed["sync"].assert_not_called()


def test_master_sync_rejects_manifest_content_drift_or_invalid_date_before_authorization():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        args = _args(root)
        for field, value in (("release_notes", "Unapproved new product claims"),
                             ("assets", {}), ("version", "2.38"),
                             ("downloads", {"windows": "https://foreign.example/wrong.exe"}),
                             ("downloads_cn", {"windows": "https://foreign.example/wrong.exe"}),
                             ("unexpected", True), ("release_date", "not-a-date")):
            with _master_sync(root) as observed:
                observed["document"][field] = value
                with _raises("Manifest split"):
                    frozen._synchronize_formal_masters(args, root, {"assets": ASSETS}, FORMAL)
                observed["push"].assert_not_called()
                observed["token"].assert_not_called()
                observed["local"].assert_not_called()


def test_master_sync_rejects_missing_acceptance_draft_incomplete_mirror_or_wrong_tag():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        args = _args(root)
        for key, value in (("receipt", None), ("info", {"isDraft": True}),
                           ("mirror", False), ("tag", CANDIDATE), ("ancestor", False)):
            with _master_sync(root) as observed:
                observed[key].return_value = value
                with _raises(""):
                    frozen._synchronize_formal_masters(args, root, {"assets": ASSETS}, FORMAL)
                observed["push"].assert_not_called()
                observed["token"].assert_not_called()
                observed["local"].assert_not_called()


def test_master_sync_rejects_unrelated_business_head_or_foreign_gitee_head():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        args = _args(root)
        with _master_sync(root) as observed:
            observed["compatible"].side_effect = frozen.FrozenReleaseError("Business changes are not resumable")
            with _raises("Business changes"):
                frozen._synchronize_formal_masters(args, root, {"assets": ASSETS}, FORMAL)
            observed["push"].assert_not_called()
            observed["receipt"].assert_not_called()
        with _master_sync(root, origin=FORMAL, gitee=MANIFEST) as observed:
            with _raises("outside the approved transaction"):
                frozen._synchronize_formal_masters(args, root, {"assets": ASSETS}, FORMAL)
            observed["push"].assert_not_called()
            observed["token"].assert_not_called()


def test_master_sync_matching_latest_heads_only_updates_local_checkout():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        args = _args(root)
        with _master_sync(root, origin=MANIFEST, gitee=MANIFEST) as observed:
            frozen._synchronize_formal_masters(args, root, {"assets": ASSETS}, FORMAL)
            observed["compatible"].assert_called_once_with(FORMAL, MANIFEST)
            observed["push"].assert_not_called()
            observed["token"].assert_not_called()
            observed["local"].assert_called_once_with(MANIFEST)


def test_master_sync_original_formal_commit_only_advances_expected_old_gitee_base():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        args = _args(root)
        with _master_sync(root, origin=FORMAL, gitee=BASE) as observed:
            frozen._synchronize_formal_masters(args, root, {"assets": ASSETS}, FORMAL)
            observed["push"].assert_called_once()
            assert observed["push"].call_args.kwargs["expected_commit"] == FORMAL
            observed["sync"].assert_called_once_with(FORMAL, origin_already_fetched=True)
            observed["receipt"].assert_not_called()
        with _master_sync(root, origin=FORMAL, gitee=FORMAL) as observed:
            frozen._synchronize_formal_masters(args, root, {"assets": ASSETS}, FORMAL)
            observed["push"].assert_not_called()
            observed["token"].assert_not_called()
            observed["sync"].assert_called_once_with(FORMAL, origin_already_fetched=True)
