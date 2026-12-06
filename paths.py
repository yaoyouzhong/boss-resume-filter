"""Application resources and per-user runtime storage."""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import uuid
from pathlib import Path

_CONFIG_FILES = ("job_config.json", "selectors.json", "api_config.json", "ui_config.json")
_APP_NAME = "BOSS_ResumeFilter"
# Never copy the entire executable directory (it may be Applications or Downloads).
_RUNTIME_FILES = {
    *_CONFIG_FILES,
    "job_config.json.bak", "api_config.json.bak", "ui_config.json.bak",
    "candidates_all.json", "candidates_all.json.bak", "candidates_all.xlsx",
    "contact_queue.json", "contact_queue.json.bak",
    "selectors.json.bak",
    ".data_manifest.json", ".run_preferences.json",
    ".boss_access_guard.json", ".boss_access_guard.json.bak",
    ".update_state.json", ".last_update_check", "release_notes_cache.json",
    "parse_debug.log",
}
_RUNTIME_DIRS = {"resumes", "backups", "logs"}
_MARKERS = {"job_config.json", "job_config.json.bak", "candidates_all.json",
            "candidates_all.json.bak", "contact_queue.json", "contact_queue.json.bak",
            "api_config.json", "api_config.json.bak", ".data_manifest.json"}
_MIGRATION_RECORD = ".data-directory-migration.json"
DATA_DIRECTORY_WARNING = ""


def _frozen_desktop() -> bool:
    return bool(getattr(sys, "frozen", False)) and sys.platform in ("win32", "darwin")


def _standalone_education() -> bool:
    return Path(sys.executable).stem.lower().startswith("educationcertificatetool")


def _non_runtime_launch() -> bool:
    return sys.argv[1:2] in (["--apply-windows-update"], ["--certificate-image-smoke-test"])


def get_default_data_dir() -> Path:
    """Default private data directory for packaged applications, never the app folder."""
    if _standalone_education():
        from education_tool_config import get_education_tool_default_data_dir
        return get_education_tool_default_data_dir()
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / _APP_NAME
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        root = Path(local) if local and Path(local).is_absolute() else Path.home() / "AppData" / "Local"
        return root / _APP_NAME
    return Path(__file__).parent.resolve()


def _location_file() -> Path:
    return get_default_data_dir().parent / ".BOSS_ResumeFilter.data-location.json"


