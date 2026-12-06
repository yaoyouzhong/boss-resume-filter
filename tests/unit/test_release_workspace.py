import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch


TOOLS_DIR = Path(__file__).resolve().parents[2]
if str(TOOLS_DIR / "scripts") not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR / "scripts"))
import release_workspace
from subprocess_utils import hidden_subprocess

subprocess = hidden_subprocess(subprocess)


def _product(root):
    subprocess.run(["git", "init", "--quiet", str(root)], check=True, capture_output=True)
    for name in ("build.py", "CHANGELOG.md", "build-runtime-lock.json"):
        (root / name).write_text("", encoding="utf-8")
    return root


def test_product_root_defaults_without_changing_the_environment():
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop(release_workspace.SELECTOR, None)
        default = Path("/unchanged/tools")
        assert release_workspace.product_root(default) == default
        assert release_workspace.SELECTOR not in os.environ


def test_product_root_resolves_and_revalidates_explicit_selection():
    with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {}, clear=False):
        root = _product(Path(temporary) / "product")
        selected = release_workspace.select_product_root(root / ".")
        assert selected == root.resolve()
        assert os.environ[release_workspace.SELECTOR] == str(selected)
        assert release_workspace.product_root(TOOLS_DIR) == selected
        (root / "build-runtime-lock.json").unlink()
        try:
            release_workspace.product_root(TOOLS_DIR)
        except ValueError as exc:
            assert "identity files" in str(exc)
        else:
            raise AssertionError("Selected product was not revalidated")


def test_product_root_rejects_missing_non_git_and_incomplete_inputs():
    with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {}, clear=False):
        base = Path(temporary)
        not_git = base / "not-git"
        not_git.mkdir()
        incomplete = base / "incomplete"
        subprocess.run(["git", "init", "--quiet", str(incomplete)], check=True, capture_output=True)
        for path in (base / "missing", not_git, incomplete):
            try:
                release_workspace.select_product_root(path)
            except (ValueError, FileNotFoundError):
                pass
            else:
                raise AssertionError(f"Invalid product root was accepted: {path.name}")


def test_selected_product_supplies_data_while_tool_modules_supply_code():
    with tempfile.TemporaryDirectory() as temporary:
        root = _product(Path(temporary) / "product")
        # Importing product code would fail, and reading product identity from
        # the tools checkout would return its real version instead of this one.
        (root / "build.py").write_text("raise RuntimeError('product code executed')\n", encoding="utf-8")
        (root / "gui_main.py").write_text('__version__ = "9.99"\n', encoding="utf-8")
        script = """
import json
from pathlib import Path
import sys
tools, product = (Path(value).resolve() for value in sys.argv[1:])
sys.path[:0] = [str(tools), str(tools / 'scripts')]
from release_workspace import select_product_root
select_product_root(product)
import build, build_runtime, release_ci, release_dispatch, release_runtime
assert Path(build.__file__).resolve() == tools / 'build.py'
assert Path(release_dispatch.__file__).resolve() == tools / 'scripts/release_dispatch.py'
assert build.BASE_DIR == product
assert build.DIST_DIR == product / 'dist'
assert release_ci.BASE_DIR == product
assert release_dispatch.BASE_DIR == product
assert build_runtime.LOCK_PATH == product / 'build-runtime-lock.json'
assert release_runtime.TOOLS_DIR == tools
assert release_runtime.release_python().parent.parent == tools / '.release_venv'
assert build._read_version() == '9.99'
print(json.dumps({'product_data': True, 'independent_tool_code': True}))
"""
        result = subprocess.run(
            [sys.executable, "-c", script, str(TOOLS_DIR), str(root)],
            cwd=TOOLS_DIR, capture_output=True, text=True, check=False,
        )
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == {"product_data": True, "independent_tool_code": True}
