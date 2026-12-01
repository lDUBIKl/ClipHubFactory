"""SQLite-состояние: дедупликация видео, клипов и публикаций."""

from __future__ import annotations

import logging
import sqlite3
import time
from pathlib import Path

log = logging.getLogger("cliphub.state")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS videos (
    video_id   TEXT PRIMARY KEY,
    stream     TEXT,
    title      TEXT,
    url        TEXT,
    first_seen REAL,
    processed  INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS clips (
    clip_id    TEXT PRIMARY KEY,   -- video_id + start + end
    video_id   TEXT,
    start_s    REAL,
    end_s      REAL,
    score      REAL,
    hook       TEXT,
    created_at REAL
);
CREATE TABLE IF NOT EXISTS publications (
    clip_id      TEXT PRIMARY KEY,
    yt_video_id  TEXT,
    yt_url       TEXT,
    published_at REAL,
    status       TEXT
);
"""


class StateDB:
    def __init__(self, path: str | Path):
        self.conn = sqlite3.connect(str(path))
        self.conn.executescript(_SCHEMA)
        self.conn.commit()

    # ---- videos ----------------------------------------------------------
    def known_video(self, video_id: str) -> bool:
        row = self.conn.execute(
            "SELECT processed FROM videos WHERE video_id=?", (video_id,)
        ).fetchone()
        return row is not None

    def mark_video(self, video_id: str, stream: str, title: str, url: str) -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO videos VALUES (?,?,?,?,?,0)",
            (video_id, stream, title, url, time.time()),
        )
        self.conn.commit()

    def mark_video_processed(self, video_id: str) -> None:
        self.conn.execute(
            "UPDATE videos SET processed=1 WHERE video_id=?", (video_id,)
        )
        self.conn.commit()

    # ---- clips -----------------------------------------------------------
    def clip_exists(self, video_id: str, start: float, end: float) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM clips WHERE video_id=? AND ABS(start_s-?)<2",
            (video_id, start),
        ).fetchone()
        return row is not None

    def add_clip(self, video_id: str, start: float, end: float,
                 score: float, hook: str) -> str:
        clip_id = f"{video_id}_{start:.1f}_{end:.1f}"
        self.conn.execute(
            "INSERT OR REPLACE INTO clips VALUES (?,?,?,?,?,?,?)",
            (clip_id, video_id, start, end, score, hook, time.time()),
        )
        self.conn.commit()
        return clip_id

    # ---- publications ----------------------------------------------------
    def was_published(self, clip_id: str) -> bool:
        return self.conn.execute(
            "SELECT 1 FROM publications WHERE clip_id=?", (clip_id,)
        ).fetchone() is not None

    def mark_published(self, clip_id: str, yt_video_id: str,
                       yt_url: str, status: str = "ok") -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO publications VALUES (?,?,?,?,?)",
            (clip_id, yt_video_id, yt_url, time.time(), status),
        )
        self.conn.commit()
        log.info("Опубликован %s -> %s", clip_id, yt_url)

    def published_count_today(self) -> int:
        day_start = time.time() - (time.time() % 86400)
        (n,) = self.conn.execute(
            "SELECT COUNT(*) FROM publications WHERE published_at>=?", (day_start,)
        ).fetchone()
        return n

    def close(self) -> None:
        self.conn.close()
