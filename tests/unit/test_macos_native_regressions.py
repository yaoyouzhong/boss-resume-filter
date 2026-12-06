"""Platform regressions using synthetic bundles and manifests; no live accounts."""

import ast
import hashlib
import os
import zipfile
import runpy
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import build
import codex_adapter as codex
import updater


def test_finder_launch_discovers_chatgpt_cli_without_shell_path():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        command = root / "user/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"
        command.parent.mkdir(parents=True)
        command.write_text("synthetic CLI", encoding="utf-8")
        command.chmod(0o755)
        with (
            patch.object(codex, "os", SimpleNamespace(name="posix", access=os.access, X_OK=os.X_OK)),
            patch.object(codex.sys, "platform", "darwin"),
            patch.object(codex, "Path", side_effect=lambda p: root / "system"),
            patch.object(codex.shutil, "which", return_value=None) as lookup,
        ):
            codex.Path.home.return_value = root / "user"
            assert codex.CodexAdapter.executable() == str(command)
            lookup.assert_called_once_with("codex")
            # Discovery must not retain an obsolete app path after removal.
            command.unlink()
            try:
                codex.CodexAdapter.executable()
            except codex.CodexError as exc:
                assert exc.code == "CODEX_NOT_INSTALLED"
            else:
                raise AssertionError("Removed CLI must not remain cached")


def test_macos_nonexecutable_bundle_falls_back_to_path():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        command = root / "Codex.app/Contents/Resources/codex"
        command.parent.mkdir(parents=True)
        command.write_text("not executable", encoding="utf-8")
        with (
            patch.object(codex, "os", SimpleNamespace(name="posix", access=Mock(return_value=False), X_OK=os.X_OK)),
            patch.object(codex.sys, "platform", "darwin"),
            patch.object(codex, "Path", side_effect=lambda p: root),
            patch.object(codex.shutil, "which", return_value=None) as lookup,
        ):
            codex.Path.home.return_value = root / "user"
            try:
                codex.CodexAdapter.executable()
            except codex.CodexError as exc:
                assert exc.code == "CODEX_NOT_INSTALLED"
            else:
                raise AssertionError("Nonexecutable bundled CLI must be rejected")
            assert codex.os.access.called
            lookup.return_value = "/synthetic/bin/codex"
            assert codex.CodexAdapter.executable() == "/synthetic/bin/codex"


def test_macos_nested_cli_bundle_and_shell_path_priority():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        command = root / "ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"
        command.parent.mkdir(parents=True)
        command.write_text("synthetic CLI", encoding="utf-8")
        command.chmod(0o755)
        with (
            patch.object(codex, "os", SimpleNamespace(name="posix", access=os.access, X_OK=os.X_OK)),
            patch.object(codex.sys, "platform", "darwin"),
            patch.object(codex, "Path", side_effect=lambda p: root),
            patch.object(codex.shutil, "which", return_value=None) as lookup,
        ):
            codex.Path.home.return_value = root / "user"
            assert codex.CodexAdapter.executable() == str(command)
            lookup.return_value = "/synthetic/preferred/codex"
            assert codex.CodexAdapter.executable() == "/synthetic/preferred/codex"


def test_macos_generated_spec_sets_version_before_signing_and_preserves_options():
    with TemporaryDirectory() as directory:
        path = Path(directory) / "app.spec"
        path.write_text(
            "coll = object()\napp = BUNDLE(coll, name='BOSS_ResumeFilter.app', "
            "bundle_identifier='com.boss.resume-filter', icon='app.icns')\n",
            encoding="utf-8",
        )
        build._set_macos_bundle_version(path, "2.35")
        bundle = Mock()
        exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), {"BUNDLE": bundle})
        kwargs = bundle.call_args.kwargs
        assert kwargs["version"] == "2.35.0"
        assert kwargs["info_plist"] == {"CFBundleVersion": "2.35.0"}
        assert kwargs["bundle_identifier"] == "com.boss.resume-filter"
        assert kwargs["icon"] == "app.icns"


