"""应用路径（兼容源码运行与 PyInstaller 打包）。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "StreamPick"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def get_app_dir() -> Path:
    """程序所在目录（打包后为 exe 目录，源码运行为项目根目录）。"""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def resource_path(relative: str) -> Path:
    """读取随程序打包的资源文件。"""
    rel = Path(relative)
    if is_frozen():
        base = Path(getattr(sys, "_MEIPASS", get_app_dir()))
        candidate = base / rel
        if candidate.exists():
            return candidate
    return get_app_dir() / rel


def _config_override() -> Path | None:
    for name in ("STREAM_PICK_CONFIG", "HUYA_RECORDER_CONFIG"):
        value = os.environ.get(name, "").strip()
        if value:
            return Path(value).expanduser().resolve()
    return None


def default_user_config_dir() -> Path:
    """当前用户的持久化配置目录（不随程序更新/移动而改变）。"""
    appdata = os.environ.get("APPDATA", "").strip()
    if appdata:
        return Path(appdata) / APP_NAME
    return Path.home() / "AppData" / "Roaming" / APP_NAME


def default_record_root() -> Path:
    """新用户的默认录制根目录；升级时已有相对路径由迁移逻辑固定到旧目录。"""
    if is_frozen():
        videos = Path.home() / "Videos"
        base = videos if videos.is_dir() else Path.home()
        return (base / APP_NAME / "recordings").resolve(strict=False)
    return (get_app_dir() / "recordings").resolve(strict=False)


def default_config_path() -> Path:
    override = _config_override()
    if override is not None:
        return override
    if is_frozen():
        return default_user_config_dir() / "config.json"
    return get_app_dir() / "config.json"


def prepare_default_config(cli_override: str | Path | None = None) -> tuple[Path, str]:
    """解析配置路径；冻结版本首次启动时创建用户配置或迁移程序目录旧配置。

    返回 ``(配置路径, 供日志显示的提示)``。显式指定的 ``--config`` 或
    ``STREAM_PICK_CONFIG`` 不做自动迁移，避免覆盖用户明确指定的文件。
    """

    if cli_override:
        return Path(cli_override).expanduser().resolve(), ""
    override = _config_override()
    if override is not None:
        return override, ""
    config_path = default_config_path().resolve()
    if not is_frozen():
        return config_path, ""

    legacy_path = get_app_dir() / "config.json"
    from .config import prepare_config_file

    action = prepare_config_file(
        config_path,
        legacy_path=legacy_path,
        default_record_root=str(default_record_root()),
    )
    if action == "migrated":
        return config_path, f"已自动迁移旧配置到 {config_path}；录制目录保持原位置"
    if action == "created":
        return config_path, f"已创建用户配置 {config_path}"
    return config_path, ""


def default_log_dir(config_path: Path) -> Path:
    return Path(config_path).resolve().parent / "logs"
