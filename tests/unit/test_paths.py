# -*- coding: utf-8 -*-
"""Unit tests for paths.py — 路径工具模块"""
import sys
import os
import json
import tempfile
from pathlib import Path
from unittest.mock import patch
import paths


def test_get_base_dir_returns_path():
    """get_base_dir 返回 Path 对象"""
    result = paths.get_base_dir()
    assert isinstance(result, Path)


def test_get_base_dir_exists():
    """get_base_dir 返回的目录存在"""
    result = paths.get_base_dir()
    assert result.exists()


def test_get_base_dir_source_mode():
    """源码模式下返回脚本所在目录"""
    with patch.object(sys, 'frozen', False, create=True):
        result = paths.get_base_dir()
        assert isinstance(result, Path)
        assert result.exists()


def test_get_base_dir_macos_app_path_uses_application_support():
    """macOS app program and data must not share Applications."""
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir).resolve()
        app_dir = root / "BOSS_ResumeFilter.app"
        macos_dir = app_dir / "Contents" / "MacOS"
        macos_dir.mkdir(parents=True)
        exe_path = macos_dir / "BOSS_ResumeFilter"
        exe_path.write_text("", encoding="utf-8")

        with patch.object(sys, 'frozen', True, create=True), \
                patch.object(sys, 'platform', 'darwin'), \
                patch.object(sys, 'executable', str(exe_path)), \
                patch.object(Path, 'home', return_value=root / 'home'):
            result = paths.get_base_dir()

        assert result == root / 'home' / 'Library' / 'Application Support' / 'BOSS_ResumeFilter'


def test_ensure_config_files_noop_in_source():
    """源码模式下 ensure_config_files 不做任何操作（无 _MEIPASS）"""
    with patch.object(sys, 'frozen', False, create=True):
        # 不应该抛异常
        paths.ensure_config_files(Path("/tmp/test"))


def test_ensure_config_files_noop_without_meipass():
    """frozen 模式但无 _MEIPASS 时不做任何操作"""
    with patch.object(sys, 'frozen', True, create=True):
        if hasattr(sys, '_MEIPASS'):
            delattr(sys, '_MEIPASS')
        paths.ensure_config_files(Path("/tmp/test"))


def test_base_dir_constant():
    """BASE_DIR 常量是有效路径"""
    assert isinstance(paths.BASE_DIR, Path)
    assert paths.BASE_DIR.exists()


def test_selectors_path_constant():
    """SELECTORS_PATH 指向 selectors.json"""
    assert isinstance(paths.SELECTORS_PATH, Path)
    assert paths.SELECTORS_PATH.name == "selectors.json"


def test_config_path_constant():
    """CONFIG_PATH 指向 job_config.json"""
    assert isinstance(paths.CONFIG_PATH, Path)
    assert paths.CONFIG_PATH.name == "job_config.json"


def test_api_config_path_reads_default_before_local_exists():
    """源码模式下无本机配置时读取发布默认模板。"""
    with tempfile.TemporaryDirectory() as tmpdir, \
            patch.object(sys, 'frozen', False, create=True):
        result = paths.get_api_config_path(Path(tmpdir))
        assert result.name == "api_config.json"


def test_api_config_path_writes_local_in_source_mode():
    """源码模式下用户配置写入 ignored 本机文件，避免污染发布模板。"""
    with tempfile.TemporaryDirectory() as tmpdir, \
            patch.object(sys, 'frozen', False, create=True):
        result = paths.get_api_config_path(Path(tmpdir), for_write=True)
        assert result.name == "api_config.local.json"


def test_api_config_path_uses_local_when_present():
    """源码模式下本机配置存在后，后续读取优先使用它。"""
    with tempfile.TemporaryDirectory() as tmpdir, \
            patch.object(sys, 'frozen', False, create=True):
        local_path = Path(tmpdir) / "api_config.local.json"
        local_path.write_text("{}", encoding="utf-8")
        result = paths.get_api_config_path(Path(tmpdir))
        assert result == local_path