def test_macos_spec_generation_preserves_all_packaging_arguments():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        spec = root / "BOSS_ResumeFilter.spec"
        command = ["python", "-m", "PyInstaller", "--onedir", "--windowed",
                   "--exclude-module=numpy", "--hidden-import=PIL._webp", "gui_main.py"]

        def generate(*args, **kwargs):
            assert args[0] == ["python", "-m", "PyInstaller.utils.cliutils.makespec", *command[3:]]
            assert kwargs["check"] is True
            spec.write_text("app = BUNDLE(coll, name='BOSS_ResumeFilter.app')\n", encoding="utf-8")

        with (
            patch.object(build, "BASE_DIR", root),
            patch.object(build.subprocess, "run", side_effect=generate),
            patch.object(build, "_read_version", return_value="2.35"),
        ):
            assert build._macos_build_command(command, None) == [*command[:3], str(spec)]
        assert "version='2.35.0'" in ast.unparse(ast.parse(spec.read_text(encoding="utf-8")))


def test_unknown_macos_spec_structure_stops_without_writing():
    for source in ("app = UNKNOWN()", "app = BUNDLE(coll, info_plist={})"):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "app.spec"
            path.write_text(source, encoding="utf-8")
            try:
                build._set_macos_bundle_version(path, "2.35")
            except RuntimeError:
                assert path.read_text(encoding="utf-8") == source
            else:
                raise AssertionError("Unknown spec structure must stop the build")


def _check_manifest(platform, version, local_hash, executable_hash=None):
    response = Mock()
    response.json.return_value = {
        "version": version,
        "assets": {"windows": {"sha256": "a" * 64}, "macos": {"sha256": "b" * 64}},
        "downloads": {"macos": "https://example.invalid/app.zip"},
    }
    if executable_hash is not None:
        response.json.return_value["assets"]["macos"]["executable_sha256"] = executable_hash
    with (
        patch.object(updater.sys, "platform", platform),
        patch.object(updater, "_get_gitee_latest_response", return_value=response),
        patch.object(updater, "_get_current_exe_sha256", return_value=local_hash) as digest,
    ):
        result = updater.check_gitee_latest(current_version="2.35")
    assert result["error"] is None, result
    return result, digest


def test_same_version_macos_zip_is_never_compared_with_executable():
    result, digest = _check_manifest("darwin", "2.35", "c" * 64)
    assert not result["has_update"]
    assert not result["content_changed"]
    digest.assert_not_called()


def test_windows_legitimate_same_version_content_update_is_preserved():
    result, digest = _check_manifest("win32", "2.35", "c" * 64)
    assert result["has_update"] and result["content_changed"]
    assert result["update_type"] == "content"
    digest.assert_called_once()
    result, _ = _check_manifest("win32", "2.35", "a" * 64)
    assert not result["has_update"]


def test_newer_macos_version_still_updates_with_zip_integrity_metadata():
    result, digest = _check_manifest("darwin", "2.35.1", None)
    assert result["has_update"] and result["update_type"] == "version"
    assert result["asset_info"]["sha256"] == "b" * 64
    assert result["download_url"] == "https://example.invalid/app.zip"
    digest.assert_not_called()


def test_macos_same_build_and_repack_compare_only_explicit_executable_identity():
    result, digest = _check_manifest("darwin", "2.35", "c" * 64, "c" * 64)
    assert not result["has_update"]
    digest.assert_called_once()
    result, _ = _check_manifest("darwin", "2.35", "c" * 64, "d" * 64)
    assert result["has_update"] and result["update_type"] == "content"
    assert result["asset_info"]["sha256"] == "b" * 64
    result, digest = _check_manifest("darwin", "2.35", "c" * 64, "invalid")
    assert not result["has_update"]
    digest.assert_not_called()