def _location_state() -> dict:
    path = _location_file()
    if not path.exists():
        return {}
    state = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(state, dict) or not isinstance(state.get("active"), str):
        raise ValueError("数据目录设置无效")
    for field in ("active", "pending"):
        if field in state and (not isinstance(state[field], str) or not Path(state[field]).is_absolute()):
            raise ValueError("数据目录必须为绝对路径")
    return state


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".data-location-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(payload, file, ensure_ascii=False, indent=2)
            file.flush()
            os.fsync(file.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def get_base_dir() -> Path:
    """Resolve the active data directory; source runs retain their existing layout."""
    if _frozen_desktop():
        default = get_default_data_dir()
        if _standalone_education():
            return default.resolve()
        return Path(_location_state().get("active", default)).resolve()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent.resolve()
    return Path(__file__).parent.resolve()


def _legacy_roots() -> list[Path]:
    exe_dir = Path(sys.executable).parent.resolve()
    if sys.platform == "darwin":
        if exe_dir.name == "MacOS" and exe_dir.parent.parent.suffix == ".app":
            install_dir = exe_dir.parent.parent.parent
            return [install_dir, Path.home() / ".boss-resume-filter"]
        return [Path.home() / ".boss-resume-filter"]
    return [exe_dir]


def _legacy_entries(root: Path) -> list[Path]:
    """List only app-owned data; generic folders count only alongside app data."""
    if not root.is_dir():
        return []
    entries = list(root.iterdir())
    if not any(entry.name in _MARKERS for entry in entries):
        return []
    return sorted(
        entry for entry in entries
        if entry.name in _RUNTIME_FILES or entry.name in _RUNTIME_DIRS
        or (entry.name.startswith("candidates_all.backup") and entry.suffix == ".json")
    )


def _is_link(path: Path) -> bool:
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def _sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _copy_verified(source: Path, target: Path) -> None:
    if _is_link(source):
        raise ValueError(f"数据目录包含链接，无法安全迁移：{source.name}")
    if source.is_dir():
        target.mkdir(mode=0o700)
        for child in source.iterdir():
            _copy_verified(child, target / child.name)
    elif source.is_file():
        before = _sha256(source)
        shutil.copy2(source, target)
        if _sha256(target) != before or _sha256(source) != before:
            raise OSError(f"数据复制校验失败：{source.name}")
    else:
        raise ValueError(f"无法迁移非普通文件：{source.name}")


def _snapshot(entries: list[Path], root: Path) -> dict[str, str]:
    """Compare both content and tree membership; reject links and special files."""
    result = {}
    for entry in entries:
        relative = entry.relative_to(root).as_posix()
        if _is_link(entry):
            raise ValueError(f"数据目录包含链接，无法安全迁移：{entry.name}")
        if entry.is_dir():
            result[relative] = "directory"
            result.update(_snapshot(list(entry.iterdir()), root))
        elif entry.is_file():
            result[relative] = _sha256(entry)
        else:
            raise ValueError(f"无法迁移非普通文件：{entry.name}")
    return result


def _migration_snapshot(source: Path, snapshot: dict[str, str]) -> tuple[dict[str, str], dict[str, bytes]]:
    """Derive verified target bytes for historical managed absolute references.

    Only app-owned candidate JSON is transformed. Each replacement references a
    regular file already proven present in the copied source tree. Never search
    outside that tree or guess a file's identity from its basename.
    """
    expected = dict(snapshot)
    rewrites: dict[str, bytes] = {}
    managed = source / "resumes"
    for name, digest in snapshot.items():
        if "/" in name or digest == "directory" or not (
            name in {"candidates_all.json", "candidates_all.json.bak"}
            or (name.startswith("candidates_all.backup") and name.endswith(".json"))
        ):
            continue
        raw = (source / name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise RuntimeError("迁移期间原候选人数据发生变化")
        try:
            records = json.loads(raw)
        except (ValueError, UnicodeError):
            # Preserve a damaged historical snapshot verbatim for normal recovery.
            continue
        if not isinstance(records, list) or any(not isinstance(row, dict) for row in records):
            continue
        changed = False
        for row in records:
            reference = row.get("resume_file")
            if not isinstance(reference, str) or not reference:
                continue
            path = Path(reference)
            if not path.is_absolute():
                continue
            try:
                local = path.relative_to(managed)
            except ValueError:
                continue
            if not local.parts or ".." in local.parts:
                continue
            # The source snapshot rejects symlinks/junctions and nonregular files.
            # Require the exact relative file in that verified tree.
            relative = (Path("resumes") / local).as_posix()
            if snapshot.get(relative, "directory") == "directory":
                continue
            row["resume_file"] = relative
            changed = True
        if changed:
            content = (json.dumps(records, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            rewrites[name] = content
            expected[name] = hashlib.sha256(content).hexdigest()
    return expected, rewrites


def _check_target(source: Path, target: Path, *, legacy: bool = False) -> None:
    if (source == target or (not legacy and source in target.parents) or target in source.parents
            or any(part.lower().endswith(".app") for part in target.parts)):
        raise ValueError("请选择与当前数据目录互不包含、且不在应用包内的独立目录")
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise ValueError("目标数据目录必须为空；不会覆盖已有文件")


def _migrate_directory(source: Path, target: Path, *, request_id: str = "", legacy: bool = False) -> None:
    """Copy and verify a complete snapshot, publish only once, keep original intact."""
    source, target = source.resolve(), target.resolve()
    if not source.is_dir():
        raise FileNotFoundError("原数据目录不存在，请检查所在磁盘是否已连接")
    if (source / ".data_transaction.json").exists() or (source / ".data_transaction.lock").exists():
        raise RuntimeError("旧数据仍有未完成事务，请先在旧版中完成恢复并退出，再重新启动")
    entries = _legacy_entries(source)
    if not entries:
        raise ValueError("原数据目录没有可识别的应用数据，不进行迁移")
    original = _snapshot(entries, source)
    expected, rewrites = _migration_snapshot(source, original)
    record = target / _MIGRATION_RECORD
    if request_id and record.is_file():
        previous = json.loads(record.read_text(encoding="utf-8"))
        if previous == {"source": str(source), "request_id": request_id}:
            # A previous copy completed but the location preference was not written.
            # Do not activate a stale or edited copy.
            if (original == _snapshot(_legacy_entries(source), source)
                    and expected == _snapshot(_legacy_entries(target), target)):
                return
            raise RuntimeError("此前复制的数据与原目录不一致，不会启用该副本")
    _check_target(source, target, legacy=legacy)
    if any(entry == target or entry in target.parents for entry in entries):
        raise ValueError("目标目录不能位于待迁移的数据文件夹内")
    target.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{_APP_NAME}-migration-", dir=target.parent))
    try:
        for entry in entries:
            _copy_verified(entry, stage / entry.name)
        if (_snapshot(_legacy_entries(source), source) != original
                or _snapshot(_legacy_entries(stage), stage) != original
                or (source / ".data_transaction.json").exists()
                or (source / ".data_transaction.lock").exists()):
            raise RuntimeError("迁移期间原数据发生变化，请退出旧应用后重试")
        for name, content in rewrites.items():
            # Only the unpublished stage is changed, never the source files.
            with (stage / name).open("wb") as file:
                file.write(content)
                file.flush()
                os.fsync(file.fileno())
        if rewrites and (_snapshot(_legacy_entries(stage), stage) != expected
                         or _snapshot(_legacy_entries(source), source) != original
                         or (source / ".data_transaction.json").exists()
                         or (source / ".data_transaction.lock").exists()):
            raise RuntimeError("迁移后的历史简历引用校验失败，原目录保持不变")
        _write_json(stage / _MIGRATION_RECORD, {"source": str(source), "request_id": request_id})
        # Never merge or replace a nonempty destination, even if another process
        # created it during the copy. The source remains a rollback snapshot.
        if target.exists():
            target.rmdir()  # succeeds only if still empty
        stage.rename(target)
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def initialize_runtime_data() -> Path:
    """Run before any module captures BASE_DIR or reads/writes runtime data."""
    global DATA_DIRECTORY_WARNING
    DATA_DIRECTORY_WARNING = ""
    target = get_base_dir()
    if not _frozen_desktop() or _non_runtime_launch():
        return target
    if _standalone_education():
        target.mkdir(parents=True, exist_ok=True)
        return target
    state = _location_state()
    if "pending" in state:
        if not isinstance(state.get("request_id"), str) or not state["request_id"]:
            raise ValueError("数据目录迁移请求无效")
        pending = Path(state["pending"]).resolve()
        try:
            _migrate_directory(target, pending, request_id=state["request_id"])
        except (OSError, ValueError, RuntimeError) as exc:
            if not target.is_dir() or not _legacy_entries(target):
                raise
            # Keep the original location usable and let the user choose again.
            _write_json(_location_file(), {"active": str(target)})
            DATA_DIRECTORY_WARNING = f"更改数据目录失败，仍使用原目录。{exc}"
            return target
        _write_json(_location_file(), {"active": str(pending)})
        return pending
    if state.get("active"):
        if not target.is_dir() or not _legacy_entries(target):
            raise FileNotFoundError("已设置的数据目录不存在或为空，请检查所在磁盘是否已连接；不会初始化空数据")
        return target
    if target.exists() and any(target.iterdir()):
        if not _legacy_entries(target):
            raise ValueError("默认数据目录已有其他文件，不会写入或覆盖")
        return target
    sources = list(dict.fromkeys(
        root.resolve() for root in _legacy_roots()
        if root.resolve() != target and _legacy_entries(root)
    ))
    if len(sources) > 1:
        raise RuntimeError("发现多处旧版数据，请先确认使用哪一份；不会自动合并或覆盖")
    if sources:
        _migrate_directory(sources[0], target, legacy=True)
    else:
        target.mkdir(parents=True, exist_ok=True, mode=0o700)
    return target


def data_directory_can_change() -> bool:
    return _frozen_desktop() and not _standalone_education()


def schedule_data_directory_change(current: Path, destination: Path) -> None:
    """Record intent only. The next launch copies data after this process exits."""
    if not data_directory_can_change():
        raise ValueError("仅安装版支持更改数据目录")
    current, destination = current.resolve(), destination.resolve()
    if current != get_base_dir():
        raise ValueError("当前数据目录已变化，请重启后再设置")
    _check_target(current, destination)
    if destination == _location_file().parent or destination in _location_file().parents:
        raise ValueError("请选择专用的数据文件夹")
    _write_json(_location_file(), {
        "active": str(current), "pending": str(destination), "request_id": uuid.uuid4().hex,
    })


def ensure_config_files(base_dir: Path) -> None:
    """Copy bundled default templates only after successful directory migration."""
    if not getattr(sys, "frozen", False) or not hasattr(sys, "_MEIPASS") or _non_runtime_launch():
        return
    meipass = Path(sys._MEIPASS)
    for fname in _CONFIG_FILES:
        target = base_dir / fname
        if not target.exists():
            src = meipass / fname
            if src.exists():
                base_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, target)
    # Record the initialized default path too. If it later disappears, never
    # silently re-import a stale legacy snapshot and present it as current data.
    if (_frozen_desktop() and not _standalone_education()
            and base_dir.resolve() == get_base_dir()
            and _legacy_entries(base_dir) and not _location_state()):
        _write_json(_location_file(), {"active": str(base_dir.resolve())})


def get_api_config_path(base_dir: Path | None = None, *, for_write: bool = False) -> Path:
    """Source edits use ignored local config; packaged apps use the data directory."""
    root = base_dir or BASE_DIR
    default_path = root / "api_config.json"
    local_path = root / "api_config.local.json"
    if getattr(sys, "frozen", False):
        return default_path
    if for_write or local_path.exists():
        return local_path
    return default_path


BASE_DIR = initialize_runtime_data()
SELECTORS_PATH = BASE_DIR / "selectors.json"
CONFIG_PATH = BASE_DIR / "job_config.json"
CANDIDATES_PATH = BASE_DIR / "candidates_all.json"
CANDIDATES_XLSX_PATH = BASE_DIR / "candidates_all.xlsx"
CONTACT_QUEUE_PATH = BASE_DIR / "contact_queue.json"
