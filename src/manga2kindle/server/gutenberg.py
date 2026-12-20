"""Livros em domínio público do Project Gutenberg.

O catálogo oficial (pg_catalog.csv.gz, ~6 MB, ~80 mil livros) é baixado uma vez por
semana para um SQLite com busca de texto (FTS5). Assim a busca é local e rápida,
sem depender de APIs de terceiros.
"""
from __future__ import annotations

import csv
import gzip
import io
import re
import sqlite3
import threading
import time
from pathlib import Path

import httpx

from manga2kindle.utils import log

CATALOG_URL = "https://www.gutenberg.org/cache/epub/feeds/pg_catalog.csv.gz"
BASE = "https://www.gutenberg.org"
HEADERS = {"User-Agent": "manga2kindle/0.1 (+https://github.com/Tudolin/manga2kindle)"}
REFRESH_DAYS = 7
LANG_PT = {"pt": "Português", "en": "Inglês", "es": "Espanhol", "fr": "Francês", "de": "Alemão",
           "it": "Italiano", "la": "Latim", "nl": "Holandês", "fi": "Finlandês"}


class Catalog:
    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        self._popular: dict[str, tuple[float, list[int]]] = {}

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, check_same_thread=False)
        c.row_factory = sqlite3.Row
        return c

    # ---------- carga ----------
    def ready(self) -> bool:
        if not self.path.exists():
            return False
        try:
            with self._conn() as c:
                return c.execute("SELECT COUNT(*) FROM books").fetchone()[0] > 1000
        except sqlite3.Error:
            return False

    def stale(self) -> bool:
        return not self.ready() or time.time() - self.path.stat().st_mtime > REFRESH_DAYS * 86400

    def refresh(self) -> None:
        with self.lock:
            log.info("Gutenberg: baixando o catálogo")
            r = httpx.get(CATALOG_URL, headers=HEADERS, timeout=120, follow_redirects=True)
            r.raise_for_status()
            rows = csv.DictReader(io.StringIO(gzip.decompress(r.content).decode("utf-8")))
            tmp = self.path.with_suffix(".tmp")
            tmp.unlink(missing_ok=True)
            c = sqlite3.connect(tmp)
            c.executescript("""
              CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT, authors TEXT, lang TEXT,
                                  subjects TEXT, shelves TEXT, issued TEXT);
              CREATE VIRTUAL TABLE fts USING fts5(title, authors, subjects, shelves,
                                                  content='books', content_rowid='id',
                                                  tokenize='unicode61 remove_diacritics 2');
            """)
            n = 0
            for x in rows:
                if x.get("Type") != "Text":
                    continue
                try:
                    bid = int(x["Text#"])
                except (KeyError, ValueError):
                    continue
                title = " ".join(x["Title"].split())
                c.execute("INSERT INTO books VALUES (?,?,?,?,?,?,?)",
                          (bid, title, x["Authors"], x["Language"].split(";")[0].strip(),
                           x["Subjects"], x["Bookshelves"], x["Issued"]))
                n += 1
            c.execute("INSERT INTO fts(fts) VALUES ('rebuild')")
            c.commit()
            c.close()
            tmp.replace(self.path)
            log.info(f"Gutenberg: catálogo com {n} livros")

    def ensure(self) -> None:
        if self.stale():
            try:
                self.refresh()
            except Exception as exc:
                log.warning(f"Gutenberg: não consegui atualizar o catálogo ({exc})")

    # ---------- consulta ----------
    def search(self, q: str, lang: str | None = None, limit: int = 40) -> list[dict]:
        terms = [t for t in re.findall(r"\w+", q, re.UNICODE) if len(t) > 1]
        if not terms or not self.ready():
            return []
        match = " ".join(f'"{t}"*' for t in terms)
        sql = ("SELECT b.* FROM fts JOIN books b ON b.id = fts.rowid WHERE fts MATCH ? "
               + ("AND b.lang = ? " if lang else "")
               + "ORDER BY (b.lang = 'pt') DESC, (b.lang = 'en') DESC, bm25(fts, 10.0, 6.0, 1.0, 1.0) "
                 "LIMIT ?")
        args = (match, lang, limit) if lang else (match, limit)
        with self._conn() as c:
            return [card(dict(r)) for r in c.execute(sql, args)]

    def get(self, bid: int) -> dict | None:
        with self._conn() as c:
            r = c.execute("SELECT * FROM books WHERE id=?", (bid,)).fetchone()
        return card(dict(r), full=True) if r else None

    def many(self, ids: list[int]) -> list[dict]:
        if not ids or not self.ready():
            return []
        with self._conn() as c:
            rows = {r["id"]: dict(r) for r in
                    c.execute(f"SELECT * FROM books WHERE id IN ({','.join('?' * len(ids))})", ids)}
        return [card(rows[i]) for i in ids if i in rows]

    def popular(self, lang: str | None) -> list[dict]:
        """Mais baixados (página pública do Gutenberg), guardado por 1 dia."""
        key = lang or "all"
        hit = self._popular.get(key)
        if not hit or time.time() - hit[0] > 86400:
            url = (f"{BASE}/ebooks/search/?query=l.{lang}&sort_order=downloads" if lang
                   else f"{BASE}/browse/scores/top")
            try:
                html = httpx.get(url, headers=HEADERS, timeout=30, follow_redirects=True).text
                ids, seen = [], set()
                for m in re.findall(r'href="/ebooks/(\d+)"', html):
                    if m not in seen:
                        seen.add(m)
                        ids.append(int(m))
                hit = (time.time(), ids[:48])
                self._popular[key] = hit
            except Exception as exc:
                log.warning(f"Gutenberg: populares indisponíveis ({exc})")
                hit = hit or (time.time(), [])
        return self.many(hit[1])

    def match(self, title: str, author: str | None) -> dict | None:
        """Acha um livro do catálogo pelo título (+ autor), para importar listas."""
        res = self.search(f"{title} {author or ''}".strip(), limit=5) or self.search(title, limit=5)
        want = _norm(title)
        for r in res:
            if _norm(r["title"]).startswith(want[:20]):
                return r
        return None


