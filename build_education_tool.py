"""构建独立的学历证书核验助手（Windows / macOS）。"""
from __future__ import annotations

import argparse
import os
import plistlib
import subprocess
import sys
import tempfile
from pathlib import Path

from build import (
    _check_tkinter_packaging_support,
    _create_mac_zip,
    _create_mac_dmg,
    _read_version,
    _set_macos_bundle_version,
    _pyinstaller_tk_args,
    run_in_venv,
)
from subprocess_utils import hidden_subprocess

subprocess = hidden_subprocess(subprocess)

BASE_DIR = Path(__file__).resolve().parent
PACK_ENV_DIR = BASE_DIR / "pack_venv"
PACK_PYTHON = PACK_ENV_DIR / ("bin/python" if sys.platform == "darwin" else "Scripts/python.exe")
PACK_CONFIG = PACK_ENV_DIR / "pyvenv.cfg"
MAC_BUNDLE_ID = "com.boss.education-certificate-tool"


def _prune_demo_data_in_spec(spec_path: Path) -> None:
    """Remove only Tk demonstration assets after all data hooks have run."""
    source = spec_path.read_text(encoding="utf-8")
    anchor = "pyz = PYZ(a.pure)"
    if source.count(anchor) != 1:
        raise RuntimeError("PyInstaller spec 结构发生变化，无法安全裁剪 Tk 示例")
    pruning = (
        "a.datas = [item for item in a.datas "
        "if not item[0].replace('\\\\', '/').startswith('_tk_data/demos/')]\n"
    )
    spec_path.write_text(source.replace(anchor, pruning + anchor), encoding="utf-8")


def _education_tk_args() -> tuple[list[str], dict[str, str]]:
    """Map the shared Conda Tcl/Tk files to PyInstaller runtime-hook paths."""
    arguments, environment = _pyinstaller_tk_args()
    mapped_arguments = [
        argument.replace(r";tcl\tcl8.6", ";_tcl_data").replace(
            r";tcl\tk8.6",
            ";_tk_data",
        )
        for argument in arguments
    ]
    if sys.platform != "darwin":
        environment["EDUCATION_TOOL_TK_FALLBACK"] = "1"
    else:
        environment.pop("EDUCATION_TOOL_TK_FALLBACK", None)
    return mapped_arguments, environment


def _check_pack_environment() -> None:
    """Require the repository's isolated packaging environment."""
    if not PACK_PYTHON.is_file() or not PACK_CONFIG.is_file():
        raise RuntimeError(f"独立打包环境不存在：{PACK_PYTHON}")

    config_text = PACK_CONFIG.read_text(encoding="utf-8", errors="replace")
    if "include-system-site-packages = false" not in config_text.lower():
        raise RuntimeError("pack_venv 未隔离系统依赖，已停止学历工具构建")


def _resolve_build_python(ci: bool) -> Path:
    """Use hosted Python only in the guarded Windows release workflow."""
    if ci:
        windows = sys.platform == "win32" and os.name == "nt" and os.environ.get("RUNNER_OS") == "Windows"
        macos = sys.platform == "darwin" and os.environ.get("RUNNER_OS") == "macOS"
        if os.environ.get("GITHUB_ACTIONS") != "true" or not (windows or macos):
            raise RuntimeError("--ci 只能用于 GitHub Actions 的 Windows/macOS 发布任务")
        return Path(sys.executable)

    run_in_venv(__file__)
    _check_pack_environment()
    return PACK_PYTHON


def _check_pack_dependencies(
    build_environment: dict[str, str],
    build_python: Path,
) -> None:
    """Import required modules inside the actual packaging environment."""
    modules = (
        "DrissionPage",
        "PIL",
        "PyInstaller",
        "education_certificate",
        "education_tool",
        "education_tool_security",
        "pypdfium2",
        "tkinter",
        *(
            ("keyring", "keyring.backends.macOS")
            if sys.platform == "darwin"
            else ("win32ctypes.pywin32.win32cred",)
        ),
    )
    script = (
        "import importlib; "
        f"[importlib.import_module(name) for name in {modules!r}]; "
        "print('pack environment imports passed')"
    )
    subprocess.run(
        [str(build_python), "-c", script],
        cwd=BASE_DIR,
        env=build_environment,
        check=True,
    )


