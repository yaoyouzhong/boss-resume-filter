"""Fail-closed formal build runtime and artifact provenance checks."""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
from pathlib import Path
import platform
import re
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from subprocess_utils import hidden_subprocess  # noqa: E402
subprocess = hidden_subprocess(subprocess)
from release_workspace import product_root  # noqa: E402
ROOT = product_root(ROOT)
LOCK_PATH = ROOT / "build-runtime-lock.json"
PLATFORMS = ("windows", "macos")

def assets_for_version(version):
    from build import _release_platform_asset_names
    return {name: _release_platform_asset_names(version, name) for name in PLATFORMS}


def current_version():
    from build import _read_version
    return _read_version()


def read_lock():
    return json.loads(LOCK_PATH.read_text(encoding="utf-8"))


def sha256(path):
    with Path(path).open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def script_patchlevel(text, package):
    pattern = rf"(?mi)^\s*package\s+require\s+-exact\s+{package}\s+([0-9.]+)\s*$"
    match = re.search(pattern, text)
    if not match:
        raise ValueError(f"Cannot establish exact {package} patchlevel")
    return match.group(1)


def _library_path(discovered, data_dir, names):
    if discovered and Path(discovered).is_file():
        return Path(discovered)
    # Relocatable standalone Pythons can hide dependencies from PyInstaller's
    # discovery helper. The locked distribution ships them beside the scripts.
    base = Path(data_dir).parent
    roots = (base, Path(sys.base_prefix) / "DLLs")
    matches = {path.resolve() for root in roots for name in names if (path := root / name).is_file()}
    if len(matches) != 1:
        raise ValueError(f"Cannot establish exact shared library: {names}")
    return matches.pop()


def runtime_record():
    # PyInstaller discovers its actual library paths without needing a GUI.
    import tkinter as tk
    from PyInstaller.utils.hooks.tcl_tk import tcltk_info
    tcl = tk.Tcl()
    tcl_data = Path(tcltk_info.tcl_data_dir)
    tk_data = Path(tcltk_info.tk_data_dir)
    tcl_library = _library_path(tcltk_info.tcl_shared_library, tcl_data,
                                ("libtcl9.0.dylib", "libtcl9.0.so", "tcl86t.dll"))
    tk_library = _library_path(tcltk_info.tk_shared_library, tk_data,
                               ("libtcl9tk9.0.dylib", "libtcl9tk9.0.so", "tk86t.dll"))
    actual = {
        "python": platform.python_version(),
        "tcl": str(tcl.call("info", "patchlevel")),
        "tk": script_patchlevel((tk_data / "tk.tcl").read_text(encoding="utf-8"), "tk"),
        "pyinstaller": importlib.metadata.version("PyInstaller"),
        "machine": platform.machine(),
        "tcl_library_sha256": sha256(tcl_library),
        "tk_library_sha256": sha256(tk_library),
    }
    if actual["tcl"] != script_patchlevel((tcl_data / "init.tcl").read_text(encoding="utf-8"), "tcl"):
        raise ValueError("Loaded Tcl and Tcl data differ")
    return actual


def verify_runtime(platform_name, actual):
    expected = read_lock()[platform_name]
    for key in ("python", "tcl", "tk", "pyinstaller", "machine"):
        if str(actual.get(key, "")).lower() != expected[key].lower():
            raise ValueError(f"{platform_name} {key}: expected {expected[key]}, got {actual.get(key)}")


def _package_scripts(path):
    """Inspect bundled Tcl/Tk scripts without executing the frozen app."""
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as archive:
            return {
                name: script_patchlevel(archive.read(next(n for n in archive.namelist() if n.endswith(f"/{filename}"))).decode("utf-8"), name)
                for name, filename in (("tcl", "init.tcl"), ("tk", "tk.tcl"))
            }
    from PyInstaller.archive.readers import CArchiveReader
    archive = CArchiveReader(str(path))
    return {
        name: script_patchlevel(archive.extract(next(n for n in archive.toc if n.replace("\\", "/").endswith(f"/{filename}"))).decode("utf-8"), name)
        for name, filename in (("tcl", "init.tcl"), ("tk", "tk.tcl"))
    }


def manifest(platform_name, dist_dir, version=None):
    actual = runtime_record()
    verify_runtime(platform_name, actual)
    files = {}
    for name in assets_for_version(version or current_version())[platform_name]:
        path = dist_dir / name
        if path.suffix in (".zip", ".exe"):
            for key, value in _package_scripts(path).items():
                if value != actual[key]:
                    raise ValueError(f"{name} bundled {key} differs from verified runtime")
        files[name] = {"size": path.stat().st_size, "sha256": sha256(path)}
    return {
        "schema": 1,
        "platform": platform_name,
        "source_sha": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "source_tree": subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], cwd=ROOT, text=True).strip(),
        "runtime": actual,
        "assets": files,
        "dependencies": sorted(f"{d.metadata['Name']}=={d.version}" for d in importlib.metadata.distributions() if d.metadata.get("Name")),
    }



def verify_staged_manifests(dist_dir, source_sha, source_tree, platforms, version=None):
    """Prove downloaded artifacts match their verified build manifests and tree."""
    for name in platforms:
        data = json.loads((dist_dir / f"runtime-{name}.json").read_text(encoding="utf-8"))
        if data.get("schema") != 1 or data.get("platform") != name:
            raise ValueError(f"Invalid manifest: {name}")
        if data.get("source_sha") != source_sha or data.get("source_tree") != source_tree:
            raise ValueError(f"Build source identity differs: {name}")
        verify_runtime(name, data.get("runtime", {}))
        expected = {}
        for asset in assets_for_version(version or current_version())[name]:
            path = dist_dir / asset
            expected[asset] = {"size": path.stat().st_size, "sha256": sha256(path)}
        if data.get("assets") != expected:
            raise ValueError(f"Staged package differs from its build manifest: {name}")
        print(f"Verified exact {name} artifacts from {source_sha}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("verify", "manifest", "verify-staged"))
    parser.add_argument("--platform", choices=PLATFORMS)
    parser.add_argument("--source-sha")
    parser.add_argument("--platforms", nargs="+", choices=PLATFORMS)
    parser.add_argument("--dist", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    if args.action == "verify-staged":
        if not args.source_sha or not args.platforms:
            parser.error("verify-staged requires source SHA and platforms")
        tree = subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], cwd=ROOT, text=True).strip()
        verify_staged_manifests(args.dist, args.source_sha, tree, args.platforms)
        return
    if not args.platform:
        parser.error("platform is required")
    if args.action == "verify":
        actual = runtime_record()
        verify_runtime(args.platform, actual)
        print(json.dumps(actual, ensure_ascii=False, indent=2))
    else:
        result = manifest(args.platform, args.dist)
        target = args.dist / f"runtime-{args.platform}.json"
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, StopIteration, KeyError) as exc:
        print(f"Runtime verification failed: {exc}", file=sys.stderr)
        sys.exit(1)
