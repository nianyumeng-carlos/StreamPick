import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from stream_pick import app_paths
from stream_pick.config import (
    AppConfig,
    GlobalSettings,
    RoomConfig,
    load_config,
    prepare_config_file,
    resolve_record_root,
    save_config,
)


class PrepareConfigTests(unittest.TestCase):
    def test_creates_new_user_config_with_default_record_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "appdata" / "StreamPick" / "config.json"
            record_root = Path(tmp) / "Videos" / "StreamPick" / "recordings"
            action = prepare_config_file(target, default_record_root=str(record_root))
            self.assertEqual(action, "created")
            loaded = load_config(target)
            self.assertEqual(loaded.rooms, [])
            self.assertEqual(loaded.settings.record_root, str(record_root))

    def test_migrates_legacy_config_and_preserves_relative_record_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            legacy_dir = Path(tmp) / "old-app"
            legacy = legacy_dir / "config.json"
            legacy_dir.mkdir()
            legacy.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "settings": {"record_root": "recordings", "poll_interval": 17},
                        "rooms": [
                            {
                                "room_id": "660000",
                                "platform": "huya",
                                "record_mode": "dance",
                                "auto_record": True,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            target = Path(tmp) / "appdata" / "StreamPick" / "config.json"
            action = prepare_config_file(
                target,
                legacy_path=legacy,
                default_record_root=str(Path(tmp) / "Videos" / "StreamPick" / "recordings"),
            )
            self.assertEqual(action, "migrated")
            loaded = load_config(target)
            self.assertEqual(len(loaded.rooms), 1)
            self.assertEqual(loaded.rooms[0].room_id, "660000")
            self.assertEqual(loaded.rooms[0].record_mode, "dance")
            self.assertEqual(loaded.settings.poll_interval, 17)
            self.assertEqual(
                loaded.settings.record_root,
                str((legacy_dir / "recordings").resolve()),
            )
            # 旧配置保留为回滚备份，不被迁移修改。
            self.assertTrue(legacy.exists())
            self.assertEqual(load_config(legacy).settings.record_root, "recordings")

    def test_does_not_overwrite_existing_target(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            legacy = Path(tmp) / "legacy.json"
            save_config(
                legacy,
                AppConfig(rooms=[RoomConfig(room_id="legacy", platform="huya")]),
            )
            target = Path(tmp) / "config.json"
            save_config(
                target,
                AppConfig(rooms=[RoomConfig(room_id="current", platform="douyu")]),
            )
            action = prepare_config_file(
                target,
                legacy_path=legacy,
                default_record_root=str(Path(tmp) / "recordings"),
            )
            self.assertEqual(action, "existing")
            loaded = load_config(target)
            self.assertEqual([room.room_id for room in loaded.rooms], ["current"])

    def test_invalid_legacy_config_creates_fresh_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            legacy = Path(tmp) / "old" / "config.json"
            legacy.parent.mkdir()
            legacy.write_text("{broken json", encoding="utf-8")
            target = Path(tmp) / "new" / "config.json"
            action = prepare_config_file(
                target,
                legacy_path=legacy,
                default_record_root=str(Path(tmp) / "recordings"),
            )
            self.assertEqual(action, "created")
            self.assertEqual(legacy.read_text(encoding="utf-8"), "{broken json")
            self.assertEqual(load_config(target).rooms, [])


class DefaultPathTests(unittest.TestCase):
    def _clean_env(self, **extra: str):
        env = {
            "STREAM_PICK_CONFIG": "",
            "HUYA_RECORDER_CONFIG": "",
        }
        env.update(extra)
        return mock.patch.dict(os.environ, env)

    def test_frozen_default_config_uses_appdata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.object(app_paths, "is_frozen", return_value=True),
                self._clean_env(APPDATA=tmp),
            ):
                path = app_paths.default_config_path()
            self.assertEqual(path, Path(tmp) / "StreamPick" / "config.json")

    def test_env_override_wins_over_user_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            custom = Path(tmp) / "custom" / "my.json"
            with (
                mock.patch.object(app_paths, "is_frozen", return_value=True),
                self._clean_env(APPDATA=tmp, STREAM_PICK_CONFIG=str(custom)),
            ):
                path, note = app_paths.prepare_default_config()
            self.assertEqual(path, custom.resolve())
            self.assertEqual(note, "")
            self.assertFalse(custom.exists())

    def test_frozen_startup_migrates_legacy_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp) / "app"
            appdata = Path(tmp) / "appdata"
            legacy = app_dir / "config.json"
            legacy.parent.mkdir()
            save_config(
                legacy,
                AppConfig(
                    settings=GlobalSettings(record_root="recordings", poll_interval=17),
                    rooms=[RoomConfig(room_id="660000", platform="huya")],
                ),
            )
            user_config_dir = appdata / "StreamPick"
            user_record_root = Path(tmp) / "Videos" / "StreamPick" / "recordings"
            with (
                mock.patch.object(app_paths, "is_frozen", return_value=True),
                mock.patch.object(app_paths, "get_app_dir", return_value=app_dir),
                mock.patch.object(
                    app_paths, "default_user_config_dir", return_value=user_config_dir
                ),
                mock.patch.object(
                    app_paths, "default_record_root", return_value=user_record_root
                ),
                self._clean_env(APPDATA=str(appdata)),
            ):
                config_path, note = app_paths.prepare_default_config()
            self.assertEqual(config_path, (user_config_dir / "config.json").resolve())
            self.assertIn("迁移", note)
            loaded = load_config(config_path)
            self.assertEqual([room.room_id for room in loaded.rooms], ["660000"])
            self.assertEqual(loaded.settings.poll_interval, 17)
            self.assertEqual(
                loaded.settings.record_root,
                str((app_dir / "recordings").resolve()),
            )

    def test_frozen_startup_creates_fresh_user_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp) / "app"
            app_dir.mkdir()
            user_config_dir = Path(tmp) / "appdata" / "StreamPick"
            user_record_root = Path(tmp) / "Videos" / "StreamPick" / "recordings"
            with (
                mock.patch.object(app_paths, "is_frozen", return_value=True),
                mock.patch.object(app_paths, "get_app_dir", return_value=app_dir),
                mock.patch.object(
                    app_paths, "default_user_config_dir", return_value=user_config_dir
                ),
                mock.patch.object(
                    app_paths, "default_record_root", return_value=user_record_root
                ),
                self._clean_env(APPDATA=str(Path(tmp) / "appdata")),
            ):
                config_path, note = app_paths.prepare_default_config()
            self.assertEqual(config_path, (user_config_dir / "config.json").resolve())
            self.assertIn("创建", note)
            loaded = load_config(config_path)
            self.assertEqual(loaded.settings.record_root, str(user_record_root))

    def test_resolve_reset_default_for_frozen_user_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            user_config_dir = Path(tmp) / "appdata" / "StreamPick"
            expected = Path(tmp) / "Videos" / "StreamPick" / "recordings"
            with (
                mock.patch.object(app_paths, "is_frozen", return_value=True),
                mock.patch.object(
                    app_paths, "default_user_config_dir", return_value=user_config_dir
                ),
                mock.patch.object(app_paths, "default_record_root", return_value=expected),
            ):
                result = resolve_record_root(
                    user_config_dir / "config.json",
                    GlobalSettings(record_root="recordings"),
                )
            self.assertEqual(result, expected)


if __name__ == "__main__":
    unittest.main()
