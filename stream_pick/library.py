"""Local index. Each operation owns a short-lived SQLite connection."""
from __future__ import annotations

import json
import os
import sqlite3
import stat as file_stat
import threading
from contextlib import closing, contextmanager
from pathlib import Path

VIDEO_TYPES = {".flv", ".ts", ".mkv", ".mp4", ".mov", ".webm", ".m4v"}
EXPORT_FOLDER = "拾流切片"


class Library:
    def __init__(self, config_path: Path):
        self._ready = False
        self._schema_lock = threading.Lock()
        self.db = config_path.with_suffix(".history.sqlite3")

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.db, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            if not self._ready:
                with self._schema_lock:
                    if not self._ready:
                        self._initialize(db)
                        db.commit()
                        self._ready = True
            yield db

    @staticmethod
    def _initialize(db):
        # Serialize additive migrations across GUI and CLI processes.
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS recordings (
                path TEXT PRIMARY KEY, stamp INTEGER, size INTEGER, room TEXT,
                name TEXT, duration REAL, samples TEXT, edits TEXT, favorite INTEGER DEFAULT 0,
                feedback TEXT DEFAULT '', sensitivity TEXT DEFAULT 'normal')""")
        columns = {r[1] for r in db.execute("PRAGMA table_info(recordings)")}
        if "pins" not in columns:
            db.execute("ALTER TABLE recordings ADD COLUMN pins TEXT")
        if "started" not in columns:
            db.execute("ALTER TABLE recordings ADD COLUMN started REAL")
        db.execute("CREATE INDEX IF NOT EXISTS by_room ON recordings(room,stamp DESC)")
        db.execute("CREATE INDEX IF NOT EXISTS by_time ON recordings(stamp DESC)")

    @staticmethod
    def _insert(db, path, room="", name="", duration=0, samples=None, sensitivity="normal",
                pins=None, started=None, stat=None):
        stat = stat or path.stat()
        db.execute("""INSERT INTO recordings (path,stamp,size,room,name,duration,samples,sensitivity,pins,started)
            VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(path) DO UPDATE SET
            stamp=excluded.stamp,size=excluded.size,room=excluded.room,name=excluded.name,
            duration=excluded.duration,samples=excluded.samples,edits=NULL,sensitivity=excluded.sensitivity,
            pins=excluded.pins,started=excluded.started,feedback='',favorite=0
            WHERE excluded.stamp<>stamp OR excluded.size<>size OR excluded.duration>0""",
            (str(path.resolve()), stat.st_mtime_ns, stat.st_size, room, name, duration,
             json.dumps(samples, separators=(",", ":")) if samples else None, sensitivity,
             json.dumps(pins) if pins else None, started))

    def record(self, path: Path, room: str, name: str, duration: float, samples: list,
               sensitivity: str, removed=(), *, pins=None, started=None):
        with self.connect() as db:
            self._insert(db, path, room, name, duration, samples, sensitivity, pins, started)
            db.executemany("DELETE FROM recordings WHERE path=?", [(str(p.resolve()),) for p in removed])

    def scan(self, root: Path, active=(), cancel=None):
        skip = {Path(p).resolve() for p in active if p}
        files = []
        def descend(directory):
            if directory.name.casefold() == EXPORT_FOLDER.casefold() or directory.name.startswith(".streampick-"):
                return False
            try:
                if os.name == "nt":
                    return not directory.lstat().st_file_attributes & file_stat.FILE_ATTRIBUTE_REPARSE_POINT
                return not directory.is_symlink()
            except OSError:
                return False

        if not descend(root):
            return
        for parent, dirs, names in os.walk(root):
            base = Path(parent)
            dirs[:] = [d for d in dirs if descend(base / d)]
            for name in names:
                if cancel and cancel.is_set():
                    raise InterruptedError("已取消扫描")
                path = base / name
                if (path.suffix.lower() in VIDEO_TYPES and not name.startswith(".")
                        and not path.is_symlink() and path.resolve() not in skip):
                    files.append(path)
        with self.connect() as db:
            for path in files:
                if cancel and cancel.is_set():
                    raise InterruptedError("已取消扫描")
                try:
                    stat = path.stat()
                    if stat.st_size:
                        self._insert(db, path, stat=stat)
                except OSError:
                    continue

    def latest(self, room: str, active=()):
        """Most recent usable source in this room, without loading analysis data."""
        with self.connect() as db:
            rows = db.execute("""SELECT path, stamp, duration, size, edits IS NOT NULL AS edited
                FROM recordings WHERE room=? ORDER BY stamp DESC""", (room,))
            for row in rows:
                path = Path(row["path"])
                if path not in active and path.is_file():
                    return dict(row)
        return None

    def rows(self):
        with self.connect() as db:
            return [dict(r) for r in db.execute("""SELECT path,stamp,size,room,name,duration,
                favorite,feedback,started,pins IS NOT NULL AS pinned,(samples IS NOT NULL OR edits IS NOT NULL) AS marked
                FROM recordings ORDER BY stamp DESC""")]

    def timeline(self, path: Path, stamp: int, size: int):
        """Read existing edits without indexing an import or changing stale entries."""
        with self.connect() as db:
            row = db.execute("""SELECT edits,samples,sensitivity FROM recordings
                WHERE path=? AND stamp=? AND size=?""", (str(path.resolve()), stamp, size)).fetchone()
        if not row:
            return None, None, "normal"
        return (json.loads(row["edits"]) if row["edits"] else None,
                json.loads(row["samples"]) if row["samples"] else None, row["sensitivity"])

    def item(self, path: Path):
        with self.connect() as db:
            self._insert(db, path)
            row = dict(db.execute("SELECT * FROM recordings WHERE path=?", (str(path.resolve()),)).fetchone())
        for key in ("samples", "edits"):
            row[key] = json.loads(row[key]) if row[key] else None
        row["pins"] = json.loads(row["pins"] or "[]")
        return row

    def change(self, item, **changes):
        valid = {"duration", "pins", "samples", "edits", "favorite", "feedback", "sensitivity"}
        if not changes or not changes.keys() <= valid:
            raise ValueError("未知历史记录字段")
        stat = Path(item["path"]).stat()
        if (stat.st_mtime_ns, stat.st_size) != (item["stamp"], item["size"]):
            raise ValueError("视频发生变化，请刷新后重试")
        values = [None if k == "pins" and not v else
                  json.dumps(v, separators=(",", ":")) if k in ("samples", "edits", "pins")
                  and v is not None else v for k, v in changes.items()]
        with self.connect() as db:
            setters = ",".join(f"{key}=?" for key in changes)
            updated = db.execute(f"UPDATE recordings SET {setters} WHERE path=? AND stamp=? AND size=?",
                                 (*values, item["path"], item["stamp"], item["size"]))
            if not updated.rowcount:
                raise ValueError("记录已更新，请刷新后重试")
        item.update(changes)