def test_api_config_path_uses_default_in_frozen_mode():
    """打包后仍使用可写目录旁的 api_config.json。"""
    with tempfile.TemporaryDirectory() as tmpdir, \
            patch.object(sys, 'frozen', True, create=True):
        result = paths.get_api_config_path(Path(tmpdir), for_write=True)
        assert result.name == "api_config.json"


def test_candidates_path_constant():
    """CANDIDATES_PATH 指向 candidates_all.json"""
    assert isinstance(paths.CANDIDATES_PATH, Path)
    assert paths.CANDIDATES_PATH.name == "candidates_all.json"


def test_contact_queue_path_constant():
    """CONTACT_QUEUE_PATH points to the local queue intent file."""
    assert isinstance(paths.CONTACT_QUEUE_PATH, Path)
    assert paths.CONTACT_QUEUE_PATH.name == "contact_queue.json"


def test_contact_queue_runtime_files_are_gitignored():
    gitignore = Path(".gitignore").read_text(encoding="utf-8")
    assert "contact_queue.json*" in gitignore.splitlines()


def test_candidates_xlsx_path_constant():
    """CANDIDATES_XLSX_PATH 指向 candidates_all.xlsx"""
    assert isinstance(paths.CANDIDATES_XLSX_PATH, Path)
    assert paths.CANDIDATES_XLSX_PATH.name == "candidates_all.xlsx"


def test_windows_frozen_data_path_is_independent_of_exe():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        with patch.object(sys, "frozen", True, create=True), \
                patch.object(sys, "platform", "win32"), \
                patch.object(sys, "executable", str(root / "Downloads" / "BOSS_ResumeFilter.exe")), \
                patch.dict(os.environ, {"LOCALAPPDATA": str(root / "Local")}):
            assert paths.get_base_dir() == root / "Local" / "BOSS_ResumeFilter"


def test_frozen_mac_migration_copies_app_data_before_defaults():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        applications = root / "Applications"
        exe = applications / "BOSS_ResumeFilter.app" / "Contents" / "MacOS" / "BOSS_ResumeFilter"
        exe.parent.mkdir(parents=True)
        (applications / "job_config.json").write_text('{"old": true}')
        (applications / "candidates_all.json").write_text('[{"resume_file": "resumes/x.txt"}]')
        (applications / "resumes").mkdir()
        (applications / "resumes" / "x.txt").write_text("synthetic")
        (applications / "Other.app").mkdir()
        (applications / "unrelated.txt").write_text("do not copy")
        bundle = root / "bundle"
        bundle.mkdir()
        (bundle / "job_config.json").write_text('{"default": true}')
        (bundle / "ui_config.json").write_text('{}')
        with patch.object(sys, "frozen", True, create=True), \
                patch.object(sys, "platform", "darwin"), \
                patch.object(sys, "executable", str(exe)), \
                patch.object(sys, "_MEIPASS", str(bundle), create=True), \
                patch.object(Path, "home", return_value=root / "home"):
            target = paths.initialize_runtime_data()
            paths.ensure_config_files(target)
            assert target == root / "home" / "Library" / "Application Support" / "BOSS_ResumeFilter"
            assert json.loads((target / "job_config.json").read_text()) == {"old": True}
            assert (target / "resumes" / "x.txt").read_text() == "synthetic"
            assert (target / "ui_config.json").is_file()
            assert not (target / "Other.app").exists()
            assert not (target / "unrelated.txt").exists()
            assert (applications / "job_config.json").is_file()
            (target / "job_config.json").write_text('{"changed": true}')
            assert paths.initialize_runtime_data() == target
            assert json.loads((target / "job_config.json").read_text()) == {"changed": True}


