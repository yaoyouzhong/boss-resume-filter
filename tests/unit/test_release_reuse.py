"""Offline acceptance reuse tests use synthetic package bytes only."""
from copy import deepcopy
from contextlib import contextmanager
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
SPEC = importlib.util.spec_from_file_location(
    "boss_release_reuse", ROOT / "scripts" / "release_reuse.py",
)
assert SPEC and SPEC.loader
reuse = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(reuse)

VERSION = "2.37"
CANDIDATE = "a" * 40
TREE = "b" * 40
FORMAL = "c" * 40
RUN = 1234
STAGE = 5678


@contextmanager
def _raises(text):
    try:
        yield
    except ValueError as exc:
        assert text in str(exc), str(exc)
    else:
        raise AssertionError(f"Expected rejection: {text}")


def _fixture(root):
    cache = root / "candidate"
    cache.mkdir()
    names = reuse.build_runtime.assets_for_version(VERSION)
    assets = {}
    for name in (name for platform_names in names.values() for name in platform_names):
        content = f"synthetic fixture bytes for {name}".encode()
        (cache / name).write_bytes(content)
        assets[name] = {"size": len(content), "sha256": hashlib.sha256(content).hexdigest()}
    candidate = reuse.release_native_acceptance.template(VERSION, CANDIDATE, TREE, assets)
    candidate.update({
        "candidate_run_id": RUN,
        "user_authorization": "接受限制，确认发布 v2.37",
        "record_state": "Only approved test coverage passed; real Chrome remains untested.",
    })
    for platform, record in candidate["platforms"].items():
        record["status"] = "pass"
        record["evidence"] = f"Approved synthetic {platform} acceptance; real external model not tested."
        record["limitations"] = ["No real business data used", "Ad hoc signature not notarized"]
        manifest = {
            "schema": 1, "platform": platform, "source_sha": CANDIDATE,
            "source_tree": TREE, "runtime": record["runtime"],
            "assets": record["verified_assets"], "dependencies": [],
        }
        (cache / f"runtime-{platform}.json").write_text(json.dumps(manifest), encoding="utf-8")
    receipt = root / "candidate-acceptance.json"
    receipt.write_text(json.dumps(candidate), encoding="utf-8")
    template = reuse.release_native_acceptance.template(VERSION, FORMAL, TREE, deepcopy(assets))
    return cache, receipt, candidate, template, assets


def _verify(cache, receipt):
    return reuse.verify_candidate_cache(cache, receipt, VERSION, CANDIDATE, TREE, RUN)


def _bind(candidate, template, assets):
    return reuse.bind_formal_receipt(
        candidate, template, assets, VERSION, CANDIDATE, FORMAL, TREE, RUN, STAGE,
    )


def test_candidate_cache_verifies_real_manifests_and_all_synthetic_bytes():
    with tempfile.TemporaryDirectory() as temp:
        cache, receipt, candidate, _, _ = _fixture(Path(temp))
        assert _verify(cache, receipt) == candidate


def test_candidate_cache_rejects_package_tamper_even_when_size_is_preserved():
    with tempfile.TemporaryDirectory() as temp:
        cache, receipt, _, _, assets = _fixture(Path(temp))
        path = cache / next(iter(assets))
        original = path.read_bytes()
        path.write_bytes(b"X" + original[1:])
        with _raises("Staged package differs"):
            _verify(cache, receipt)


def test_candidate_cache_rejects_manifest_from_another_tree_or_run():
    with tempfile.TemporaryDirectory() as temp:
        cache, receipt, candidate, _, _ = _fixture(Path(temp))
        manifest_path = cache / "runtime-macos.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["source_tree"] = "d" * 40
        manifest_path.write_text(json.dumps(manifest))
        with _raises("Build source identity differs"):
            _verify(cache, receipt)
        candidate["candidate_run_id"] += 1
        receipt.write_text(json.dumps(candidate))
        with _raises("run ID differs"):
            _verify(cache, receipt)


def test_candidate_cache_requires_exact_asset_set_and_no_symlink():
    with tempfile.TemporaryDirectory() as temp:
        cache, receipt, _, _, assets = _fixture(Path(temp))
        extra = cache / "unexpected.exe"
        extra.write_bytes(b"unexpected")
        with _raises("unexpected entries"):
            _verify(cache, receipt)
        extra.unlink()
        asset = cache / next(iter(assets))
        moved = Path(temp) / "outside-bytes"
        asset.rename(moved)
        asset.symlink_to(moved)
        with _raises("non-symlink"):
            _verify(cache, receipt)


def test_candidate_receipt_rejects_missing_acceptance_and_unapproved_platform():
    with tempfile.TemporaryDirectory() as temp:
        cache, receipt, candidate, _, _ = _fixture(Path(temp))
        candidate["user_authorization"] = ""
        receipt.write_text(json.dumps(candidate))
        with _raises("explicit user acceptance"):
            _verify(cache, receipt)
        candidate["user_authorization"] = "接受限制，确认发布 v2.37"
        candidate["platforms"]["macos"]["status"] = "pending"
        receipt.write_text(json.dumps(candidate))
        with _raises("尚未通过原生验收"):
            _verify(cache, receipt)


