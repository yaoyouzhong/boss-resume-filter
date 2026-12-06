"""Reuse accepted candidate bytes only after proving the formal identities match.

This module does not build packages, change remote state, or mark downloads as
complete. Its inputs are the actual candidate receipt, downloaded manifests,
formal Draft template and normalized Draft asset identities.
"""
from __future__ import annotations

from copy import deepcopy
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any

import build_runtime
import release_native_acceptance


def _document(value: dict[str, Any] | str | Path) -> dict[str, Any]:
    if isinstance(value, dict):
        return deepcopy(value)
    path = Path(value)
    _plain_file(path)
    result = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(result, dict):
        raise ValueError("Acceptance document must be an object")
    return result


def _plain_file(path: Path) -> None:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Expected a regular, non-symlink file: {path.name}")


def _directory(path: str | Path) -> Path:
    result = Path(path)
    if result.is_symlink() or not result.is_dir():
        raise ValueError("Expected a regular, non-symlink cache directory")
    return result


def _run_id(value: int, label: str) -> None:
    if type(value) is not int or value <= 0:
        raise ValueError(f"Invalid {label} run ID")


def _git_identity(value: str, label: str) -> None:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40}", value):
        raise ValueError(f"Invalid {label} identity")


def _assets(value: Any, version: str | None = None) -> dict[str, dict[str, Any]]:
    if not isinstance(value, dict) or not value:
        raise ValueError("Missing asset identities")
    if version is not None:
        expected = {
            name for names in build_runtime.assets_for_version(version).values()
            for name in names
        }
        if set(value) != expected:
            raise ValueError("Asset names differ from the version contract")
    else:
        # copy_verified_cache receives a normalized identity map, never paths.
        allowed = {
            "BOSS_ResumeFilter.exe", "EducationCertificateTool.exe",
            "BOSS_ResumeFilter_mac.zip", "BOSS_ResumeFilter.dmg",
            "EducationCertificateTool_mac.zip", "EducationCertificateTool.dmg",
        }
        if not set(value).issubset(allowed):
            raise ValueError("Unexpected release asset name")
    result = {}
    for name, identity in value.items():
        if not isinstance(identity, dict) or set(identity) != {"size", "sha256"}:
            raise ValueError(f"Invalid asset identity: {name}")
        size, digest = identity["size"], identity["sha256"]
        if type(size) is not int or size <= 0:
            raise ValueError(f"Invalid asset size: {name}")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError(f"Invalid asset digest: {name}")
        result[name] = {"size": size, "sha256": digest}
    return result