def test_windows_migration_and_custom_directory_apply_only_on_restart():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        old = root / "Downloads"
        old.mkdir()
        (old / "job_config.json").write_text("{}")
        (old / "api_config.json").write_text("{}")
        (old / "contact_queue.json").write_text('{"items": []}')
        (old / "backups").mkdir()
        (old / "backups" / "snapshot.zip").write_bytes(b"synthetic")
        custom = root / "other-drive"
        custom.mkdir()
        with patch.object(sys, "frozen", True, create=True), \
                patch.object(sys, "platform", "win32"), \
                patch.object(sys, "executable", str(old / "BOSS_ResumeFilter.exe")), \
                patch.dict(os.environ, {"LOCALAPPDATA": str(root / "Local")}):
            initial = paths.initialize_runtime_data()
            assert initial == root / "Local" / "BOSS_ResumeFilter"
            paths.schedule_data_directory_change(initial, custom)
            assert paths.get_base_dir() == initial
            assert not any(custom.iterdir())
            (initial / "contact_queue.json").write_text('{"items": [1]}')
            assert paths.initialize_runtime_data() == custom
            assert paths.get_base_dir() == custom
            assert (custom / "backups" / "snapshot.zip").read_bytes() == b"synthetic"
            assert json.loads((custom / "contact_queue.json").read_text()) == {"items": [1]}
            assert (initial / "contact_queue.json").is_file()
            assert (old / "job_config.json").is_file()


def test_migration_failure_leaves_original_and_no_partial_target():
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "source"
        source.mkdir()
        (source / "job_config.json").write_text("{}")
        (source / "candidates_all.json").write_text("[]")
        target = Path(tmp) / "data"
        with patch.object(paths, "_copy_verified", side_effect=OSError("disk full")):
            try:
                paths._migrate_directory(source, target)
            except OSError:
                pass
            else:
                raise AssertionError("copy failure must be propagated")
        assert (source / "candidates_all.json").read_text() == "[]"
        assert not target.exists()
        assert not list(Path(tmp).glob(".BOSS_ResumeFilter-migration-*"))


def test_migration_refuses_existing_destination_and_unfinished_transaction():
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "source"
        source.mkdir()
        (source / "job_config.json").write_text("{}")
        target = Path(tmp) / "target"
        target.mkdir()
        (target / "existing.txt").write_text("preserve")
        try:
            paths._migrate_directory(source, target)
        except ValueError:
            pass
        else:
            raise AssertionError("existing data must not be overwritten")
        assert (target / "existing.txt").read_text() == "preserve"
        (source / ".data_transaction.json").write_text("{}")
        try:
            paths._migrate_directory(source, Path(tmp) / "empty")
        except RuntimeError:
            pass
        else:
            raise AssertionError("pending transaction must block migration")
        assert not (Path(tmp) / "empty").exists()


def test_update_helper_does_not_create_or_migrate_runtime_data():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        with patch.object(sys, "frozen", True, create=True), \
                patch.object(sys, "platform", "win32"), \
                patch.object(sys, "argv", ["helper.exe", "--apply-windows-update", "payload.json"]), \
                patch.dict(os.environ, {"LOCALAPPDATA": str(root / "Local")}):
            target = paths.initialize_runtime_data()
            assert not target.exists()


def test_pending_migration_failure_keeps_active_data_and_cancels_request():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        old = root / "old"
        old.mkdir()
        (old / "job_config.json").write_text("{}")
        target = root / "target"
        target.mkdir()
        with patch.object(sys, "frozen", True, create=True), \
                patch.object(sys, "platform", "win32"), \
                patch.dict(os.environ, {"LOCALAPPDATA": str(root / "Local")}):
            paths._write_json(paths._location_file(), {"active": str(old)})
            paths.schedule_data_directory_change(old, target)
            (target / "other.txt").write_text("do not overwrite")
            assert paths.initialize_runtime_data() == old
            assert paths.get_base_dir() == old
            assert "仍使用原目录" in paths.DATA_DIRECTORY_WARNING
            assert (target / "other.txt").read_text() == "do not overwrite"
            assert "pending" not in paths._location_state()
            assert paths.initialize_runtime_data() == old
            assert not paths.DATA_DIRECTORY_WARNING


