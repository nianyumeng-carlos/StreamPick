"""Persistent, serial compilation queue. Controller methods run on the owner thread."""
from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import asdict, dataclass
from pathlib import Path

from . import compilation
from .clips import normalize_ranges
from .library import EXPORT_FOLDER
from .naming import sanitize_component


@dataclass(frozen=True)
class Plan:
    rows: list[dict]
    folder: str
    name: str
    marked: bool = False
    burn: bool = False

    @classmethod
    def daily(cls, album, entries):
        rows = [{k: e.row.get(k) for k in ("path", "stamp", "size", "room", "name", "started")}
                for e in entries]
        folder = Path(rows[0]["path"]).parent / EXPORT_FOLDER
        return cls(rows, str(folder), sanitize_component(f"{album.title} · {album.day} · 舞蹈合集", max_len=90))

    @classmethod
    def custom(cls, sources, folder, name, marked, burn=False):
        # Freeze manual order, source fingerprints, timestamps and edits at enqueue.
        rows = [dict(path=str(s.path), stamp=s.stamp, size=s.size, started=s.start.timestamp(),
                     chat_stamp=list(s.chat_stamp) if burn and s.chat_stamp else None,
                     room=s.room, name=s.name, marks=list(map(list, s.marks)) if marked else [])
                for s in sources]
        return cls(rows, str(folder), name.strip(), marked, burn)

    def validate(self):
        if len(self.rows) < 2 or len({Path(r["path"]) for r in self.rows}) != len(self.rows):
            raise ValueError("请至少选择两个不同的视频")
        if not (self.name[:-4] if self.name.lower().endswith(".mp4") else self.name).strip():
            raise ValueError("请填写合集名称")
        if self.marked and any(not row.get("marks") for row in self.rows):
            raise ValueError("部分视频没有舞段，请先标记或选择完整录播")

    def execute(self, manager, cancel, report):
        self.validate()
        ffmpeg = manager.ffmpeg_path()
        if not ffmpeg:
            raise ValueError("请先在设置中配置 FFmpeg")
        sources = compilation.prepare(ffmpeg, self.rows, manager.library, manager.active_paths,
                                      cancel, lambda p, msg: report(.08*p, msg), load_edits=False)
        by_path = {s.path: s for s in sources}
        ordered = []
        for row in self.rows:
            source = by_path[Path(row["path"]).resolve()]
            if self.burn and row.get("chat_stamp"):
                source.chat_stamp = tuple(row["chat_stamp"])
            if self.marked:
                source.marks = normalize_ranges(row["marks"], source.media["duration"])
            ordered.append(source)
        return compilation.export(ffmpeg, ordered, Path(self.folder), self.name, cancel,
                                  lambda p, msg: report(.08+.92*p, msg),
                                  active_paths=manager.active_paths, marked=self.marked, burn=self.burn,
                                  reserve=manager.get_settings().min_free_mb)


@dataclass
class Job:
    id: int
    plan: Plan
    state: str
    detail: str = ""


class ExportQueue:
    def __init__(self, manager):
        self.manager = manager
        self.current = self.thread = None
        self.cancel = threading.Event()
        self.progress = (0., "")
        self.jobs = []
        self.error = ""
        self.paused = False
        try:
            with manager.library.connect() as db:
                db.execute("""CREATE TABLE IF NOT EXISTS exports (
                    id INTEGER PRIMARY KEY, plan TEXT NOT NULL, state TEXT NOT NULL, detail TEXT NOT NULL)""")
                db.execute("""UPDATE exports SET state='interrupted',detail='上次导出中断，请检查成片后重试'
                              WHERE state='running'""")
                for row in db.execute("SELECT * FROM exports ORDER BY id"):
                    self.jobs.append(Job(row["id"], Plan(**json.loads(row["plan"])),
                                         row["state"], row["detail"]))
            self.paused = any(j.state == "waiting" for j in self.jobs)
        except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as exc:
            self.error = f"无法读取导出队列，录制仍可使用。{exc}"
            self.paused = True

    @property
    def pending(self):
        return sum(j.state in ("waiting", "running") for j in self.jobs)

    def enqueue(self, plans):
        if self.error:
            raise ValueError(self.error)
        added = []
        with self.manager.library.connect() as db:
            for plan in plans:
                plan.validate()
                if any(j.plan == plan and j.state in ("waiting", "running") for j in self.jobs + added):
                    continue
                saved = db.execute("INSERT INTO exports(plan,state,detail) VALUES(?, 'waiting', '')",
                                   (json.dumps(asdict(plan), ensure_ascii=False),))
                added.append(Job(saved.lastrowid, plan, "waiting"))
        self.jobs.extend(added)
        return len(added)

    def _change(self, job, state, detail=""):
        with self.manager.library.connect() as db:
            db.execute("UPDATE exports SET state=?,detail=? WHERE id=?", (state, detail, job.id))
        job.state, job.detail = state, detail

    def stop(self, job):
        if self.current is job:
            self.cancel.set()
        elif job.state == "waiting":
            self._change(job, "cancelled", "已取消")

    def retry(self, job):
        if job.state not in ("failed", "interrupted", "cancelled"):
            return
        if any(j.plan == job.plan and j.state in ("waiting", "running") for j in self.jobs):
            raise ValueError("相同任务已在队列里")
        self._change(job, "waiting")

    def forget(self, job):
        if job.state in ("running", "waiting"):
            raise ValueError("请先取消该任务")
        with self.manager.library.connect() as db:
            db.execute("DELETE FROM exports WHERE id=?", (job.id,))
        self.jobs.remove(job)

    def _worker(self, plan):
        def report(value, text):
            self.progress = (min(1., max(0., value)), text)

        try:
            output = plan.execute(self.manager, self.cancel, report)
            self.outcome = ("done", str(output))
        except InterruptedError as exc:
            self.outcome = ("cancelled", str(exc))
        except Exception as exc:
            self.outcome = ("failed", str(exc))

    def tick(self):
        if self.current and not self.thread.is_alive():
            self._change(self.current, *self.outcome)
            self.current = self.thread = None
        if self.current or self.paused or self.error:
            return
        job = next((j for j in self.jobs if j.state == "waiting"), None)
        if job:
            self._change(job, "running")
            self.progress = (0., "准备视频")
            self.cancel.clear()
            self.current = job
            self.outcome = ("interrupted", "任务异常退出")
            self.thread = threading.Thread(target=self._worker, args=(job.plan,),
                                           name="compilation-queue", daemon=False)
            self.thread.start()

    def shutdown(self):
        self.paused = True
        if self.current:
            self.cancel.set()
            self.thread.join()
            self.tick()
