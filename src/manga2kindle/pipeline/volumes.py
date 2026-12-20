"""Agrupa capítulos em volumes.

Ordem de preferência na estratégia "auto":
  1. volume_map manual do config.yaml (ex.: {17: "140-148"})
  2. "Vol.X" no nome dos capítulos da fonte
  3. mapa oficial do MangaDex
  4. blocos de N capítulos (chunk_size)
"""
from __future__ import annotations

import re
from collections import OrderedDict
from dataclasses import dataclass, field

from manga2kindle.suwayomi.client import Chapter

VOL_RE = re.compile(r"\b(?:vol(?:ume)?|v)\s*\.?\s*(\d+(?:\.\d+)?)", re.IGNORECASE)


@dataclass
class Volume:
    number: int
    chapters: list[Chapter] = field(default_factory=list)
    complete: bool = False
    source: str = ""

    @property
    def label(self) -> str:
        return f"Vol. {self.number:02d}"

    @property
    def chapter_range(self) -> str:
        if not self.chapters:
            return "-"
        a, b = self.chapters[0].number, self.chapters[-1].number
        return f"{a:g}" if a == b else f"{a:g}–{b:g}"


def parse_volume(name: str) -> int | None:
    m = VOL_RE.search(name or "")
    return int(float(m.group(1))) if m else None


def parse_ranges(spec: str) -> list[tuple[float, float]]:
    """'140-148' | '1,2,3' | '10-12, 12.5' → lista de intervalos fechados."""
    out = []
    for part in str(spec).split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            out.append((float(a), float(b)))
        else:
            out.append((float(part), float(part)))
    return out


def dedupe(chapters: list[Chapter], preferred_scanlator: str | None = None) -> list[Chapter]:
    """Um capítulo por número; prioriza o scan escolhido, senão o primeiro da fonte."""
    best: dict[float, Chapter] = {}
    for ch in chapters:
        if ch.number < 0:
            continue
        cur = best.get(ch.number)
        if cur is None:
            best[ch.number] = ch
        elif preferred_scanlator and ch.scanlator == preferred_scanlator != cur.scanlator:
            best[ch.number] = ch
    return [best[k] for k in sorted(best)]


def group_by_map(chapters: list[Chapter], vmap: dict[int, list[tuple[float, float]]],
                 source: str, chunk_size: int = 9) -> list[Volume]:
    """Capítulos depois do mapa vão para um volume pendente; os de antes do mapa
    são agrupados de trás para frente em blocos de chunk_size (estimativa)."""
    vols: dict[int, Volume] = {v: Volume(v, source=source) for v in sorted(vmap)}
    last = max(vmap) if vmap else 0
    first_vol = min(vmap) if vmap else 1
    first_ch = min((a for ranges in vmap.values() for a, _ in ranges), default=0)
    pending = Volume(last + 1, source=source + " (pendente)")
    before: list[Chapter] = []
    for ch in sorted(chapters, key=lambda c: c.number):
        for v, ranges in vmap.items():
            if any(a <= ch.number <= b for a, b in ranges):
                vols[v].chapters.append(ch)
                break
        else:
            if ch.number > last_chapter(vmap):
                pending.chapters.append(ch)
            elif ch.number < first_ch:
                before.append(ch)
    have = {c.number for c in chapters}
    for v, vol in vols.items():
        # completo = todos os capítulos inteiros do intervalo existem na fonte
        expected = [float(n) for a, b in vmap[v] for n in range(int(a), int(b) + 1)]
        vol.complete = bool(vol.chapters) and all(n in have for n in expected)

    estimated: list[Volume] = []
    vnum = first_vol - 1
    while before:
        take = before[-chunk_size:] if vnum > 1 else before
        before = before[:-len(take)]
        estimated.insert(0, Volume(max(vnum, 1), list(take), complete=True, source="estimado"))
        vnum -= 1
    out = estimated + [v for v in vols.values() if v.chapters]
    if pending.chapters:
        out.append(pending)
    return out


def last_chapter(vmap: dict[int, list[tuple[float, float]]]) -> float:
    return max((b for ranges in vmap.values() for _, b in ranges), default=-1)


def group_into_volumes(chapters: list[Chapter], strategy: str = "auto", chunk_size: int = 10,
                       manual_map: dict[int, str] | None = None,
                       mangadex_map: dict[int, list[float]] | None = None) -> list[Volume]:
    chapters = sorted(chapters, key=lambda c: c.number)
    if not chapters:
        return []

    if strategy in ("auto", "map") and manual_map:
        vmap = {int(k): parse_ranges(v) for k, v in manual_map.items()}
        return group_by_map(chapters, vmap, "config", chunk_size)

    tagged = [parse_volume(c.name) for c in chapters]
    use_tags = strategy == "auto" and sum(t is not None for t in tagged) >= len(chapters) * 0.6
    if use_tags:
        return _group_by_tags(chapters, tagged)

    if strategy in ("auto", "mangadex") and mangadex_map:
        vmap = {v: [(min(c), max(c))] for v, c in mangadex_map.items()}
        return group_by_map(chapters, vmap, "mangadex", chunk_size)

    return _group_by_chunks(chapters, chunk_size)


def _group_by_tags(chapters: list[Chapter], tagged: list[int | None]) -> list[Volume]:
    vols: "OrderedDict[int, Volume]" = OrderedDict()
    last = tagged[0] if tagged[0] is not None else 1
    for ch, vol in zip(chapters, tagged):
        v = vol if vol is not None else last  # sem tag no meio: fica no anterior
        last = v
        vols.setdefault(v, Volume(v, source="nome")).chapters.append(ch)
    out = list(vols.values())
    for i, vol in enumerate(out):
        vol.complete = i < len(out) - 1
    return out


def _group_by_chunks(chapters: list[Chapter], chunk_size: int) -> list[Volume]:
    out: list[Volume] = []
    for i, ch in enumerate(chapters):
        v = i // chunk_size + 1
        if len(out) < v:
            out.append(Volume(v, source=f"blocos de {chunk_size}"))
        out[-1].chapters.append(ch)
    for i, vol in enumerate(out):
        vol.complete = i < len(out) - 1 or len(vol.chapters) >= chunk_size
    return out