def test_missing_custom_data_directory_is_not_recreated():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        missing = root / "missing"
        with patch.object(sys, "frozen", True, create=True), \
                patch.object(sys, "platform", "win32"), \
                patch.dict(os.environ, {"LOCALAPPDATA": str(root / "Local")}):
            paths._write_json(paths._location_file(), {"active": str(missing)})
            try:
                paths.initialize_runtime_data()
            except FileNotFoundError:
                pass
            else:
                raise AssertionError("missing drive must not initialize new data")
            assert not missing.exists()


def test_macos_fallback_legacy_data_is_migrated():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        home = root / "home"
        fallback = home / ".boss-resume-filter"
        fallback.mkdir(parents=True)
        (fallback / "job_config.json").write_text('{"saved": true}')
        with patch.object(sys, "frozen", True, create=True), \
                patch.object(sys, "platform", "darwin"), \
                patch.object(sys, "executable", str(root / "app" / "BOSS_ResumeFilter")), \
                patch.object(Path, "home", return_value=home):
            target = paths.initialize_runtime_data()
            assert json.loads((target / "job_config.json").read_text()) == {"saved": True}
            assert (fallback / "job_config.json").exists()


def test_fresh_mac_install_only_writes_user_data_directory():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        applications = root / "Applications"
        exe = applications / "BOSS_ResumeFilter.app" / "Contents" / "MacOS" / "BOSS_ResumeFilter"
        exe.parent.mkdir(parents=True)
        bundle = root / "bundled-templates"
        bundle.mkdir()
        for name in paths._CONFIG_FILES:
            (bundle / name).write_text("{}")
        with patch.object(sys, "frozen", True, create=True), \
                patch.object(sys, "platform", "darwin"), \
                patch.object(sys, "executable", str(exe)), \
                patch.object(sys, "_MEIPASS", str(bundle), create=True), \
                patch.object(Path, "home", return_value=root / "home"):
            data = paths.initialize_runtime_data()
            paths.ensure_config_files(data)
            assert set(p.name for p in applications.iterdir()) == {"BOSS_ResumeFilter.app"}
            assert set(p.name for p in data.iterdir()) == set(paths._CONFIG_FILES)
            assert paths._location_state() == {"active": str(data)}
            assert paths.initialize_runtime_data() == data


def test_migration_preserves_complete_business_snapshot_and_excludes_runtime_cache():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        source, target = root / "old", root / "new"
        source.mkdir()
        payloads = {
            "job_config.json": b'{"synthetic":true}',
            "api_config.json": b'{"model":"synthetic"}',
            "candidates_all.json": b'[{"resume_file":"resumes/sample.txt"}]',
            "candidates_all.xlsx": b"synthetic workbook fixture",
            "contact_queue.json": b'{"items":[]}',
            "resumes/sample.txt": b"synthetic resume",
            "backups/example.zip": b"synthetic backup",
            ".run_preferences.json": b'{"sort":"name"}',
        }
        for name, content in payloads.items():
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        for name in ("updates/2.35/cache.zip", ".chrome_profile/synthetic", "unrelated.txt"):
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"excluded fixture")
        before = paths._snapshot(list(source.iterdir()), source)
        paths._migrate_directory(source, target)
        assert paths._snapshot(list(source.iterdir()), source) == before
        for name, content in payloads.items():
            assert (target / name).read_bytes() == content
        assert not (target / "updates").exists()
        assert not (target / ".chrome_profile").exists()
        assert not (target / "unrelated.txt").exists()