def test_formal_binding_preserves_limitations_and_original_inputs():
    with tempfile.TemporaryDirectory() as temp:
        _, _, candidate, template, assets = _fixture(Path(temp))
        original_candidate, original_template = deepcopy(candidate), deepcopy(template)
        result = _bind(candidate, template, assets)
        assert candidate == original_candidate
        assert template == original_template
        assert result["release_sha"] == FORMAL
        assert result["candidate_sha"] == CANDIDATE
        assert result["candidate_run_id"] == RUN
        assert result["stage_run_id"] == STAGE
        assert result["candidate_acceptance"] == candidate
        assert result["user_authorization"] == candidate["user_authorization"]
        for platform, record in result["platforms"].items():
            assert record == candidate["platforms"][platform]
            assert record["runtime"] == template["platforms"][platform]["runtime"]


def test_formal_binding_rejects_changed_draft_and_formal_commit():
    with tempfile.TemporaryDirectory() as temp:
        _, _, candidate, template, assets = _fixture(Path(temp))
        changed_assets = deepcopy(assets)
        changed_assets[next(iter(assets))]["sha256"] = "f" * 64
        matching_changed_template = deepcopy(template)
        matching_changed_template["assets"] = deepcopy(changed_assets)
        with _raises("Draft bytes differ"):
            _bind(candidate, matching_changed_template, changed_assets)
        template["release_sha"] = CANDIDATE
        with _raises("release_sha differs"):
            _bind(candidate, template, assets)


def test_formal_binding_checks_original_template_before_copying_status():
    with tempfile.TemporaryDirectory() as temp:
        _, _, candidate, template, assets = _fixture(Path(temp))
        template["platforms"]["macos"]["status"] = "pass"
        with _raises("not unmodified"):
            _bind(candidate, template, assets)
        template["platforms"]["macos"]["status"] = "pending"
        template["platforms"]["macos"]["runtime"]["tk"] = "8.6.15"
        with _raises("macos tk"):
            _bind(candidate, template, assets)


def test_formal_binding_rejects_mismatched_manifest_assets_and_run_provenance():
    with tempfile.TemporaryDirectory() as temp:
        _, _, candidate, template, assets = _fixture(Path(temp))
        template["candidate_run_id"] = RUN + 1
        with _raises("candidate_run_id differs"):
            _bind(candidate, template, assets)
        template.pop("candidate_run_id")
        template["platforms"]["windows"]["verified_assets"] = {}
        with _raises("verified_assets differs"):
            _bind(candidate, template, assets)


def test_cache_copy_is_idempotent_and_does_not_fabricate_completion_state():
    with tempfile.TemporaryDirectory() as temp:
        cache, _, _, _, assets = _fixture(Path(temp))
        target = Path(temp) / "mirror"
        result = reuse.copy_verified_cache(cache, target, assets)
        assert set(result) == set(assets)
        assert {path.name for path in target.iterdir()} == set(assets)
        with patch.object(reuse.shutil, "copyfileobj", side_effect=AssertionError("must reuse")):
            assert reuse.copy_verified_cache(cache, target, assets) == result
        for name, identity in assets.items():
            assert reuse.build_runtime.sha256(target / name) == identity["sha256"]


def test_cache_copy_rejects_conflicts_before_copying_any_other_file():
    with tempfile.TemporaryDirectory() as temp:
        cache, _, _, _, assets = _fixture(Path(temp))
        target = Path(temp) / "mirror"
        target.mkdir()
        conflict = next(iter(assets))
        (target / conflict).write_bytes(b"foreign bytes")
        with _raises("Cached asset bytes differ"):
            reuse.copy_verified_cache(cache, target, assets)
        assert {path.name for path in target.iterdir()} == {conflict}
        assert (target / conflict).read_bytes() == b"foreign bytes"


def test_cache_copy_rejects_symlinks_and_unexpected_identity_names():
    with tempfile.TemporaryDirectory() as temp:
        cache, _, _, _, assets = _fixture(Path(temp))
        target = Path(temp) / "mirror"
        target.symlink_to(cache, target_is_directory=True)
        with _raises("cannot be a symlink"):
            reuse.copy_verified_cache(cache, target, assets)
        with _raises("Unexpected release asset name"):
            reuse.copy_verified_cache(cache, Path(temp) / "safe", {"../outside.exe": next(iter(assets.values()))})


def test_formal_binding_rejects_invalid_stage_id_and_extra_asset():
    with tempfile.TemporaryDirectory() as temp:
        _, _, candidate, template, assets = _fixture(Path(temp))
        with _raises("Invalid stage run ID"):
            reuse.bind_formal_receipt(candidate, template, assets, VERSION, CANDIDATE, FORMAL, TREE, RUN, True)
        candidate["assets"]["extra.exe"] = {"size": 1, "sha256": "d" * 64}
        with _raises("version contract"):
            _bind(candidate, template, assets)
