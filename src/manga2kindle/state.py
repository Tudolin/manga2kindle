"""Registro do que já foi convertido/enviado, para o modo automático não repetir."""
from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS volumes (
  manga_id     INTEGER NOT NULL,
  volume       INTEGER NOT NULL,
  part         INTEGER NOT NULL DEFAULT 1,
  chapters_sig TEXT    NOT NULL,
  file         TEXT,
  sent_at      TEXT,
  PRIMARY KEY (manga_id, volume, part)
);
"""


def chapters_signature(chapter_ids: list[int]) -> str:
    return hashlib.sha1(",".join(map(str, sorted(chapter_ids))).encode()).hexdigest()[:16]


class State:
    def __init__(self, path: Path):
        self.db = sqlite3.connect(path)
        self.db.executescript(SCHEMA)

    def was_sent(self, manga_id: int, volume: int, sig: str) -> bool:
        row = self.db.execute(
            "SELECT 1 FROM volumes WHERE manga_id=? AND volume=? AND chapters_sig=? "
            "AND sent_at IS NOT NULL LIMIT 1", (manga_id, volume, sig)).fetchone()
        return row is not None

    def record(self, manga_id: int, volume: int, part: int, sig: str, file: Path,
               sent: bool) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO volumes VALUES (?,?,?,?,?,?)",
            (manga_id, volume, part, sig, str(file),
             datetime.now().isoformat(timespec="seconds") if sent else None))
        self.db.commit()

    def history(self, manga_id: int | None = None) -> list[tuple]:
        sql = "SELECT manga_id, volume, part, file, sent_at FROM volumes"
        args: tuple = ()
        if manga_id is not None:
            sql += " WHERE manga_id=?"
            args = (manga_id,)
        return self.db.execute(sql + " ORDER BY manga_id, volume, part", args).fetchall()