def _norm(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", s)


def nice_author(raw: str) -> str:
    """'Assis, Machado de, 1839-1908' → 'Machado de Assis'."""
    first = (raw or "").split(";")[0].strip()
    first = re.sub(r",?\s*\d{3,4}\??-\d{0,4}\??", "", first).strip(" ,")
    first = re.sub(r"\s*\[[^\]]*\]", "", first)
    first = re.sub(r"\s*\([^)]*\)", "", first)
    if "," in first:
        last, rest = first.split(",", 1)
        first = f"{rest.strip()} {last.strip()}"
    return first or "Autor desconhecido"


def card(r: dict, full: bool = False) -> dict:
    bid = r["id"]
    title = r["title"]
    main, _, sub = title.partition("\n")
    out = {"kind": "book", "source": "gutenberg", "id": f"g{bid}", "gid": bid,
           "title": main.strip() if main else title, "subtitle": sub.strip() or None,
           "author": nice_author(r.get("authors", "")), "lang": r.get("lang"),
           "lang_name": LANG_PT.get(r.get("lang"), r.get("lang")),
           "cover": f"/api/books/cover/{bid}"}
    if full:
        subj = [s.strip() for s in (r.get("subjects") or "").split(";") if s.strip()]
        shelves = [s.replace("Category: ", "").strip() for s in (r.get("shelves") or "").split(";")
                   if s.strip()]
        out |= {"subjects": subj[:6], "shelves": shelves[:6], "issued": r.get("issued"),
                "url": f"{BASE}/ebooks/{bid}"}
    return out


def download_epub(bid: int, dest: Path, images: bool = True) -> Path:
    url = f"{BASE}/ebooks/{bid}.epub3.images" if images else f"{BASE}/ebooks/{bid}.epub.noimages"
    with httpx.stream("GET", url, headers=HEADERS, timeout=120, follow_redirects=True) as r:
        r.raise_for_status()
        tmp = dest.with_suffix(".part")
        with open(tmp, "wb") as f:
            for chunk in r.iter_bytes():
                f.write(chunk)
    tmp.replace(dest)
    return dest


def cover_bytes(bid: int) -> tuple[bytes, str]:
    r = httpx.get(f"{BASE}/cache/epub/{bid}/pg{bid}.cover.medium.jpg", headers=HEADERS,
                  timeout=30, follow_redirects=True)
    r.raise_for_status()
    return r.content, r.headers.get("content-type", "image/jpeg")
