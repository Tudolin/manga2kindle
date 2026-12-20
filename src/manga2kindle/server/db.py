"""SQLite do servidor: perfis, séries do catálogo e fila de pedidos."""
from __future__ import annotations

import json
import secrets
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  token TEXT UNIQUE NOT NULL,
  name TEXT NOT NULL,
  kindle_email TEXT NOT NULL,
  kindle_model TEXT NOT NULL DEFAULT 'KPW6',
  rtl INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS series (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  anilist_id INTEGER UNIQUE,
  title TEXT NOT NULL,
  cover TEXT,
  color TEXT,
  description TEXT,
  status TEXT,
  volumes INTEGER,
  suwayomi_id INTEGER,
  source_name TEXT,
  scanlator TEXT,
  volume_map TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS favorites (
  user_id INTEGER NOT NULL,
  kind TEXT NOT NULL,            -- manga | book
  ref TEXT NOT NULL,             -- manga: id AniList · livro: g<id Gutenberg> | u<id upload> | ol:<obra>
  title TEXT NOT NULL,
  cover TEXT,
  note TEXT,                     -- ex.: "Lendo · cap. 120" (vindo do MyAnimeList)
  progress REAL,                 -- capítulos lidos (MAL)
  source TEXT,                   -- manual | mal | openlibrary
  created_at TEXT NOT NULL,
  PRIMARY KEY (user_id, kind, ref)
);
CREATE TABLE IF NOT EXISTS books (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source TEXT NOT NULL,          -- gutenberg | upload
  source_id TEXT,
  owner_id INTEGER,              -- upload: só o dono vê
  title TEXT NOT NULL,
  author TEXT,
  cover TEXT,
  lang TEXT,
  file TEXT,                     -- upload: caminho do arquivo original
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS book_jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  book_id INTEGER NOT NULL,
  delivery TEXT NOT NULL DEFAULT 'kindle',
  status TEXT NOT NULL DEFAULT 'queued',
  progress TEXT,
  pct INTEGER NOT NULL DEFAULT 0,
  error TEXT,
  files TEXT,
  sent_at TEXT,
  size_mb REAL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reads (
  user_id INTEGER NOT NULL,
  series_id INTEGER NOT NULL,
  number REAL NOT NULL,          -- número do capítulo (vale para qualquer fonte)
  read_at TEXT NOT NULL,
  PRIMARY KEY (user_id, series_id, number)
);
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id),
  series_id INTEGER NOT NULL REFERENCES series(id),
  label TEXT NOT NULL,
  chapter_ids TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'queued',
  progress TEXT,
  error TEXT,
  files TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
"""

KINDLE_MODELS = {
    "KPW6": "Kindle Paperwhite (12ª geração, 2024)",
    "KPW5": "Kindle Paperwhite (11ª geração, 2021)",
    "K11": "Kindle básico (11ª geração, 2022/2024)",
    "KPW34": "Kindle Paperwhite (3ª/4ª geração)",
    "KO": "Kindle Oasis (2/3)",
    "KCS": "Kindle Colorsoft",
    "KS": "Kindle Scribe",
}


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class DB:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.conn.executescript(SCHEMA)
            self._migrate()
            self.conn.commit()

    def _migrate(self) -> None:
        """Colunas novas em bancos antigos (sem perder dados)."""
        wanted = {
            "users": {"kcc_opts": "TEXT", "mal_username": "TEXT", "ol_username": "TEXT", "langs": "TEXT"},
            "series": {"link_failed_at": "TEXT", "lang": "TEXT", "chapter_count": "INTEGER"},
            "jobs": {"delivery": "TEXT NOT NULL DEFAULT 'kindle'", "pct": "INTEGER NOT NULL DEFAULT 0",
                     "sent_at": "TEXT", "size_mb": "REAL", "chapter_nums": "TEXT"},
        }
        for table, cols in wanted.items():
            have = {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}
            for col, decl in cols.items():
                if col not in have:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")

    def q(self, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def x(self, sql: str, args: tuple = ()) -> int:
        with self.lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur.lastrowid

    # ---- usuários ----
    def create_user(self, name: str, email: str, model: str, rtl: bool) -> dict:
        token = secrets.token_urlsafe(24)
        uid = self.x("INSERT INTO users(token,name,kindle_email,kindle_model,rtl,created_at) "
                     "VALUES (?,?,?,?,?,?)", (token, name, email, model, int(rtl), now()))
        return self.user(uid)

    def update_user(self, uid: int, **fields) -> dict:
        if "langs" in fields and isinstance(fields["langs"], list):
            fields["langs"] = json.dumps(fields["langs"])
        if "kcc_opts" in fields and isinstance(fields["kcc_opts"], dict):
            fields["kcc_opts"] = json.dumps(fields["kcc_opts"])
        allowed = {k: v for k, v in fields.items()
                   if k in ("name", "kindle_email", "kindle_model", "rtl", "kcc_opts",
                           "mal_username", "ol_username", "langs") and v is not None}
        if allowed:
            sets = ", ".join(f"{k}=?" for k in allowed)
            self.x(f"UPDATE users SET {sets} WHERE id=?", (*allowed.values(), uid))
        return self.user(uid)

    def user(self, uid: int) -> dict | None:
        r = self.q("SELECT * FROM users WHERE id=?", (uid,))
        return r[0] if r else None

    def local_user(self) -> dict:
        """App no PC: o primeiro perfil (criado na hora, se ainda não existir)."""
        rows = self.q("SELECT * FROM users ORDER BY id LIMIT 1")
        return rows[0] if rows else self.create_user("Eu", "", "KPW6", True)

    def user_by_token(self, token: str) -> dict | None:
        r = self.q("SELECT * FROM users WHERE token=?", (token,))
        return r[0] if r else None

    # ---- séries ----
    def upsert_series(self, anilist: dict) -> dict:
        existing = self.q("SELECT * FROM series WHERE anilist_id=?", (anilist["id"],))
        if existing:
            return existing[0]
        sid = self.x(
            "INSERT INTO series(anilist_id,title,cover,color,description,status,volumes,created_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (anilist["id"], anilist["title"], anilist.get("cover"), anilist.get("color"),
             anilist.get("description"), anilist.get("status"), anilist.get("volumes"), now()))
        return self.series(sid)

    def series(self, sid: int) -> dict | None:
        r = self.q("SELECT * FROM series WHERE id=?", (sid,))
        if not r:
            return None
        s = r[0]
        s["volume_map"] = json.loads(s["volume_map"]) if s["volume_map"] else None
        return s

    def series_by_anilist(self, anilist_id: int) -> dict | None:
        r = self.q("SELECT id FROM series WHERE anilist_id=?", (anilist_id,))
        return self.series(r[0]["id"]) if r else None

    def link_series(self, sid: int, suwayomi_id: int, source_name: str, lang: str | None = None) -> None:
        self.x("UPDATE series SET suwayomi_id=?, source_name=?, lang=?, link_failed_at=NULL WHERE id=?",
               (suwayomi_id, source_name, lang, sid))

    def set_volume_map(self, sid: int, vmap: dict | None) -> None:
        self.x("UPDATE series SET volume_map=? WHERE id=?",
               (json.dumps(vmap) if vmap else None, sid))

    def library(self) -> list[dict]:
        return self.q(
            "SELECT s.*, (SELECT MAX(created_at) FROM jobs j WHERE j.series_id=s.id) AS last_job "
            "FROM series s WHERE suwayomi_id IS NOT NULL "
            "ORDER BY last_job IS NULL, last_job DESC, s.title")

    # ---- pedidos ----
    def create_job(self, uid: int, sid: int, label: str, chapter_ids: list[int],
                   delivery: str = "kindle", nums: list[float] | None = None) -> int:
        t = now()
        return self.x("INSERT INTO jobs(user_id,series_id,label,chapter_ids,delivery,chapter_nums,created_at,updated_at)"
                      " VALUES (?,?,?,?,?,?,?,?)",
                      (uid, sid, label, json.dumps(chapter_ids), delivery,
                       json.dumps(nums) if nums is not None else None, t, t))

    # ---- leitura ----
    def set_read(self, uid: int, sid: int, nums: list[float], read: bool) -> None:
        t = now()
        with self.lock:
            if read:
                self.conn.executemany("INSERT OR IGNORE INTO reads(user_id,series_id,number,read_at) VALUES (?,?,?,?)",
                                      [(uid, sid, float(n), t) for n in nums])
            else:
                self.conn.executemany("DELETE FROM reads WHERE user_id=? AND series_id=? AND number=?",
                                      [(uid, sid, float(n)) for n in nums])
            self.conn.commit()

    def reads(self, uid: int, sid: int) -> set[float]:
        return {r["number"] for r in self.q("SELECT number FROM reads WHERE user_id=? AND series_id=?", (uid, sid))}

    def read_summary(self, uid: int) -> dict[int, dict]:
        """Por série: quantos capítulos lidos, o maior e quando leu por último."""
        return {r["series_id"]: r for r in self.q(
            "SELECT series_id, COUNT(*) AS n, MAX(number) AS last, MAX(read_at) AS at"
            " FROM reads WHERE user_id=? GROUP BY series_id", (uid,))}

    def delivered(self, uid: int, sid: int) -> list[dict]:
        """Pedidos prontos desta pessoa para a série (para marcar volumes já baixados)."""
        return self.q("SELECT chapter_ids, chapter_nums, delivery, sent_at, updated_at FROM jobs"
                      " WHERE user_id=? AND series_id=? AND status='done'", (uid, sid))

    def set_chapter_count(self, sid: int, n: int) -> None:
        self.x("UPDATE series SET chapter_count=? WHERE id=? AND (chapter_count IS NULL OR chapter_count<>?)",
               (n, sid, n))

    def job(self, jid: int) -> dict | None:
        r = self.q("SELECT * FROM jobs WHERE id=?", (jid,))
        return r[0] if r else None

    def update_job(self, jid: int, **f) -> None:
        f["updated_at"] = now()
        sets = ", ".join(f"{k}=?" for k in f)
        self.x(f"UPDATE jobs SET {sets} WHERE id=?", (*f.values(), jid))

    ACTIVE = ("downloading", "downloaded", "packing", "converting", "sending")

    def claim(self, from_status: str, to_status: str, progress: str) -> dict | None:
        """Pega o próximo pedido de forma justa: primeiro de quem tem menos pedidos
        em andamento; empate, o mais antigo. Atômico (lock + UPDATE condicional)."""
        with self.lock:
            rows = self.conn.execute(
                "SELECT j.*, (SELECT COUNT(*) FROM jobs a WHERE a.user_id=j.user_id AND a.status IN "
                "('downloading','downloaded','packing','converting','sending','waiting_pc','pc_converting')) AS busy "
                "FROM jobs j WHERE j.status=? ORDER BY busy, j.id LIMIT 1", (from_status,)).fetchall()
            if not rows:
                return None
            job = dict(rows[0])
            cur = self.conn.execute("UPDATE jobs SET status=?, progress=?, updated_at=? "
                                    "WHERE id=? AND status=?",
                                    (to_status, progress, now(), job["id"], from_status))
            self.conn.commit()
            return job if cur.rowcount else None

    def status_of(self, jid: int) -> str | None:
        r = self.q("SELECT status FROM jobs WHERE id=?", (jid,))
        return r[0]["status"] if r else None

    def cancel(self, jid: int, uid: int) -> bool:
        with self.lock:
            cur = self.conn.execute(
                "UPDATE jobs SET status='cancelled', progress=NULL, updated_at=? "
                "WHERE id=? AND user_id=? AND status NOT IN ('done','error','cancelled')",
                (now(), jid, uid))
            self.conn.commit()
            return bool(cur.rowcount)

    def queue_position(self, jid: int) -> int:
        """Quantos pedidos estão na frente (aproximado: mesma regra justa)."""
        rows = self.q("SELECT id FROM jobs WHERE status='queued' ORDER BY id")
        ids = [r["id"] for r in rows]
        return ids.index(jid) if jid in ids else 0

    def jobs_for(self, uid: int, limit: int = 50) -> list[dict]:
        return self.q(
            "SELECT j.id, j.label, j.status, j.progress, j.error, j.created_at, j.updated_at,"
            " j.delivery, j.pct, j.sent_at, j.size_mb, j.files,"
            " s.title, s.cover, s.lang FROM jobs j JOIN series s ON s.id=j.series_id"
            " WHERE j.user_id=? ORDER BY j.id DESC LIMIT ?", (uid, limit))

    # ---- favoritos ----
    def favorites(self, uid: int, kind: str | None = None) -> list[dict]:
        if kind:
            return self.q("SELECT * FROM favorites WHERE user_id=? AND kind=? ORDER BY created_at DESC",
                          (uid, kind))
        return self.q("SELECT * FROM favorites WHERE user_id=? ORDER BY created_at DESC", (uid,))

    def is_favorite(self, uid: int, kind: str, ref: str) -> bool:
        return bool(self.q("SELECT 1 FROM favorites WHERE user_id=? AND kind=? AND ref=?",
                           (uid, kind, ref)))

    def add_favorite(self, uid: int, kind: str, ref: str, title: str, cover: str | None,
                     note: str | None = None, progress: float | None = None,
                     source: str = "manual") -> None:
        self.x("INSERT INTO favorites(user_id,kind,ref,title,cover,note,progress,source,created_at) "
               "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id,kind,ref) DO UPDATE SET "
               "note=COALESCE(excluded.note, note), progress=COALESCE(excluded.progress, progress), "
               "cover=COALESCE(excluded.cover, cover)",
               (uid, kind, ref, title, cover, note, progress, source, now()))

    def remove_favorite(self, uid: int, kind: str, ref: str) -> None:
        self.x("DELETE FROM favorites WHERE user_id=? AND kind=? AND ref=?", (uid, kind, ref))

    # ---- livros ----
    def book_row(self, source: str, source_id: str, owner: int | None = None, **meta) -> dict:
        r = self.q("SELECT * FROM books WHERE source=? AND source_id=? AND "
                   "(owner_id IS ? OR owner_id=?)", (source, source_id, owner, owner))
        if r:
            return r[0]
        bid = self.x("INSERT INTO books(source,source_id,owner_id,title,author,cover,lang,file,created_at)"
                     " VALUES (?,?,?,?,?,?,?,?,?)",
                     (source, source_id, owner, meta.get("title") or "Sem título", meta.get("author"),
                      meta.get("cover"), meta.get("lang"), meta.get("file"), now()))
        return self.q("SELECT * FROM books WHERE id=?", (bid,))[0]

    def book(self, bid: int) -> dict | None:
        r = self.q("SELECT * FROM books WHERE id=?", (bid,))
        return r[0] if r else None

    def uploads(self, uid: int) -> list[dict]:
        return self.q("SELECT * FROM books WHERE source='upload' AND owner_id=? ORDER BY id DESC", (uid,))

    def create_book_job(self, uid: int, book_id: int, delivery: str) -> int:
        t = now()
        return self.x("INSERT INTO book_jobs(user_id,book_id,delivery,created_at,updated_at) "
                      "VALUES (?,?,?,?,?)", (uid, book_id, delivery, t, t))

    def book_job(self, jid: int) -> dict | None:
        r = self.q("SELECT * FROM book_jobs WHERE id=?", (jid,))
        return r[0] if r else None

    def update_book_job(self, jid: int, **f) -> None:
        f["updated_at"] = now()
        sets = ", ".join(f"{k}=?" for k in f)
        self.x(f"UPDATE book_jobs SET {sets} WHERE id=?", (*f.values(), jid))

    def claim_book_job(self) -> dict | None:
        with self.lock:
            rows = self.conn.execute(
                "SELECT j.*, (SELECT COUNT(*) FROM book_jobs a WHERE a.user_id=j.user_id AND "
                "a.status IN ('downloading','converting','sending')) AS busy FROM book_jobs j "
                "WHERE j.status='queued' ORDER BY busy, j.id LIMIT 1").fetchall()
            if not rows:
                return None
            job = dict(rows[0])
            cur = self.conn.execute("UPDATE book_jobs SET status='downloading', updated_at=? "
                                    "WHERE id=? AND status='queued'", (now(), job["id"]))
            self.conn.commit()
            return job if cur.rowcount else None

    def book_jobs_for(self, uid: int, limit: int = 50) -> list[dict]:
        return self.q(
            "SELECT j.id, j.status, j.progress, j.error, j.created_at, j.updated_at, j.delivery, j.pct,"
            " j.sent_at, j.size_mb, j.files, b.title, b.author, b.cover, b.source, b.source_id"
            " FROM book_jobs j JOIN books b ON b.id=j.book_id WHERE j.user_id=?"
            " ORDER BY j.id DESC LIMIT ?", (uid, limit))

    def stats(self, uid: int) -> dict:
        m = self.q("SELECT COUNT(*) n, COALESCE(SUM(size_mb),0) mb FROM jobs WHERE user_id=? AND status='done'",
                   (uid,))[0]
        b = self.q("SELECT COUNT(*) n, COALESCE(SUM(size_mb),0) mb FROM book_jobs WHERE user_id=? "
                   "AND status='done'", (uid,))[0]
        return {"manga_done": m["n"], "books_done": b["n"], "mb": round(m["mb"] + b["mb"], 1),
                "favorites": len(self.favorites(uid))}

    def reset_running(self) -> None:
        """Pedidos que estavam rodando quando o servidor caiu voltam para a fila."""
        self.x("UPDATE jobs SET status='queued', progress='Reiniciado' "
               "WHERE status NOT IN ('queued','done','error','cancelled','waiting_pc','pc_converting')")
        self.x("UPDATE book_jobs SET status='queued', progress='Reiniciado' "
               "WHERE status NOT IN ('queued','done','error','cancelled')")