def _verify_receipt(
    document: dict[str, Any], version: str, release_sha: str,
    source_tree: str, assets: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    # Keep the existing release acceptance checker as the single pass/evidence
    # contract. Temporary JSON contains release evidence only, never credentials.
    with tempfile.TemporaryDirectory(prefix="release-acceptance-check-") as temp:
        path = Path(temp) / "receipt.json"
        path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
        return release_native_acceptance.verify_receipt(
            path, version, release_sha, source_tree, assets,
        )


def _candidate(
    value: dict[str, Any] | str | Path, version: str, candidate_sha: str,
    source_tree: str, candidate_run_id: int,
) -> dict[str, Any]:
    _git_identity(candidate_sha, "candidate commit")
    _git_identity(source_tree, "source tree")
    _run_id(candidate_run_id, "candidate")
    result = _document(value)
    assets = _assets(result.get("assets"), version)
    if result.get("candidate_run_id") != candidate_run_id:
        raise ValueError("Candidate receipt run ID differs")
    if not isinstance(result.get("user_authorization"), str) or not result["user_authorization"].strip():
        raise ValueError("Candidate receipt lacks explicit user acceptance")
    return _verify_receipt(result, version, candidate_sha, source_tree, assets)


def _verify_bytes(path: Path, expected: dict[str, Any]) -> None:
    _plain_file(path)
    if path.stat().st_size != expected["size"] or build_runtime.sha256(path) != expected["sha256"]:
        raise ValueError(f"Cached asset bytes differ: {path.name}")


def verify_candidate_cache(
    cache: str | Path, receipt_path: str | Path, version: str,
    candidate_sha: str, source_tree: str, candidate_run_id: int,
) -> dict[str, Any]:
    """Verify accepted candidate receipt, both manifests and every cached byte."""
    receipt = _candidate(receipt_path, version, candidate_sha, source_tree, candidate_run_id)
    directory = _directory(cache)
    expected_names = set(receipt["assets"]) | {
        f"runtime-{platform}.json" for platform in build_runtime.PLATFORMS
    }
    if {item.name for item in directory.iterdir()} != expected_names:
        raise ValueError("Candidate cache has missing or unexpected entries")
    for name in expected_names:
        _plain_file(directory / name)
    build_runtime.verify_staged_manifests(
        directory, candidate_sha, source_tree, build_runtime.PLATFORMS, version=version,
    )
    for name, identity in receipt["assets"].items():
        _verify_bytes(directory / name, identity)
    return receipt


def bind_formal_receipt(
    candidate_receipt: dict[str, Any] | str | Path,
    formal_template: dict[str, Any] | str | Path,
    draft_assets: dict[str, dict[str, Any]], version: str,
    candidate_sha: str, formal_sha: str, source_tree: str,
    candidate_run_id: int, stage_run_id: int,
) -> dict[str, Any]:
    """Bind prior acceptance to an unchanged actual Draft without broadening it.

    The caller must obtain the template, normalized asset identities and stage
    run from the actual formal Draft. These values cannot come from candidate
    assumptions. All template identities are checked before any status changes.
    """
    candidate = _candidate(candidate_receipt, version, candidate_sha, source_tree, candidate_run_id)
    _git_identity(formal_sha, "formal commit")
    _run_id(stage_run_id, "stage")
    actual = _document(formal_template)
    identities = _assets(draft_assets, version)
    for key, expected in (
        ("schema", 1), ("version", version), ("release_sha", formal_sha),
        ("source_tree", source_tree), ("assets", identities),
    ):
        if actual.get(key) != expected:
            raise ValueError(f"Formal Draft template {key} differs")
    if identities != candidate["assets"]:
        raise ValueError("Formal Draft bytes differ from accepted candidate")
    for key, expected in (("candidate_run_id", candidate_run_id), ("stage_run_id", stage_run_id)):
        if key in actual and actual[key] != expected:
            raise ValueError(f"Formal Draft template {key} differs")
    platforms = actual.get("platforms")
    if not isinstance(platforms, dict) or set(platforms) != set(build_runtime.PLATFORMS):
        raise ValueError("Formal Draft template lacks both platforms")
    for platform, record in platforms.items():
        accepted = candidate["platforms"][platform]
        if not isinstance(record, dict) or record.get("status") != "pending" or record.get("evidence") != "":
            raise ValueError(f"Formal Draft template is not unmodified: {platform}")
        build_runtime.verify_runtime(platform, record.get("runtime", {}))
        for key in ("runtime", "verified_assets"):
            if record.get(key) != accepted.get(key):
                raise ValueError(f"Formal Draft template {platform} {key} differs")

    # Every identity above is proven before copying acceptance. Preserve all
    # limitations and explicit user risk acceptance in the original document.
    bound = deepcopy(actual)
    for platform, record in bound["platforms"].items():
        accepted = candidate["platforms"][platform]
        for key, value in accepted.items():
            if key not in {"runtime", "verified_assets"}:
                record[key] = deepcopy(value)
    bound.update({
        "candidate_sha": candidate_sha,
        "candidate_run_id": candidate_run_id,
        "stage_run_id": stage_run_id,
        "user_authorization": candidate["user_authorization"],
        "candidate_acceptance": deepcopy(candidate),
    })
    return _verify_receipt(bound, version, formal_sha, source_tree, identities)


def copy_verified_cache(
    source: str | Path, target: str | Path,
    assets: dict[str, dict[str, Any]],
) -> dict[str, Path]:
    """Copy exact original bytes once; matching cache entries are reused."""
    identities = _assets(assets)
    origin = _directory(source)
    destination = Path(target)
    if destination.is_symlink():
        raise ValueError("Mirror cache directory cannot be a symlink")
    if destination.exists() and not destination.is_dir():
        raise ValueError("Mirror cache target is not a directory")
    # Detect every conflict before starting transfers. No cached identity or
    # downloaded/completed transaction marker is created by this operation.
    for name, identity in identities.items():
        _verify_bytes(origin / name, identity)
        if (destination / name).exists() or (destination / name).is_symlink():
            _verify_bytes(destination / name, identity)
    destination.mkdir(parents=True, exist_ok=True)
    for name, identity in identities.items():
        output = destination / name
        if output.exists():
            _verify_bytes(output, identity)
            continue
        handle, temp_name = tempfile.mkstemp(prefix=f".{name}.", suffix=".copy", dir=destination)
        temporary = Path(temp_name)
        try:
            with os.fdopen(handle, "wb") as stream, (origin / name).open("rb") as input_stream:
                shutil.copyfileobj(input_stream, stream)
                stream.flush()
                os.fsync(stream.fileno())
            _verify_bytes(temporary, identity)
            try:
                # Atomic and no-overwrite, including a destination created by
                # another process while copying. Never replace an unknown file.
                os.link(temporary, output)
            except FileExistsError:
                _verify_bytes(output, identity)
            _verify_bytes(output, identity)
        finally:
            temporary.unlink(missing_ok=True)
    return {name: destination / name for name in identities}
