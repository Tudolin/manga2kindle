"""Fila de livros: rápida (baixa um arquivo, converte se preciso, envia).

Fontes: Project Gutenberg (domínio público) e arquivos enviados pela própria pessoa.
Formatos que a Amazon aceita por e-mail vão direto: EPUB, PDF, DOCX, DOC, RTF, TXT, HTML.
MOBI / AZW3 / AZW são abertos com a biblioteca `mobi` (KindleUnpack) e viram EPUB.
"""
from __future__ import annotations

import json
import shutil
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

from manga2kindle.config import AppConfig, Secrets
from manga2kindle.pipeline.sender import send_to_kindle
from manga2kindle.server import gutenberg
from manga2kindle.server.db import DB
from manga2kindle.utils import log

DIRECT = {".epub", ".pdf", ".docx", ".doc", ".rtf", ".txt", ".html", ".htm"}
KINDLE_ONLY = {".mobi", ".azw3", ".azw", ".prc"}
ALLOWED = DIRECT | KINDLE_ONLY


class Stop(Exception):
    pass


class BookWorker(threading.Thread):
    def __init__(self, db: DB, cfg: AppConfig, secrets: Secrets, cache: Path, catalog: gutenberg.Catalog):
        super().__init__(daemon=True, name="m2k-books")
        self.db, self.cfg, self.secrets, self.catalog = db, cfg, secrets, catalog
        self.dir = cache / "books"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.wake = threading.Event()

    def run(self) -> None:
        self.catalog.ensure()
        last_check = time.time()
        while True:
            if time.time() - last_check > 6 * 3600:
                self.catalog.ensure()
                last_check = time.time()
            job = self.db.claim_book_job()
            if not job:
                self.wake.wait(timeout=5)
                self.wake.clear()
                continue
            try:
                self.process(job)
            except Stop:
                pass
            except Exception as exc:
                log.error(traceback.format_exc())
                if (self.db.book_job(job["id"]) or {}).get("status") != "cancelled":
                    self.db.update_book_job(job["id"], status="error", progress=None,
                                            error=friendly(exc))

    def step(self, jid: int, status: str, progress: str, pct: int) -> None:
        if (self.db.book_job(jid) or {}).get("status") == "cancelled":
            raise Stop()
        self.db.update_book_job(jid, status=status, progress=progress, pct=pct)

    def process(self, job: dict) -> None:
        jid, delivery = job["id"], job["delivery"]
        book = self.db.book(job["book_id"])
        user = self.db.user(job["user_id"])
        limit = self.cfg.send.max_attachment_mb

        # 1) arquivo de origem
        if book["source"] == "gutenberg":
            gid = int(book["source_id"])
            src = self.dir / f"g{gid}.epub"
            if not src.exists():
                self.step(jid, "downloading", "Baixando do Project Gutenberg", 20)
                gutenberg.download_epub(gid, src, images=True)
            if delivery != "phone" and src.stat().st_size / 1_048_576 > limit:
                lite = self.dir / f"g{gid}-texto.epub"
                if not lite.exists():
                    self.step(jid, "downloading", "Livro grande: baixando a versão sem imagens", 35)
                    gutenberg.download_epub(gid, lite, images=False)
                src = lite
        else:
            src = Path(book["file"])
            if not src.exists():
                raise RuntimeError("O arquivo enviado não está mais no servidor. Envie de novo.")

        # 2) formato que o Kindle aceita por e-mail
        out = src
        if src.suffix.lower() in KINDLE_ONLY:
            self.step(jid, "converting", "Convertendo para EPUB", 55)
            out = convert_mobi(src, self.dir / f"conv-{book['id']}")

        files = [out]
        name = safe(f"{book['title']}{(' - ' + book['author']) if book.get('author') else ''}")
        final = self.dir / f"job{jid}" / f"{name}{out.suffix.lower()}"
        final.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(out, final)
        files = [final]
        mb = final.stat().st_size / 1_048_576

        sent_at = None
        if delivery in ("kindle", "both"):
            if mb > limit:
                raise RuntimeError(f"O arquivo tem {mb:.0f} MB e o e-mail aceita até {limit:.0f} MB. "
                                   "Peça para o celular e passe ao Kindle pelo cabo USB.")
            self.step(jid, "sending", f"Enviando ao Kindle ({mb:.1f} MB)", 85)
            send_to_kindle(final, self.secrets, to=user["kindle_email"], subject=book["title"])
            sent_at = datetime.now().isoformat(timespec="seconds")
        self.db.update_book_job(jid, status="done", progress=None, pct=100, sent_at=sent_at,
                                size_mb=round(mb, 1), files=json.dumps([str(f) for f in files]))
        log.info(f"Livro {jid} concluído: {book['title']} → {user['name']} ({delivery})")


def convert_mobi(src: Path, workdir: Path) -> Path:
    """MOBI/AZW3 sem DRM → EPUB (KF8) ou HTML (MOBI antigo). Arquivos com DRM falham aqui."""
    import mobi
    shutil.rmtree(workdir, ignore_errors=True)
    tmpdir, path = mobi.extract(str(src))
    try:
        p = Path(path)
        if p.suffix.lower() not in (".epub", ".html", ".htm", ".pdf"):
            raise RuntimeError("Não consegui converter esse arquivo. Ele pode ter DRM.")
        workdir.mkdir(parents=True, exist_ok=True)
        dest = workdir / f"{src.stem}{p.suffix.lower()}"
        shutil.copy2(p, dest)
        return dest
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def safe(name: str) -> str:
    return "".join(c for c in name if c not in '<>:"/\\|?*\n').strip()[:120]


def friendly(exc: Exception) -> str:
    msg = str(exc)
    low = msg.lower()
    if "drm" in low or "encrypt" in low:
        return "Esse arquivo tem proteção (DRM) e não pode ser convertido."
    if "authentication" in low or "username and password" in low:
        return "O e-mail de envio recusou o login. Confira o usuário e a senha de app do e-mail."
    if "timed out" in low or "timeout" in low:
        return "O servidor do livro demorou demais. Tente de novo em alguns minutos."
    return msg[:300]
