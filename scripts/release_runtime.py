"""Isolated runtime for release orchestration, separate from product builds.

Create ``.release_venv`` in the tools checkout and install
``requirements-release.txt`` there.  This module never installs packages,
changes a product checkout, or substitutes a different platform.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from subprocess_utils import hidden_subprocess


subprocess = hidden_subprocess(subprocess)
TOOLS_DIR = Path(__file__).resolve().parents[1]


def release_python(base_dir: Path | None = None, *, platform: str | None = None) -> Path:
    """Return the native interpreter path without resolving Python symlinks."""
    root = Path(base_dir or TOOLS_DIR) / ".release_venv"
    return root / ("Scripts/python.exe" if (platform or sys.platform) == "win32" else "bin/python")


def run_in_release_venv(entrypoint: str | Path, *, base_dir: Path | None = None) -> None:
    """Re-execute in the tools' isolated venv before any release operation."""
    root = Path(base_dir or TOOLS_DIR).resolve()
    python = release_python(root)
    config_path = root / ".release_venv" / "pyvenv.cfg"
    instructions = (
        "Create an isolated release environment with python -m venv .release_venv, "
        "then install requirements-release.txt with that environment's Python."
    )
    if not python.is_file() or not config_path.is_file():
        raise SystemExit(f"Release virtual environment is missing. {instructions}")
    config = {}
    for line in config_path.read_text(encoding="utf-8").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            config[key.strip().lower()] = value.strip().lower()
    if config.get("include-system-site-packages") != "false":
        raise SystemExit(f"Release virtual environment must exclude system site packages. {instructions}")
    # On POSIX, both a venv Python and system Python can resolve to the same
    # executable.  sys.prefix identifies the environment that is actually active.
    if Path(sys.prefix).resolve() == python.parent.parent.resolve():
        return
    result = subprocess.run([str(python), str(Path(entrypoint).resolve()), *sys.argv[1:]])
    raise SystemExit(result.returncode)
