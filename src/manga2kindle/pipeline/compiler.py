"""Monta a pasta do volume no formato que o KCC entende.

<Volume>/
  000 Capa/cover.jpg
  Ch 0001/001.jpg ...      <- cada subpasta vira um item do sumário no Kindle
  Ch 0002/...
"""
from __future__ import annotations

import math
import shutil
from pathlib import Path


IMG = {".jpg", ".jpeg", ".png", ".webp"}


def _shrink(job: tuple[str, str, int, int]) -> None:
    """Reduz a página para ~1,25× a tela (sobra para o corte de margens do KCC).
    Páginas gigantes (ex.: 1920×2756) deixam o KCC 2-3× mais lento sem ganho visível."""
    src, dst, tw, th = job
    from PIL import Image
    with Image.open(src) as im:
        w, h = im.size
        page_w = w / 2 if w > h else w          # página dupla: o KCC divide ao meio
        scale = min(tw * 1.25 / page_w, th * 1.25 / h)
        gray = im.mode in ("L", "LA", "1") or _looks_gray(im)
        if scale >= 1:
            if Path(src).suffix.lower() in (".jpg", ".jpeg") and not gray:
                shutil.copy2(src, dst)
                return
            im = im.convert("L" if gray else "RGB")
        else:
            im.draft("RGB", (int(w * scale), int(h * scale)))
            im = im.convert("L" if gray else "RGB").resize(
                (max(1, round(w * scale)), max(1, round(h * scale))), Image.Resampling.LANCZOS)
        im.save(Path(dst).with_suffix(".jpg"), "JPEG", quality=93)


def _looks_gray(im) -> bool:
    small = im.convert("RGB").resize((48, 48))
    return all(max(px) - min(px) <= 10 for px in small.getdata())


def build_volume_dir(dest: Path, chapter_dirs: list[Path], cover: bytes | None = None,
                     screen: tuple[int, int] | None = None, workers: int = 3) -> Path:
    """Copia os capítulos para uma pasta de volume. Com `screen=(w, h)` reduz as páginas
    grandes em paralelo (processos) antes do KCC."""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    if cover:
        (dest / "000 Capa").mkdir()
        (dest / "000 Capa" / "cover.jpg").write_bytes(cover)
    jobs = []
    for cdir in chapter_dirs:
        target = dest / cdir.name
        target.mkdir()
        for img in sorted(cdir.iterdir()):
            if not img.is_file() or img.name.startswith(".") or img.suffix.lower() not in IMG:
                continue
            if screen:
                jobs.append((str(img), str(target / img.name), screen[0], screen[1]))
            else:
                shutil.copy2(img, target / img.name)
    if jobs:
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor(max_workers=workers) as pool:
            list(pool.map(_shrink, jobs, chunksize=4))
    return dest


def dir_size_mb(path: Path) -> float:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) / 1_048_576


def split_evenly(items: list, parts: int) -> list[list]:
    """Divide mantendo a ordem, em `parts` blocos de tamanho parecido."""
    parts = max(1, min(parts, len(items)))
    size = math.ceil(len(items) / parts)
    return [items[i:i + size] for i in range(0, len(items), size)]


def split_by_weight(items: list, weights: list[float], parts: int) -> list[list]:
    """Divide em `parts` blocos consecutivos com peso (nº de páginas) parecido:
    cada corte vai no fim de item mais próximo de k/parts do total."""
    parts = max(1, min(parts, len(items)))
    if parts == 1:
        return [list(items)]
    total = sum(weights)
    cum, acc = [], 0.0
    for w in weights:
        acc += w
        cum.append(acc)
    cuts, last = [], -1
    for k in range(1, parts):
        target = total * k / parts
        lo = last + 1
        hi = len(items) - (parts - k) - 1          # deixa ao menos 1 item por bloco restante
        best = min(range(lo, hi + 1), key=lambda i: abs(cum[i] - target))
        cuts.append(best)
        last = best
    groups, start = [], 0
    for c in cuts:
        groups.append(items[start:c + 1])
        start = c + 1
    groups.append(items[start:])
    return groups
