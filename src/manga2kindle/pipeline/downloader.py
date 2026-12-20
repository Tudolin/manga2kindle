"""Baixa as páginas de cada capítulo através do Suwayomi (que usa a extensão da fonte)."""
from __future__ import annotations

import io
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

from manga2kindle.suwayomi.client import Chapter, SuwayomiClient
from manga2kindle.utils import log

DONE_MARKER = ".done"


def _normalize_image(data: bytes) -> tuple[bytes, str]:
    """Mantém JPEG, PNG e WEBP como vieram (o KCC lê os três; reconverter só incha o arquivo).
    Outros formatos (AVIF, GIF, BMP...) viram JPEG de alta qualidade."""
    img = Image.open(io.BytesIO(data))
    img.load()
    fmt = (img.format or "").upper()
    if fmt in ("JPEG", "PNG", "WEBP"):
        return data, {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}[fmt]
    buf = io.BytesIO()
    img = img.convert("RGB")
    small = img.resize((64, 64))
    if all(max(px) - min(px) <= 8 for px in small.getdata()):
        img = img.convert("L")  # mangá P&B
    img.save(buf, "JPEG", quality=92)
    return buf.getvalue(), ".jpg"


def is_useless(data: bytes) -> bool:
    """Só descarta imagem totalmente lisa (espaçador em branco/preto).

    Atenção: NÃO descartar por tamanho. Muitos sites fatiam a página em faixas
    horizontais pequenas, e essas faixas são conteúdo (ver layout.py).
    """
    img = Image.open(io.BytesIO(data))
    lo, hi = img.convert("L").resize((64, 64)).getextrema()
    return hi - lo < 6


def chapter_dir(base: Path, chapter: Chapter) -> Path:
    return base / f"Ch {chapter.number:07.2f}".replace(".00", "")


def download_chapter(client: SuwayomiClient, chapter: Chapter, base: Path,
                     concurrency: int = 4, delay_s: float = 0.4,
                     on_page=None) -> Path:
    """on_page(feitas, total) é chamado a cada página (para a barra de progresso)."""
    out = chapter_dir(base, chapter)
    if (out / DONE_MARKER).exists():
        return out
    out.mkdir(parents=True, exist_ok=True)

    urls = client.chapter_page_urls(chapter.id)
    if not urls:
        raise RuntimeError(f"Capítulo {chapter.number:g} sem páginas (fonte fora do ar?)")

    done = [0]
    lock = threading.Lock()

    def tick() -> None:
        with lock:
            done[0] += 1
            n = done[0]
        if on_page:
            on_page(n, len(urls))

    def fetch(idx_url: tuple[int, str]) -> None:
        idx, url = idx_url
        if any(out.glob(f"{idx:03d}.*")):
            return tick()
        data, _ = client.download_bytes(url)
        if not is_useless(data):
            data, ext = _normalize_image(data)
            (out / f"{idx:03d}{ext}").write_bytes(data)
        tick()
        time.sleep(delay_s)

    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        list(pool.map(fetch, enumerate(urls, start=1)))

    (out / DONE_MARKER).write_text(str(len(urls)))
    log.info(f"  ✓ Cap. {chapter.number:g} — {len(urls)} páginas")
    return out
