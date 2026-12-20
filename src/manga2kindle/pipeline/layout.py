"""Detecta se a fonte entrega páginas normais ou a página fatiada em faixas.

Páginas normais (MangaDex e a maioria das fontes) → modo mangá do KCC.
Faixas (sites que cortam a página em pedaços, manhwa/webtoon) → modo webtoon do
KCC, que junta as faixas e recorta de novo no tamanho da tela, nos espaços
entre quadros.
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image

IMG_EXT = {".jpg", ".jpeg", ".png", ".webp"}


def is_page_like(w: int, h: int) -> bool:
    r = h / w
    return 1.2 <= r <= 1.9 or 0.55 <= r <= 0.85  # retrato ou página dupla


def detect_strip_layout(chapter_dirs: list[Path], threshold: float = 0.6) -> bool:
    """True quando menos de 60% das imagens têm proporção de página."""
    total = page_like = 0
    for d in chapter_dirs:
        for p in d.iterdir():
            if p.suffix.lower() not in IMG_EXT:
                continue
            with Image.open(p) as im:
                total += 1
                page_like += is_page_like(*im.size)
    return total > 0 and page_like / total < threshold