def test_macos_release_metadata_keeps_download_and_executable_digests_distinct():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        path = root / "BOSS_ResumeFilter_mac.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("BOSS_ResumeFilter.app/Contents/MacOS/BOSS_ResumeFilter", b"synthetic executable")
        with patch.object(build, "IS_WIN", False), patch.object(build, "IS_MAC", True), patch.object(build, "DIST_DIR", root):
            metadata = build._release_asset_metadata(version="2.35")
        assert metadata["macos"]["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
        assert metadata["macos"]["executable_sha256"] == hashlib.sha256(b"synthetic executable").hexdigest()
        assert metadata["macos"]["sha256"] != metadata["macos"]["executable_sha256"]


def test_official_dmg_build_uses_udzo_and_verifies_completed_image():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        (root / "BOSS_ResumeFilter.app").mkdir()
        image = root / "BOSS_ResumeFilter.dmg"
        builder = Mock(side_effect=lambda **_: image.write_bytes(b"synthetic DMG"))
        with (
            patch.object(build, "DIST_DIR", root),
            patch.dict(sys.modules, {"dmgbuild": SimpleNamespace(build_dmg=builder)}),
            patch.object(build.subprocess, "run") as verify,
        ):
            assert build._create_mac_dmg() == image
        assert builder.call_args.kwargs["settings"]["format"] == "UDZO"
        assert builder.call_args.kwargs["settings"]["symlinks"] == {"Applications": "/Applications"}
        verify.assert_called_once_with(["hdiutil", "verify", str(image)], check=True, timeout=120)


def test_official_dmg_build_stops_on_invalid_or_missing_image():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        (root / "BOSS_ResumeFilter.app").mkdir()
        image = root / "BOSS_ResumeFilter.dmg"
        builder = Mock()
        with (
            patch.object(build, "DIST_DIR", root),
            patch.dict(sys.modules, {"dmgbuild": SimpleNamespace(build_dmg=builder)}),
            patch.object(build.subprocess, "run") as verify,
        ):
            try:
                build._create_mac_dmg()
            except RuntimeError:
                verify.assert_not_called()
            else:
                raise AssertionError("Missing DMG must stop the build")
            builder.side_effect = lambda **_: image.write_bytes(b"corrupt synthetic DMG")
            verify.side_effect = subprocess.CalledProcessError(1, ["hdiutil", "verify"])
            try:
                build._create_mac_dmg()
            except subprocess.CalledProcessError:
                pass
            else:
                raise AssertionError("Failed hdiutil verify must stop the build")


def _font_test_module():
    return runpy.run_path(str(Path(__file__).resolve().parents[1] / "manual/verify_codex_subscription.py"))


def test_codex_certificate_font_on_mac_never_requires_windir():
    from PIL import ImageFont
    module = _font_test_module()
    with patch.object(sys, "platform", "darwin"), patch.dict(os.environ, {}, clear=True), patch.object(ImageFont, "truetype") as font:
        assert module["certificate_font"]() is font.return_value
        assert font.call_args.args == (str(Path("/System/Library/Fonts/PingFang.ttc")), 44)


def test_codex_certificate_font_keeps_windows_path_and_reports_missing_cjk_font():
    from PIL import ImageFont
    module = _font_test_module()
    with patch.object(sys, "platform", "win32"), patch.dict(os.environ, {"WINDIR": "C:/Windows"}), patch.object(ImageFont, "truetype") as font:
        assert module["certificate_font"]() is font.return_value
        assert font.call_args.args == (str(Path("C:/Windows") / "Fonts/msyh.ttc"), 44)
    with patch.object(sys, "platform", "darwin"), patch.dict(os.environ, {}, clear=True), patch.object(ImageFont, "truetype", side_effect=OSError):
        try:
            module["certificate_font"]()
        except RuntimeError as exc:
            assert "中文测试字体" in str(exc)
        else:
            raise AssertionError("Unreadable Chinese fonts must not yield a misleading image")
