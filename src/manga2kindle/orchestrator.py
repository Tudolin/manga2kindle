"""Fluxo completo: capítulos → volume → upscale → KCC → (divide se grande) → Kindle."""
from __future__ import annotations

import math
import shutil
from dataclasses import dataclass
from pathlib import Path

from manga2kindle.config import AppConfig, MangaEntry, Secrets
from manga2kindle.pipeline import kcc
from manga2kindle.pipeline.compiler import build_volume_dir, split_evenly
from manga2kindle.mangadex import fetch_volume_map
from manga2kindle.pipeline.downloader import download_chapter
from manga2kindle.pipeline.layout import detect_strip_layout
from manga2kindle.pipeline.sender import send_to_kindle
from manga2kindle.pipeline.upscale import upscale_dir
from manga2kindle.pipeline.volumes import Volume, dedupe, group_into_volumes
from manga2kindle.state import State, chapters_signature
from manga2kindle.suwayomi import SuwayomiClient
from manga2kindle.utils import log, slugify


@dataclass
class VolumeResult:
    volume: int
    files: list[Path]
    sent: bool


class Pipeline:
    def __init__(self, cfg: AppConfig, secrets: Secrets):
        self.cfg = cfg
        self.secrets = secrets
        self.client = SuwayomiClient(secrets.suwayomi_url, secrets.suwayomi_user,
                                     secrets.suwayomi_password)
        self.state = State(cfg.paths.state_db)

    # ---------- planejamento ----------
    def plan(self, entry: MangaEntry) -> list[Volume]:
        chapters = dedupe(self.client.chapters(entry.manga_id), entry.scanlator)
        strategy = entry.volume_strategy or self.cfg.volumes.strategy
        md_map = None
        if strategy in ("auto", "mangadex") and not entry.volume_map:
            md_map = fetch_volume_map(entry.title, self.cfg.paths.work_dir / "_cache",
                                      entry.mangadex_id)
        return group_into_volumes(
            chapters,
            strategy=strategy,
            chunk_size=entry.chunk_size or self.cfg.volumes.chunk_size,
            manual_map=entry.volume_map,
            mangadex_map=md_map,
        )

    # ---------- um volume ----------
    def build_volume(self, entry: MangaEntry, vol: Volume, send: bool = True,
                     force: bool = False) -> VolumeResult:
        sig = chapters_signature([c.id for c in vol.chapters])
        if not force and self.state.was_sent(entry.manga_id, vol.number, sig):
            log.info(f"{entry.title} {vol.label}: já enviado, pulando")
            return VolumeResult(vol.number, [], False)

        manga = self.client.manga(entry.manga_id)
        slug = slugify(entry.title or manga.title)
        base = self.cfg.paths.work_dir / slug
        log.info(f"[bold]{entry.title} {vol.label}[/] — caps {vol.chapter_range} "
                 f"({len(vol.chapters)} capítulos)", extra={"markup": True})

        # 1) download (cacheado por capítulo)
        chapter_dirs = [
            download_chapter(self.client, ch, base / "chapters",
                             self.cfg.suwayomi.page_concurrency,
                             self.cfg.suwayomi.request_delay_s)
            for ch in vol.chapters
        ]

        # 2) layout: páginas normais ou página fatiada em faixas?
        strip = entry.webtoon if isinstance(entry.webtoon, bool) else detect_strip_layout(chapter_dirs)
        if strip:
            log.info("  ≡ Páginas em faixas detectadas: usando modo webtoon do KCC")

        # 3) upscale por capítulo (cacheado)
        for d in chapter_dirs:
            upscale_dir(d, self.cfg.upscale, strip=strip)

        # 4) KCC no volume inteiro
        title = f"{entry.title} {vol.label}"
        files = self._convert(base, title, manga.author, chapter_dirs, strip)

        # 3) envio
        sent = False
        if send and self.cfg.send.enabled:
            for f in files:
                send_to_kindle(f, self.secrets)
            sent = True
        for part, f in enumerate(files, start=1):
            self.state.record(entry.manga_id, vol.number, part, sig, f, sent)
        return VolumeResult(vol.number, files, sent)

    def _convert(self, base: Path, title: str, author: str | None,
                 chapter_dirs: list[Path], webtoon: bool) -> list[Path]:
        out_dir = self.cfg.paths.output_dir / slugify(title.rsplit(" Vol.", 1)[0])
        limit = self.cfg.send.max_attachment_mb

        vdir = build_volume_dir(base / "volumes" / slugify(title), chapter_dirs)
        epub = kcc.convert(vdir, out_dir, self.cfg.kcc, title, author, webtoon)
        shutil.rmtree(vdir, ignore_errors=True)
        size = epub.stat().st_size / 1_048_576
        if size <= limit or len(chapter_dirs) == 1:
            return [epub]

        # Grande demais para e-mail: divide em partes nos limites de capítulo
        parts = math.ceil(size / limit * 1.1)
        log.info(f"  ✂ {size:.0f} MB > {limit:.0f} MB — dividindo em {parts} partes")
        epub.unlink()
        files = []
        groups = split_evenly(chapter_dirs, parts)
        for i, group in enumerate(groups, start=1):
            ptitle = f"{title} ({i} de {len(groups)})"
            pdir = build_volume_dir(base / "volumes" / slugify(ptitle), group)
            files.append(kcc.convert(pdir, out_dir, self.cfg.kcc, ptitle, author, webtoon))
            shutil.rmtree(pdir, ignore_errors=True)
        too_big = [f.name for f in files if f.stat().st_size / 1_048_576 > limit]
        if too_big:
            log.warning(f"Ainda acima do limite: {too_big}. Reduza chunk_size ou o modelo de upscale.")
        return files

    # ---------- modo automático ----------
    def run_once(self, send: bool = True) -> list[VolumeResult]:
        results = []
        for entry in self.cfg.mangas:
            try:
                for vol in self.plan(entry):
                    if vol.number < entry.start_volume:
                        continue
                    if self.cfg.volumes.only_complete and not vol.complete:
                        log.info(f"{entry.title} {vol.label}: ainda incompleto, aguardando")
                        continue
                    results.append(self.build_volume(entry, vol, send=send))
            except Exception as exc:  # um mangá com problema não trava os outros
                log.exception(f"Falha em {entry.title}: {exc}")
        return results
