"""Run offline release-tool regression tests with requirements-release.txt only.

This intentionally excludes product GUI/import regression and never contacts a
release service or builds an installer. Mocked HTTP and CLI contracts remain
testable; an audit hook rejects accidentally unmocked network and service CLI
operations before they execute.
"""
from __future__ import annotations

import argparse
from contextlib import redirect_stderr, redirect_stdout
import importlib.util
from io import StringIO
import os
from pathlib import Path
import sys
import time
import traceback


ROOT = Path(__file__).resolve().parents[1]
UNIT_DIR = ROOT / "tests" / "unit"
for directory in (ROOT, ROOT / "scripts"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))


def _offline_guard(event: str, args: tuple) -> None:
    """Keep accidental service access out of the release-tool unit suite."""
    if event in {"socket.connect", "socket.getaddrinfo"}:
        raise RuntimeError("Release-tool tests must mock network access")
    if event != "subprocess.Popen":
        return
    executable, argv = args[:2]
    name = Path(str(executable)).name.lower().removesuffix(".exe")
    words = [str(item).lower() for item in argv] if isinstance(argv, (list, tuple)) else []
    if name in {"gh", "curl", "wget", "ssh", "scp", "pyinstaller"}:
        raise RuntimeError("Release-tool tests must mock service and build CLIs")
    if name == "git" and any(word in {"fetch", "push", "pull", "clone", "ls-remote"} for word in words[1:]):
        raise RuntimeError("Release-tool tests must mock remote Git operations")
    if "-m" in words and "pyinstaller" in words:
        raise RuntimeError("Release-tool tests cannot build installers")


def _load(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load {path.name}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _invoke(callback):
    output, errors = StringIO(), StringIO()
    try:
        with redirect_stdout(output), redirect_stderr(errors):
            result = callback()
        return result, "", output.getvalue(), errors.getvalue()
    except (Exception, SystemExit):
        return None, traceback.format_exc(), output.getvalue(), errors.getvalue()


def _failure(label: str, trace: str, output: str, errors: str) -> None:
    print(f"FAIL {label}")
    for detail in (output, errors, trace):
        if detail.strip():
            print(detail.rstrip())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    os.environ.setdefault("BOSS_RESUME_FILTER_DISABLE_GUARD_PERSISTENCE", "1")
    os.environ.setdefault("BOSS_RESUME_FILTER_DISABLE_DATA_MIGRATION", "1")
    sys.addaudithook(_offline_guard)
    files = sorted(set(UNIT_DIR.glob("test_release*.py")) | {
        UNIT_DIR / "test_native_release_gate.py", UNIT_DIR / "test_pr_delivery.py",
    })
    if not files or any(not path.is_file() for path in files):
        print("FAIL release-tool test suite is missing")
        return 1
    total, failures = 0, 0
    started = time.perf_counter()
    for path in files:
        module, trace, output, errors = _invoke(lambda: _load(path))
        if trace:
            failures += 1
            _failure(f"{path.name}::import", trace, output, errors)
            continue
        tests = [getattr(module, name) for name in sorted(dir(module))
                 if name.startswith("test_") and callable(getattr(module, name))]
        if not tests:
            failures += 1
            print(f"FAIL {path.name}: no test functions found")
            continue
        module_failures = 0
        for test in tests:
            total += 1
            _, trace, output, errors = _invoke(test)
            if trace:
                failures += 1
                module_failures += 1
                _failure(f"{path.name}::{test.__name__}", trace, output, errors)
            elif args.verbose:
                print(f"PASS {path.name}::{test.__name__}")
        print(f"{'FAIL' if module_failures else 'PASS'} {path.name}: {len(tests)} tests, {module_failures} failures", flush=True)
    print(f"SUMMARY total={total} failures={failures} elapsed={time.perf_counter() - started:.2f}s")
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
