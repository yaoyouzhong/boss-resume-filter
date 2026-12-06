"""Bind explicit native acceptance to exact staged release bytes."""
from __future__ import annotations

import json
from pathlib import Path
import re

import build_runtime

MIN_VERSION = (2, 36)


def required(version):
    return tuple(map(int, version.removeprefix("v").split("."))) >= MIN_VERSION


def asset_identity(assets, expected_names, digest_getter):
    result = {}
    for name in expected_names:
        item = assets.get(name) or {}
        digest = str(digest_getter(item) or "").lower()
        size = item.get("size")
        if not isinstance(size, int) or size <= 0 or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError(f"Missing staged asset identity: {name}")
        result[name] = {"size": size, "sha256": digest}
    return result


def template(version, release_sha, source_tree, assets):
    return {
        "schema": 1,
        "version": version,
        "release_sha": release_sha,
        "source_tree": source_tree,
        "assets": assets,
        "platforms": {
            name: {
                "status": "pending",
                "runtime": {key: build_runtime.read_lock()[name][key] for key in ("python", "tcl", "tk", "pyinstaller", "machine")},
                "verified_assets": {asset: assets[asset] for asset in build_runtime.assets_for_version(version)[name]},
                "evidence": "",
            }
            for name in build_runtime.PLATFORMS
        },
    }


def verify_receipt(path, version, release_sha, source_tree, assets):
    if path is None:
        raise ValueError("必须先完成实际正式安装包双端原生验收")
    receipt = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(receipt, dict):
        raise ValueError("原生验收凭证格式错误")
    for key, expected in (
        ("schema", 1), ("version", version), ("release_sha", release_sha),
        ("source_tree", source_tree), ("assets", assets),
    ):
        if receipt.get(key) != expected:
            raise ValueError(f"原生验收凭证 {key} 与暂存正式包不一致")
    if not isinstance(receipt.get("platforms"), dict) or set(receipt["platforms"]) != set(build_runtime.PLATFORMS):
        raise ValueError("必须提交 Windows 和 macOS 双端验收")
    for name, record in receipt["platforms"].items():
        if not isinstance(record, dict) or record.get("status") != "pass" or not str(record.get("evidence") or "").strip():
            raise ValueError(f"{name} 尚未通过原生验收")
        build_runtime.verify_runtime(name, record.get("runtime", {}))
        if record.get("verified_assets") != {asset: assets[asset] for asset in build_runtime.assets_for_version(version)[name]}:
            raise ValueError(f"{name} 实测附件身份不一致")
    return receipt
