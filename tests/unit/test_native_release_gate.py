"""No release mutation: exercise exact artifact, runtime and acceptance contracts."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch, Mock
import json
import sys
import os

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import build_runtime
import release_native_acceptance as acceptance
import release_ci
import release_dispatch
import release_flow


def _assets():
    return {name: {"size": 5, "sha256": "a" * 64}
            for names in build_runtime.assets_for_version("2.36").values() for name in names}


def _approved_receipt():
    receipt = acceptance.template("2.36", "b" * 40, "c" * 40, _assets())
    for platform in receipt["platforms"].values():
        platform["status"] = "pass"
        platform["evidence"] = "isolated synthetic test receipt"
    return receipt


def _expect_error(callback, phrase):
    try:
        callback()
    except (ValueError, release_ci.ReleaseAutomationError, release_dispatch.ReleaseDispatchError, release_flow.ReleaseFlowError) as exc:
        assert phrase in str(exc), str(exc)
    else:
        raise AssertionError("Must block continuation")


def test_native_receipt_only_accepts_exact_package_identity_and_both_platforms():
    with TemporaryDirectory() as directory:
        path = Path(directory) / "receipt.json"
        receipt = _approved_receipt()
        def verify():
            return acceptance.verify_receipt(path, "2.36", "b" * 40, "c" * 40, _assets())
        path.write_text(json.dumps(receipt))
        assert verify() == receipt
        receipt["platforms"]["macos"]["status"] = "pending"
        path.write_text(json.dumps(receipt))
        _expect_error(verify, "尚未通过")
        receipt = _approved_receipt()
        receipt["assets"]["BOSS_ResumeFilter.dmg"]["sha256"] = "f" * 64
        path.write_text(json.dumps(receipt))
        _expect_error(verify, "assets")
        receipt = _approved_receipt()
        receipt["platforms"]["windows"]["runtime"]["tk"] = "9.0.4"
        path.write_text(json.dumps(receipt))
        _expect_error(verify, "tk")
        _expect_error(lambda: acceptance.verify_receipt(None, "2.36", "b"*40, "c"*40, _assets()), "必须先")


def test_build_runtime_lock_and_manifest_reject_modified_or_wrong_tree():
    lock = build_runtime.read_lock()
    assert lock["macos"]["tk"] == "9.0.4"
    assert lock["windows"]["tk"] == "8.6.15"
    assert build_runtime.script_patchlevel("package require -exact Tk  9.0.4\n", "tk") == "9.0.4"
    with TemporaryDirectory() as directory:
        root = Path(directory)
        for name in build_runtime.assets_for_version("2.36")["macos"]:
            (root / name).write_bytes(b"synthetic")
        manifest = {
            "schema": 1, "platform": "macos", "source_sha": "a" * 40,
            "source_tree": "b" * 40, "runtime": lock["macos"],
            "assets": {n: {"size": (root / n).stat().st_size, "sha256": build_runtime.sha256(root / n)}
                       for n in build_runtime.assets_for_version("2.36")["macos"]},
        }
        (root / "runtime-macos.json").write_text(json.dumps(manifest))
        build_runtime.verify_staged_manifests(root, "a"*40, "b"*40, ["macos"], version="2.36")
        _expect_error(lambda: build_runtime.verify_staged_manifests(root, "a"*40, "c"*40, ["macos"], version="2.36"), "source identity")
        (root / "BOSS_ResumeFilter.dmg").write_bytes(b"modified")
        _expect_error(lambda: build_runtime.verify_staged_manifests(root, "a"*40, "b"*40, ["macos"], version="2.36"), "manifest")


def test_native_candidate_is_build_only_and_requires_exact_branch():
    with patch.dict(os.environ, {"GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": "workflow_dispatch",
                                "GITHUB_REF_NAME": "codex/release-v2.36"}), \
         patch.object(release_ci, "_git_text", return_value="a"*40), \
         patch.object(release_ci, "_version_at_ref", return_value="2.36"), \
         patch.object(release_ci.build, "_preflight_checks") as gate, \
         patch.object(release_ci, "_write_github_outputs") as outputs, \
         patch.object(release_ci, "_ensure_origin_tag") as tag:
        release_ci.prepare_native_candidate("2.36", "准备原生验收 v2.36")
        gate.assert_called_once()
        assert outputs.call_args.args[1]["release_sha"] == "a"*40
        tag.assert_not_called()
        with patch.dict(os.environ, {"GITHUB_REF_NAME": "master"}):
            _expect_error(lambda: release_ci.prepare_native_candidate("2.36", "准备原生验收 v2.36"), "独立验收分支")


def test_candidate_run_must_match_reviewed_commit_before_merge():
    good = {"headSha": "a"*40, "event": "workflow_dispatch", "conclusion": "success",
            "displayTitle": "Candidate v2.36", "workflowName": "Build & Stage GitHub Release"}
    with patch.object(release_dispatch, "_run_github_json_query", return_value=good):
        release_dispatch.verify_candidate_run(123, "2.36", "a"*40)
        _expect_error(lambda: release_dispatch.verify_candidate_run(123, "2.36", "b"*40), "并非当前审核提交")


def test_dispatch_staged_packages_pauses_without_publication_or_rebuild():
    plan = {"published": False, "staged": True, "tag": "v2.36", "release_sha": "b"*40,
            "runs": [], "content_sha": "c"*64}
    remote = {name: {"size": item["size"], "digest": "sha256:" + item["sha256"]} for name, item in _assets().items()}
    with TemporaryDirectory() as directory, \
         patch.object(release_dispatch, "preflight", return_value=plan), \
         patch.object(release_dispatch, "_print_plan"), \
         patch.object(release_dispatch.release_content_review, "require_approved_content"), \
         patch.object(release_dispatch.release_ci, "require_local_gitee_access"), \
         patch.object(release_dispatch, "_git_text", return_value="c"*40), \
         patch.object(release_dispatch.build, "DIST_DIR", Path(directory)), \
         patch.object(release_dispatch.build, "_verify_github_release_assets_complete", return_value=remote), \
         patch.object(release_dispatch.release_ci, "_write_release_state"), \
         patch.object(release_dispatch, "_dispatch_workflow") as dispatch, \
         patch.object(release_dispatch.release_ci, "finalize_release_local") as finalize:
        result = release_dispatch.dispatch_release("2.36", execute=True, authorization="确认正式发布 v2.36", approved_content_sha="c"*64)
        assert result["mode"] == "awaiting_native_acceptance"
        receipt = json.loads(Path(result["template"]).read_text())
        assert receipt["platforms"]["macos"]["status"] == "pending"
        assert receipt["assets"] == _assets()
        dispatch.assert_not_called()
        finalize.assert_not_called()


def test_dispatch_refuses_fresh_formal_build_without_candidate_run():
    plan = {"published": False, "staged": False, "tag": "v2.36", "release_sha": "b"*40,
            "runs": [], "content_sha": "c"*64}
    with patch.object(release_dispatch, "preflight", return_value=plan), \
         patch.object(release_dispatch, "_print_plan"), \
         patch.object(release_dispatch.release_content_review, "require_approved_content"), \
         patch.object(release_dispatch, "_dispatch_workflow") as dispatch:
        _expect_error(lambda: release_dispatch.dispatch_release("2.36", execute=True, authorization="确认正式发布 v2.36", approved_content_sha="c"*64), "禁止重复构建")
        dispatch.assert_not_called()


def test_direct_finalization_cannot_bypass_native_receipt():
    remote = {name: {"size": item["size"], "digest": "sha256:" + item["sha256"]} for name, item in _assets().items()}
    def git_text(*args):
        return "master" if args[0] == "branch" else "c"*40 if args[-1].endswith("^{tree}") else "b"*40
    with TemporaryDirectory() as directory, \
         patch.object(release_ci, "RELEASE_STATE_PATH", Path(directory) / "state.json"), \
         patch.object(release_ci, "require_local_gitee_access", return_value="synthetic"), \
         patch.object(release_ci, "_ensure_gitee_remote"), \
         patch.object(release_ci, "_working_tree_paths", return_value=set()), \
         patch.object(release_ci, "_git_text", side_effect=git_text), \
         patch.object(release_ci, "_version_at_ref", return_value="2.36"), \
         patch.object(release_ci, "_fetch_and_assert_current_master_compatible"), \
         patch.object(release_ci.build, "_remote_tag_commit", return_value="b"*40), \
         patch.object(release_ci.release_content_review, "review_release_content", return_value={"release_title": "synthetic", "release_body": "synthetic"}), \
         patch.object(release_ci.release_content_review, "require_approved_content"), \
         patch.object(release_ci.build, "_get_github_release_info", return_value={"isDraft": True}), \
         patch.object(release_ci.build, "_verify_github_release_assets_complete", return_value=remote), \
         patch.object(release_ci, "_publish_github_release") as publish:
        _expect_error(lambda: release_ci.finalize_release_local("2.36", "确认正式发布 v2.36", "b"*40, "d"*64), "禁止公开")
        publish.assert_not_called()


def test_flow_pending_native_acceptance_never_cleans_or_remerges():
    state = {"version": "2.36", "phase": "awaiting_native_acceptance", "content_sha": "c"*64,
             "formal_release": {"template": "dist/pending.json"}}
    with patch.object(release_flow, "_read_state", return_value=state), \
         patch.object(release_flow.pr_delivery, "_merge_pr") as merge, \
         patch.object(release_flow, "_cleanup_release_branches") as clean, \
         patch.object(release_flow, "_dispatch_formal_release") as dispatch:
        result = release_flow.confirm_release("2.36", "确认发布 v2.36", approved_content_sha="c"*64)
        assert result["phase"] == "awaiting_native_acceptance"
        merge.assert_not_called()
        clean.assert_not_called()
        dispatch.assert_not_called()

def test_v237_requires_all_six_artifacts_and_rejects_missing_mac_education_receipt():
    import build
    names = build_runtime.assets_for_version("2.37")
    assert len(names["windows"]) == 2 and len(names["macos"]) == 4
    assert "EducationCertificateTool.dmg" not in build_runtime.assets_for_version("2.36")["macos"]
    assert release_ci._macos_release_artifacts("2.37") == names["macos"]
    assert build._downloads_cn_key("EducationCertificateTool.dmg") == "education_macos_dmg"
    assert build._release_downloads("2.37")["education_macos"].endswith("/EducationCertificateTool_mac.zip")
    assets = {name: {"size": 5, "sha256": "a" * 64} for group in names.values() for name in group}
    receipt = acceptance.template("2.37", "b" * 40, "c" * 40, assets)
    with TemporaryDirectory() as directory:
        path = Path(directory) / "receipt.json"
        for platform in receipt["platforms"].values():
            platform.update(status="pass", evidence="synthetic test")
        path.write_text(json.dumps(receipt))
        assert acceptance.verify_receipt(path, "2.37", "b" * 40, "c" * 40, assets) == receipt
        del receipt["platforms"]["macos"]["verified_assets"]["EducationCertificateTool.dmg"]
        path.write_text(json.dumps(receipt))
        _expect_error(lambda: acceptance.verify_receipt(path, "2.37", "b" * 40, "c" * 40, assets), "实测附件身份不一致")


def test_v237_staged_manifest_requires_both_education_mac_packages():
    names = build_runtime.assets_for_version("2.37")["macos"]
    with TemporaryDirectory() as directory:
        root = Path(directory)
        for name in names:
            (root / name).write_bytes(b"synthetic")
        manifest = {
            "schema": 1, "platform": "macos", "source_sha": "a" * 40,
            "source_tree": "b" * 40, "runtime": build_runtime.read_lock()["macos"],
            "assets": {n: {"size": (root / n).stat().st_size, "sha256": build_runtime.sha256(root / n)} for n in names},
        }
        (root / "runtime-macos.json").write_text(json.dumps(manifest))
        build_runtime.verify_staged_manifests(root, "a"*40, "b"*40, ["macos"], version="2.37")
        del manifest["assets"]["EducationCertificateTool_mac.zip"]
        (root / "runtime-macos.json").write_text(json.dumps(manifest))
        _expect_error(lambda: build_runtime.verify_staged_manifests(root, "a"*40, "b"*40, ["macos"], version="2.37"), "manifest")