def _platform_pack_args(debug_console: bool) -> list[str]:
    """Keep the Windows EXE parameters; create a signed-at-build Mac bundle."""
    if sys.platform == "darwin":
        if debug_console:
            raise RuntimeError("macOS 请直接运行 .app 内主程序进行诊断")
        # Convert our existing product icon, not the BOSS icon.
        from PIL import Image
        icon = BASE_DIR / "build" / "education-spec" / "education_tool.icns"
        icon.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(BASE_DIR / "education_tool.ico") as image:
            image.save(icon, format="ICNS")
        return [
            "--onedir", "--windowed", "--target-arch", "arm64",
            "--osx-bundle-identifier", MAC_BUNDLE_ID,
            "--icon", str(icon),
            "--collect-submodules", "keyring.backends.macOS",
            "--hidden-import", "keyring.backends.macOS",
            "--copy-metadata", "keyring",
        ]
    return [
        "--onefile", "--console" if debug_console else "--noconsole",
        "--runtime-tmpdir", r"%LOCALAPPDATA%",
        "--icon", str(BASE_DIR / "education_tool.ico"),
        "--hidden-import", "win32ctypes.pywin32.win32cred",
        "--hidden-import", "win32ctypes.pywin32.pywintypes",
        "--collect-submodules", "win32ctypes.core.ctypes",
        "--exclude-module", "keyring",
    ]


def _verify_mac_bundle(app_dir: Path, version: str) -> None:
    """Ensure Finder identity and executable name match before packaging."""
    expected_version = ".".join((version.split(".") + ["0"] * 3)[:3])
    with (app_dir / "Contents" / "Info.plist").open("rb") as stream:
        info = plistlib.load(stream)
    expected = {
        "CFBundleIdentifier": MAC_BUNDLE_ID,
        "CFBundleExecutable": app_dir.stem,
        "CFBundleShortVersionString": expected_version,
        "CFBundleVersion": expected_version,
    }
    for key, value in expected.items():
        if info.get(key) != value:
            raise RuntimeError(f"macOS 学历工具应用元数据不一致：{key}")
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app_dir)],
                   check=True, timeout=120)


