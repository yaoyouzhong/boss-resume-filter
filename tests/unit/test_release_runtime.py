import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
import release_runtime


def _environment(root, *, isolated=True):
    python = release_runtime.release_python(root)
    python.parent.mkdir(parents=True)
    python.touch()
    config = python.parent.parent / "pyvenv.cfg"
    config.write_text(
        f"include-system-site-packages = {'false' if isolated else 'true'}\n",
        encoding="utf-8",
    )
    return python


def test_release_runtime_uses_native_paths_and_separate_build_environment():
    root = Path("/tools")
    assert release_runtime.release_python(root, platform="linux") == root / ".release_venv/bin/python"
    assert release_runtime.release_python(root, platform="darwin") == root / ".release_venv/bin/python"
    assert release_runtime.release_python(root, platform="win32") == root / ".release_venv/Scripts/python.exe"


def test_release_runtime_reexecutes_with_arguments_and_preserves_failure():
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        python = _environment(root)
        entrypoint = root / "scripts/release_dispatch.py"
        with (
            patch.object(release_runtime.sys, "prefix", str(root / "system")),
            patch.object(release_runtime.sys, "argv", [str(entrypoint), "--candidate-run-id", "47645612324"]),
            patch.object(release_runtime.subprocess, "run", return_value=SimpleNamespace(returncode=7)) as run,
        ):
            try:
                release_runtime.run_in_release_venv(entrypoint, base_dir=root)
            except SystemExit as exc:
                assert exc.code == 7
            else:
                raise AssertionError("release runtime did not re-execute")
        run.assert_called_once_with([str(python.resolve()), str(entrypoint.resolve()), "--candidate-run-id", "47645612324"])


def test_release_runtime_uses_prefix_even_when_python_is_a_system_symlink():
    if sys.platform == "win32":
        return  # POSIX venv symlink behavior; Windows may require a symlink privilege.
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        python = _environment(root)
        python.unlink()
        python.symlink_to(sys.executable)
        with (
            patch.object(release_runtime.sys, "prefix", str(python.parent.parent)),
            patch.object(release_runtime.subprocess, "run") as run,
        ):
            release_runtime.run_in_release_venv(root / "entry.py", base_dir=root)
        run.assert_not_called()


def test_release_runtime_rejects_unisolated_or_missing_environments_before_operations():
    for isolated in (False, None):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            if isolated is not None:
                _environment(root, isolated=isolated)
            with patch.object(release_runtime.subprocess, "run") as run:
                try:
                    release_runtime.run_in_release_venv(root / "entry.py", base_dir=root)
                except SystemExit as exc:
                    assert "requirements-release.txt" in str(exc)
                else:
                    raise AssertionError("unsafe release runtime was accepted")
            run.assert_not_called()