def test_interrupted_location_commit_requires_verified_copy_before_activation():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        source, target = root / "old", root / "new"
        source.mkdir()
        (source / "job_config.json").write_text('{}')
        paths._migrate_directory(source, target, request_id="synthetic-request")
        # Retry after the copy completed but before the location preference was saved.
        paths._migrate_directory(source, target, request_id="synthetic-request")
        (target / "job_config.json").write_text('{"changed":true}')
        try:
            paths._migrate_directory(source, target, request_id="synthetic-request")
        except RuntimeError:
            pass
        else:
            raise AssertionError("Changed migrated copy must not be activated")
        assert (source / "job_config.json").read_text() == '{}'
        assert (target / "job_config.json").read_text() == '{"changed":true}'


def test_separated_data_directory_update_helper_uses_active_cache_not_exe_folder():
    import updater
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        data = root / "custom data"
        exe = root / "Apps" / "BOSS_ResumeFilter_updater.exe"
        with patch.object(sys, "frozen", True, create=True), \
                patch.object(sys, "platform", "win32"), \
                patch.object(sys, "executable", str(exe)), \
                patch.object(sys, "argv", [str(exe), "--apply-windows-update", "synthetic.json"]), \
                patch.dict(os.environ, {"LOCALAPPDATA": str(root / "Local")}):
            paths._write_json(paths._location_file(), {"active": str(data)})
            assert paths.initialize_runtime_data() == data
            assert not data.exists()  # helper must not migrate or initialize user data
            cache = updater._windows_update_cache_dir("2.35")
            assert cache == data / "updates" / "2.35"
            assert updater._is_managed_windows_update_dir(cache)
            assert not updater._is_managed_windows_update_dir(exe.parent / "updates" / "2.35")


def _write_historical_resume_fixture(root):
    from copy import deepcopy
    root.mkdir()
    (root / "resumes").mkdir()
    original = root / "resumes" / "synthetic_g1_20260701090000.txt"
    original.write_text("synthetic historical resume", encoding="utf-8")
    candidate = {"name": "合成记录", "geek_id": "g1", "job_name": "合成岗位",
                 "match_score": 81, "rule_score": 75, "recommend_level": "强烈推荐",
                 "resume_file": str(original), "resume_imported_at": "2026-07-01 09:00:00",
                 "resume_eval_adjustment": 6, "resume_eval_reason": "既有合成评估",
                 "resume_eval_model": "synthetic", "resume_eval_at": "2026-07-01 09:01:00"}
    records = [candidate, {**deepcopy(candidate), "geek_id": "g2"},
               {**candidate, "geek_id": "g3", "resume_file": f"resumes/{original.name}"},
               {**candidate, "geek_id": "g4", "resume_file": str(root / "resumes/missing.txt")},
               {**candidate, "geek_id": "g5", "resume_file": str(root.parent / "external" / original.name)},
               {**candidate, "geek_id": "g6", "resume_file": str(root / "resumes/../outside.txt")}]
    (root / "job_config.json").write_text(json.dumps({"job_requirements": {"合成岗位": {"min_exp": 3}}}), encoding="utf-8")
    for name in ("candidates_all.json", "candidates_all.json.bak", "candidates_all.backup-legacy.json"):
        (root / name).write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
    return records, original