def main() -> None:
    parser = argparse.ArgumentParser(description="构建学历证书核验助手")
    parser.add_argument(
        "--check",
        action="store_true",
        help="只检查独立入口和构建依赖，不生成密钥或 EXE",
    )
    parser.add_argument(
        "--ci",
        action="store_true",
        help="仅供 GitHub Actions 双平台发布任务使用",
    )
    parser.add_argument(
        "--debug-console",
        action="store_true",
        help="生成带控制台的诊断副本，用于捕获打包层启动异常",
    )
    args = parser.parse_args()
    build_python = _resolve_build_python(args.ci)
    _check_tkinter_packaging_support()
    if sys.platform == "darwin":
        from scripts.build_runtime import runtime_record, verify_runtime
        verify_runtime("macos", runtime_record())
    tkinter_args, build_environment = _education_tk_args()
    _check_pack_dependencies(build_environment, build_python)
    if args.check:
        print("学历证书核验助手构建检查通过")
        return

    artifact_name = (
        "EducationCertificateToolDebug"
        if args.debug_console
        else "EducationCertificateTool"
    )
    command = [
        str(build_python),
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        *_platform_pack_args(args.debug_console),
        "--name",
        artifact_name,
        "--additional-hooks-dir",
        str(BASE_DIR / "pyinstaller-hooks"),
        *tkinter_args,
        "--hidden-import",
        "education_certificate",
        "--hidden-import",
        "PIL.ImageTk",
        "--exclude-module",
        "docx",
        "--exclude-module",
        "striprtf",
        "--exclude-module",
        "tkcalendar",
        "--exclude-module",
        "cv2",
        "--exclude-module",
        "pypdf",
        "--exclude-module",
        "pymupdf",
        "--exclude-module",
        "fitz",
        "--exclude-module",
        "rapidocr",
        "--exclude-module",
        "onnxruntime",
        "--exclude-module",
        "numpy",
        "--exclude-module",
        "numpy.libs",
        "--exclude-module",
        "scipy",
        "--exclude-module",
        "matplotlib",
        "--exclude-module",
        "pandas",
        "--exclude-module",
        "pytest",
        "--exclude-module",
        "PIL._avif",
        "--exclude-module",
        "pdfminer",
        "--exclude-module",
        "cryptography",
        "--exclude-module",
        "Crypto",
        "--exclude-module",
        "bossmaster",
        "--exclude-module",
        "openpyxl",
        "--exclude-module",
        "lxml.objectify",
        "--exclude-module",
        "lxml.builder",
        "--exclude-module",
        "lxml.html.diff",
        "--exclude-module",
        "lxml.html._difflib",
        "--exclude-module",
        "lxml.isoschematron",
        "--exclude-module",
        "lxml.sax",
        *(["--exclude-module", "cffi", "--exclude-module", "_cffi_backend",
           "--exclude-module", "pycparser"] if sys.platform != "darwin" else []),
        "--exclude-module",
        "setuptools",
        "--exclude-module",
        "pdb",
        "--exclude-module",
        "pydoc",
        "--exclude-module",
        "pydoc_data",
        "--exclude-module",
        "pyreadline3",
        "--exclude-module",
        "readline",
        "--exclude-module",
        "unittest",
        "--exclude-module",
        "doctest",
        "--exclude-module",
        "lxml.doctestcompare",
        str(BASE_DIR / "education_tool.py"),
    ]
    # Generate from the same reviewed arguments, then filter data after Analysis.
    # Filtering only explicit data arguments misses assets from standard hooks.
    spec_dir = BASE_DIR / "build" / "education-spec"
    spec_dir.mkdir(parents=True, exist_ok=True)
    spec_command = [
        str(build_python), "-m", "PyInstaller.utils.cliutils.makespec",
        "--specpath", str(spec_dir),
        *(argument for argument in command[3:] if argument not in {"--clean", "--noconfirm"}),
    ]
    subprocess.run(spec_command, cwd=BASE_DIR, env=build_environment, check=True)
    spec_path = spec_dir / f"{artifact_name}.spec"
    _prune_demo_data_in_spec(spec_path)
    if sys.platform == "darwin":
        _set_macos_bundle_version(spec_path, _read_version())
    subprocess.run(
        [str(build_python), "-m", "PyInstaller", "--noconfirm", "--clean", str(spec_path)],
        cwd=BASE_DIR,
        env=build_environment,
        check=True,
    )
    artifact_path = BASE_DIR / "dist" / f"{artifact_name}.exe"
    if sys.platform == "darwin":
        artifact_path = BASE_DIR / "dist" / f"{artifact_name}.app" / "Contents" / "MacOS" / artifact_name
    # GUI smoke uses a synthetic home, never a user's saved configuration.
    with tempfile.TemporaryDirectory(prefix="education-package-smoke-") as directory:
        smoke_env = {**build_environment, "HOME": directory, "LOCALAPPDATA": directory,
                     "USERPROFILE": directory}
        subprocess.run(
            [str(artifact_path), "--smoke-test"],
            cwd=BASE_DIR, env=smoke_env, check=True, timeout=120,
        )
    # The existing probe only looks up a deliberately nonexistent service.
    subprocess.run(
        [str(artifact_path), "--credential-smoke-test"],
        cwd=BASE_DIR, env=build_environment, check=True, timeout=120,
    )
    if sys.platform == "darwin":
        _verify_mac_bundle(artifact_path.parents[2], _read_version())
        _create_mac_zip(artifact_name)
        _create_mac_dmg(artifact_name, "学历证书核验助手")
    print(f"学历证书核验助手构建和烟测通过：{artifact_path}")


if __name__ == "__main__":
    main()
