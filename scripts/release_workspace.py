"""Select product data separately from the checked-out release tool code.

Only the frozen-release recovery entry point sets this selector. Imports still
come from the tool checkout; version, content, Git, caches and journals belong
to the explicitly selected product worktree.
"""
from __future__ import annotations

import os
from pathlib import Path

SELECTOR = "BOSS_RELEASE_PRODUCT_ROOT"


def select_product_root(path: Path) -> Path:
    root = path.expanduser().resolve(strict=True)
    if not root.is_dir() or not (root / ".git").exists():
        raise ValueError("Product root must be an existing Git worktree")
    if not all((root / name).is_file() for name in ("build.py", "CHANGELOG.md", "build-runtime-lock.json")):
        raise ValueError("Product worktree lacks release identity files")
    os.environ[SELECTOR] = str(root)
    return root


def product_root(default: Path) -> Path:
    selected = os.environ.get(SELECTOR)
    return select_product_root(Path(selected)) if selected else default