def test_v220_absolute_managed_paths_rebase_only_verified_copies_and_keep_evaluation():
    from data_recovery import ensure_runtime_data_schema
    from resume_store import resolve_managed_resume, audit_managed_resumes
    from storage import load_candidates_all
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        old, new, custom = root / "old", root / "new", root / "custom"
        records, resume = _write_historical_resume_fixture(old)
        external = root / "external" / resume.name
        external.parent.mkdir()
        external.write_bytes(resume.read_bytes())  # same basename and bytes must not authorize outside file
        (old / "outside.txt").write_text("not managed", encoding="utf-8")
        before = paths._snapshot(list(old.iterdir()), old)
        paths._migrate_directory(old, new, legacy=True)
        for name in ("candidates_all.json", "candidates_all.json.bak", "candidates_all.backup-legacy.json"):
            migrated = json.loads((new / name).read_text(encoding="utf-8"))
            for i, row in enumerate(migrated):
                expected = dict(records[i])
                if i < 2:
                    expected["resume_file"] = f"resumes/{resume.name}"
                assert row == expected
        assert paths._snapshot(list(old.iterdir()), old) == before
        ensure_runtime_data_schema(new)
        loaded = load_candidates_all(new / "candidates_all.json")
        for row in loaded[:3]:
            assert resolve_managed_resume(row["resume_file"], base_dir=new, require_exists=True).read_bytes() == resume.read_bytes()
            assert row["resume_eval_adjustment"] == 6 and row["match_score"] == 81
        audit = audit_managed_resumes(loaded, base_dir=new)
        assert audit.valid_reference_count == 3 and audit.orphan_file_count == 0
        paths._migrate_directory(new, custom, request_id="switch")
        paths._migrate_directory(new, custom, request_id="switch")
        for row in load_candidates_all(custom / "candidates_all.json")[:3]:
            assert resolve_managed_resume(row["resume_file"], base_dir=custom, require_exists=True).read_bytes() == resume.read_bytes()
            assert row["resume_eval_adjustment"] == 6 and row["match_score"] == 81
        assert paths._snapshot(list(old.iterdir()), old) == before


def test_historical_rebase_retry_validates_transformed_snapshot_and_rejects_tampering():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        old, target = root / "old", root / "target"
        records, resume = _write_historical_resume_fixture(old)
        before = paths._snapshot(list(old.iterdir()), old)
        paths._migrate_directory(old, target, request_id="retry")
        paths._migrate_directory(old, target, request_id="retry")
        (target / "resumes" / resume.name).write_bytes(b"changed copy")
        try:
            paths._migrate_directory(old, target, request_id="retry")
        except RuntimeError:
            pass
        else:
            raise AssertionError("Tampered copy must not activate")
        assert paths._snapshot(list(old.iterdir()), old) == before
        assert (target / "resumes" / resume.name).read_bytes() == b"changed copy"


def test_historical_rebase_failure_never_publishes_partial_target():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        old, target = root / "old", root / "target"
        _write_historical_resume_fixture(old)
        before = paths._snapshot(list(old.iterdir()), old)
        with patch.object(paths, "_write_json", side_effect=OSError("synthetic stage publication failure")):
            try:
                paths._migrate_directory(old, target)
            except OSError:
                pass
            else:
                raise AssertionError("Migration failure must stop publication")
        assert not target.exists()
        assert not list(root.glob(".BOSS_ResumeFilter-migration-*"))
        assert paths._snapshot(list(old.iterdir()), old) == before


def test_historical_startup_migration_and_conflict_fallback_preserve_evaluation():
    from storage import load_candidates_all
    from resume_store import resolve_managed_resume
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        old = root / "old"
        _, resume = _write_historical_resume_fixture(old)
        before = paths._snapshot(list(old.iterdir()), old)
        initial, target = root / "default", root / "new"
        target.mkdir()
        with patch.object(paths, "_frozen_desktop", return_value=True), \
                patch.object(paths, "get_default_data_dir", return_value=initial), \
                patch.object(paths, "_legacy_roots", return_value=[old]):
            assert paths.initialize_runtime_data() == initial
            paths._write_json(paths._location_file(), {"active": str(initial)})
            paths.schedule_data_directory_change(initial, target)
            (target / "other.txt").write_text("preserve", encoding="utf-8")
            assert paths.initialize_runtime_data() == initial
            assert "仍使用原目录" in paths.DATA_DIRECTORY_WARNING
            assert (target / "other.txt").read_text(encoding="utf-8") == "preserve"
            assert "pending" not in paths._location_state()
            row = load_candidates_all(initial / "candidates_all.json")[0]
            assert row["match_score"] == 81 and row["resume_eval_adjustment"] == 6
            assert resolve_managed_resume(row["resume_file"], base_dir=initial, require_exists=True).read_bytes() == resume.read_bytes()
        assert paths._snapshot(list(old.iterdir()), old) == before
