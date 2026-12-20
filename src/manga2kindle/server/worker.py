"""Fila de pedidos em etapas, com cache no HD externo.

  queued ──(2 threads de download)──► downloaded ──(1 thread de conversão)──► done
                    │                                     │
                    └─ "Celular": empacota o CBZ e termina └─ KCC (1 por vez: usa os 4 núcleos) + envio

- Fila justa: em cada etapa, a vez é de quem tem menos pedidos em andamento.
- Cache (M2K_CACHE_DIR, no HD externo):
    raw/<mangá>/s<id-da-fonte>/Ch NNNN/   páginas originais (reaproveitadas por todos)
    kindle/<chave>/*.epub                  EPUB pronto por (capítulos, modelo, ajustes)
    phone/<chave>/*.cbz                    CBZ pronto por capítulos
  Quando passa de M2K_CACHE_GB, sai o que foi usado há mais tempo.
- Cancelar: o pedido para no próximo passo (entre páginas, ou matando o KCC).
"""
from __future__ import annotations

import hashlib
import re
import json
import math
import os
import shutil
import threading
import time
import traceback
import zipfile
from datetime import datetime
from pathlib import Path

from manga2kindle.config import AppConfig, Secrets
from manga2kindle.mangadex import volume_cover
from manga2kindle.pipeline import kcc
from manga2kindle.pipeline.compiler import build_volume_dir, split_by_weight
from manga2kindle.pipeline.downloader import download_chapter
from manga2kindle.pipeline.layout import detect_strip_layout
from manga2kindle.pipeline.sender import send_to_kindle
from manga2kindle.pipeline.upscale import upscale_dir
from manga2kindle.server import kccopts, local
from manga2kindle.server.db import DB
from manga2kindle.suwayomi import SuwayomiClient
from manga2kindle.utils import log, slugify

KEEP_DAYS = 14
IMG = {".jpg", ".jpeg", ".png", ".webp"}
SCREENS = {"KPW6": (1272, 1696), "KPW5": (1236, 1648), "K11": (1072, 1448), "KPW34": (1072, 1448),
           "KO": (1264, 1680), "KCS": (1272, 1696), "KS": (1860, 2480)}
DOWNLOADERS = int(os.environ.get("M2K_DOWNLOADERS", "2"))
CACHE_GB = float(os.environ.get("M2K_CACHE_GB", "250"))


class Stop(Exception):
    """Pedido cancelado."""


class Pipeline:
    def __init__(self, db: DB, cfg: AppConfig, secrets: Secrets):
        self.db, self.cfg, self.secrets = db, cfg, secrets
        self.cache = Path(os.environ.get("M2K_CACHE_DIR", str(cfg.paths.work_dir / "cache")))
        for sub in ("raw", "kindle", "phone"):
            (self.cache / sub).mkdir(parents=True, exist_ok=True)
        self.wake = threading.Event()
        self.chapter_locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self._last_cleanup = 0.0

    def start(self) -> None:
        self.db.reset_running()
        for i in range(DOWNLOADERS):
            threading.Thread(target=self.loop, args=("queued", "downloading", self.download_stage),
                             daemon=True, name=f"m2k-dl{i}").start()
        threading.Thread(target=self.loop, args=("downloaded", "converting", self.convert_stage),
                         daemon=True, name="m2k-convert").start()

    def loop(self, src: str, dst: str, stage) -> None:
        while True:
            self.cleanup()
            job = self.db.claim(src, dst, "Começando")
            if not job:
                self.wake.wait(timeout=5)
                self.wake.clear()
                continue
            try:
                stage(job)
            except Stop:
                log.info(f"Pedido {job['id']} cancelado")
            except Exception as exc:
                log.error(traceback.format_exc())
                if "cloudflare" in str(exc).lower():
                    from manga2kindle.server import sources
                    s = self.db.series(job["series_id"])
                    if s and s.get("source_name"):
                        sources._mark(s["source_name"], False)
                if self.db.status_of(job["id"]) != "cancelled":
                    self.db.update_job(job["id"], status="error", error=friendly(exc), progress=None)
            self.wake.set()   # acorda as outras etapas

    # ---------- utilidades ----------
    def check(self, jid: int) -> None:
        if self.db.status_of(jid) == "cancelled":
            raise Stop()

    def step(self, jid: int, status: str, progress: str | None, pct: float) -> None:
        self.check(jid)
        self.db.update_job(jid, status=status, progress=progress, pct=int(max(0, min(100, pct))))

    def lock_for(self, key: str) -> threading.Lock:
        with self._locks_guard:
            return self.chapter_locks.setdefault(key, threading.Lock())

    def context(self, job: dict) -> dict:
        series = self.db.series(job["series_id"])
        return {"series": series, "user": self.db.user(job["user_id"]),
                "raw": self.cache / "raw" / slugify(series["title"]) / f"s{series['suwayomi_id']}",
                "title": f"{series['title']} {job['label']}",
                "ids": sorted(json.loads(job["chapter_ids"]))}

    def chapter_dirs(self, ctx: dict) -> list[Path]:
        meta = ctx["raw"] / "chapters.json"
        names = json.loads(meta.read_text()) if meta.exists() else {}
        dirs = [ctx["raw"] / names[str(i)] for i in ctx["ids"] if str(i) in names]
        return sorted(dirs, key=lambda d: d.name)

    # ---------- etapa 1: download (até 2 em paralelo) ----------
    def download_stage(self, job: dict) -> None:
        jid, delivery = job["id"], job.get("delivery") or "kindle"
        ctx = self.context(job)
        dl_end = 60 if delivery != "phone" else 90
        ctx["raw"].mkdir(parents=True, exist_ok=True)
        with SuwayomiClient(self.secrets.suwayomi_url, self.secrets.suwayomi_user,
                            self.secrets.suwayomi_password) as client:
            self.step(jid, "downloading", "Buscando a lista de capítulos", 1)
            wanted = set(ctx["ids"])
            chapters = sorted((c for c in client.chapters(ctx["series"]["suwayomi_id"]) if c.id in wanted),
                              key=lambda c: c.number)
            if not chapters:
                raise RuntimeError("Os capítulos sumiram da fonte. Escolha outra fonte no mangá.")
            n, cached = len(chapters), 0
            for i, ch in enumerate(chapters):
                def on_page(done, total, i=i, ch=ch):
                    if done % 3 == 0 or done == total:
                        self.step(jid, "downloading",
                                  f"Baixando cap. {ch.number:g} ({i + 1} de {n}) — página {done}/{total}",
                                  2 + (i + done / max(total, 1)) / n * (dl_end - 2))
                with self.lock_for(f"{ctx['raw']}/{ch.id}"):   # dois pedidos do mesmo capítulo
                    known = self._known(ctx, ch.id)
                    was_cached = bool(known) and (ctx["raw"] / known / ".done").exists()
                    d = download_chapter(client, ch, ctx["raw"],
                                         self.cfg.suwayomi.page_concurrency,
                                         self.cfg.suwayomi.request_delay_s, on_page=on_page)
                    self._remember(ctx, ch.id, d.name)
                cached += was_cached
                touch(d)
                if was_cached:
                    self.step(jid, "downloading", f"Cap. {ch.number:g} já estava salvo no servidor",
                              2 + (i + 1) / n * (dl_end - 2))
        if cached:
            log.info(f"Pedido {jid}: {cached}/{n} capítulos vieram do cache")

        if delivery in ("phone", "both"):
            self.step(jid, "packing", "Preparando o arquivo para o celular", dl_end)
            self.add_file(jid, self.phone_file(ctx))
        if delivery == "phone":
            self.finish(jid, sent=False)
        elif delivery == "pc":
            # MOBI pelo PC: o servidor só junta as páginas (com a capa) num CBZ; o programa
            # m2k_pc.py no PC baixa, converte com KCC + kindlegen e copia para o Kindle.
            self.step(jid, "packing", "Juntando as páginas para o PC", dl_end)
            self.add_file(jid, self.pc_file(ctx, job))
            self.db.update_job(jid, status="waiting_pc", progress="Esperando o PC converter em MOBI",
                               pct=dl_end)
        else:
            self.check(jid)
            self.db.update_job(jid, status="downloaded", progress="Esperando a vez na conversão",
                               pct=dl_end)
            self.wake.set()

    _meta_lock = threading.Lock()

    def _known(self, ctx: dict, cid: int) -> str | None:
        meta = ctx["raw"] / "chapters.json"
        with self._meta_lock:
            names = json.loads(meta.read_text()) if meta.exists() else {}
        return names.get(str(cid))

    def _remember(self, ctx: dict, cid: int, name: str) -> None:
        meta = ctx["raw"] / "chapters.json"
        with self._meta_lock:
            names = json.loads(meta.read_text()) if meta.exists() else {}
            names[str(cid)] = name
            meta.write_text(json.dumps(names))

    def pc_file(self, ctx: dict, job: dict) -> Path:
        cover = self.volume_cover(ctx, job)
        key = hashlib.sha1(f"{ctx['series']['suwayomi_id']}:{ctx['ids']}:{bool(cover)}".encode()).hexdigest()[:16]
        folder = self.cache / "pc" / key
        dest = folder / f"{safe(ctx['title'])}.cbz"
        if not dest.exists():
            folder.mkdir(parents=True, exist_ok=True)
            dirs = self.chapter_dirs(ctx)
            tmp = dest.with_suffix(".part")
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
                if cover:
                    z.writestr("000 Capa/cover.jpg", cover)
                for d in dirs:
                    for img in sorted(x for x in d.iterdir() if x.suffix.lower() in IMG):
                        z.write(img, f"{d.name}/{img.name}")
            tmp.replace(dest)
        touch(folder)
        return dest

    def phone_file(self, ctx: dict) -> Path:
        key = hashlib.sha1(f"{ctx['series']['suwayomi_id']}:{ctx['ids']}".encode()).hexdigest()[:16]
        folder = self.cache / "phone" / key
        dest = folder / f"{safe(ctx['title'])}.cbz"
        if not dest.exists():
            folder.mkdir(parents=True, exist_ok=True)
            make_cbz(self.chapter_dirs(ctx), dest, ctx["series"]["title"], ctx["title"])
        touch(folder)
        return dest

    # ---------- etapa 2: conversão + envio (1 por vez) ----------
    def convert_stage(self, job: dict) -> None:
        jid = job["id"]
        usb = job.get("delivery") == "usb"      # volume inteiro num arquivo (site do Send to Kindle): não divide nem envia
        mobi = job.get("delivery") == "mobi"    # app no PC: MOBI inteiro, copiado para o Kindle pelo cabo
        limit = 10 ** 6 if (usb or mobi) else self.cfg.send.max_attachment_mb
        ctx = self.context(job)
        user = ctx["user"]
        dirs = self.chapter_dirs(ctx)
        model = user["kindle_model"]
        opts = json.loads(user["kcc_opts"]) if user.get("kcc_opts") else None
        # Sempre EPUB no modo KFX do KCC: o Send to Kindle (e-mail ou site) converte para KFX,
        # que fica em tela cheia (sem as margens do firmware 5.19.2+) e tem visualização
        # por quadrinhos. "usb" = volume inteiro num arquivo só, para enviar pelo site da Amazon.
        fmt = "MOBI" if mobi else "KFX"
        extra = kccopts.apply(self.cfg.kcc.extra_args, opts, model)
        if mobi:
            extra = [a for a in extra if a != "--mozjpeg" and not a.startswith("--jpeg-quality")]
            if local.settings().get("hq_zoom", True):
                extra.append("--hq")   # zoom por quadrinhos nítido (o MOBI guarda a imagem maior)
        kcfg = self.cfg.kcc.model_copy(update={
            "profile": model, "manga_mode": bool(user["rtl"]), "format": fmt, "extra_args": extra})
        cover = self.volume_cover(ctx, job)
        key = hashlib.sha1(json.dumps([ctx["series"]["suwayomi_id"], ctx["ids"], model, bool(user["rtl"]),
                                       kcfg.extra_args, limit, fmt, bool(cover)]).encode()
                           ).hexdigest()[:16]
        folder = self.cache / "kindle" / key
        ext = ".mobi" if mobi else ".epub"
        epubs = sorted(folder.glob(f"*{ext}")) if (folder / ".ok").exists() else []
        if epubs:
            self.step(jid, "converting", "Já convertido antes: usando o arquivo pronto", 88)
        else:
            shutil.rmtree(folder, ignore_errors=True)
            folder.mkdir(parents=True)
            strip = detect_strip_layout(dirs)
            if self.cfg.upscale.enabled:
                self.step(jid, "upscaling", "Melhorando a resolução", 61)
                for d in dirs:
                    upscale_dir(d, self.cfg.upscale, strip=strip)
            epubs = self.convert(jid, ctx["title"], dirs, strip, kcfg, folder,
                                 None if mobi else SCREENS.get(model, (1272, 1696)), limit, cover)
            (folder / ".ok").write_text(datetime.now().isoformat())
        touch(folder)
        if mobi:
            self.deliver_mobi(jid, ctx, epubs)
            return
        if usb:
            for f in epubs:
                self.add_file(jid, f)
            self.finish(jid, sent=False)
            return
        already = set(json.loads((self.db.job(jid) or {}).get("files") or "[]"))
        for i, f in enumerate(epubs, 1):
            if str(f) in already:          # já enviado antes de um reinício
                continue
            mb = f.stat().st_size / 1_048_576
            self.step(jid, "sending", f"Enviando ao Kindle ({i} de {len(epubs)}, {mb:.1f} MB)",
                      90 + 10 * (i - 1) / len(epubs))
            send_to_kindle(f, self.secrets, to=user["kindle_email"])
            self.add_file(jid, f)
        self.finish(jid, sent=True)

    def deliver_mobi(self, jid: int, ctx: dict, files: list[Path]) -> None:
        """Guarda o MOBI na pasta escolhida e copia para o Kindle (ou deixa pendente)."""
        st = local.settings()
        dest_dir = Path(st["output_dir"]) / safe(ctx["series"]["title"])
        dest_dir.mkdir(parents=True, exist_ok=True)
        where = []
        for f in files:
            final = dest_dir / f.name
            shutil.copy2(f, final)
            self.add_file(jid, final)
            if not st.get("auto_copy", True):
                where.append(None)
                continue
            self.step(jid, "sending", "Copiando para o Kindle", 95)
            try:
                w = local.copy_to_kindle(final, st["kindle_folder"])
            except Exception as exc:
                log.warning(f"Cópia para o Kindle falhou: {exc}")
                w = None
            if w is None:
                local.add_pending(final, jid)
            where.append(w)
        self.finish(jid, sent=any(where))
        if all(where):
            msg = f"Copiado para o Kindle ({where[0]})"
        elif st.get("auto_copy", True):
            msg = "Vai para o Kindle quando ele for ligado no cabo"
        else:
            msg = f"Salvo em {dest_dir}"
        self.db.update_job(jid, progress=msg)

    def mb_per_page(self, profile: str) -> float:
        f = self.cache / "stats.json"
        try:
            return json.loads(f.read_text()).get(profile, 0.5)
        except Exception:
            return 0.5

    def learn(self, profile: str, mb: float, pages: int) -> None:
        f = self.cache / "stats.json"
        try:
            data = json.loads(f.read_text()) if f.exists() else {}
            old = data.get(profile, mb / max(pages, 1))
            data[profile] = round(0.7 * old + 0.3 * mb / max(pages, 1), 4)
            f.write_text(json.dumps(data))
        except Exception:
            pass

    def volume_cover(self, ctx: dict, job: dict) -> bytes | None:
        """Capa original do volume (MangaDex), só para pedidos de volume ("Vol. 09")."""
        m = re.match(r"Vol\.\s*(\d+)", job.get("label") or "")
        if not m:
            return None
        s = ctx["series"]
        try:
            return volume_cover(s["title"], int(m.group(1)), self.cache / "covers", s.get("anilist_id"))
        except Exception:
            return None

    def convert(self, jid: int, title: str, dirs: list[Path], strip: bool, kcfg, out: Path,
                screen: tuple[int, int], limit: float, cover: bytes | None = None) -> list[Path]:
        """Estima o tamanho antes e já converte em partes (sem converter duas vezes).
        Cada parte fica abaixo do limite do e-mail e termina num fim de capítulo."""
        work = self.cfg.paths.work_dir / "volumes" / f"job{jid}"
        scr = None if strip else screen
        try:
            weights = [sum(1 for f in d.iterdir() if f.suffix.lower() in IMG) for d in dirs]
            pages = sum(weights)
            est = pages * self.mb_per_page(kcfg.profile) * (1.6 if strip else 1.0)
            parts = 1 if len(dirs) == 1 else max(1, math.ceil(est * 1.12 / limit))
            groups = split_by_weight(dirs, weights, parts)
            files: list[Path] = []
            queue = [(g, None) for g in groups]
            n_total = len(queue)
            idx = 0
            while queue:
                g, forced = queue.pop(0)
                idx += 1
                label = title if n_total == 1 else f"{title} ({idx} de {n_total})"
                lo = 62 + 26 * (idx - 1) / n_total
                hi = 62 + 26 * idx / n_total
                part_txt = "" if n_total == 1 else f" — parte {idx} de {n_total}"
                self.step(jid, "converting", f"Preparando as páginas{part_txt}", lo)
                vdir = build_volume_dir(work / f"p{idx}", g, cover=cover, screen=scr)
                n = sum(1 for f in vdir.rglob("*") if f.is_file())
                self.check(jid)
                epub = kcc.convert(vdir, out, kcfg, label, None, strip,
                                   on_tick=self.ticker(jid, kcfg.profile, n, lo, hi, part_txt))
                shutil.rmtree(vdir, ignore_errors=True)
                mb = epub.stat().st_size / 1_048_576
                self.learn(kcfg.profile, mb, n)
                if mb > limit and len(g) > 1:
                    # estimativa errou: refaz a divisão de tudo que falta com a média real
                    epub.unlink()
                    rest = g + [d for grp, _ in queue for d in grp]
                    rw = [sum(1 for f in d.iterdir() if f.suffix.lower() in IMG) for d in rest]
                    real = mb / max(n, 1)
                    k = max(2 if len(g) > 1 else 1, math.ceil(sum(rw) * real * 1.12 / limit))
                    queue = [(grp, True) for grp in split_by_weight(rest, rw, k)]
                    idx -= 1
                    n_total = idx + len(queue)
                    continue
                files.append(epub)
            if len(files) > 1:   # renumera "(i de N)" se o total mudou no caminho
                fixed = []
                for i, f in enumerate(files, 1):
                    new = f.with_name(f"{safe(title)} ({i} de {len(files)}){f.suffix}")
                    if new != f:
                        f.rename(new)
                    fixed.append(new)
                files = fixed
            return files
        except kcc.Cancelled:
            raise Stop()
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def ticker(self, jid: int, profile: str, pages: int, lo: float, hi: float, extra: str = ""):
        """Avança a barra enquanto o KCC roda (estimativa ~1 s por página no i3).
        Devolve True quando o pedido foi cancelado (o KCC é interrompido)."""
        est = max(20.0, pages * 1.0)

        def tick(elapsed: float):
            if self.db.status_of(jid) == "cancelled":
                return True
            m, s = divmod(int(elapsed), 60)
            frac = 1 - math.exp(-elapsed / est)
            self.db.update_job(jid, progress=f"Convertendo para o {profile}{extra} ({pages} páginas, {m}:{s:02d})",
                               pct=int(lo + (hi - lo) * frac))
        return tick

    # ---------- fim ----------
    def add_file(self, jid: int, path: Path) -> None:
        job = self.db.job(jid)
        files = json.loads(job["files"] or "[]")
        if str(path) not in files:
            files.append(str(path))
        self.db.update_job(jid, files=json.dumps(files))

    def finish(self, jid: int, sent: bool) -> None:
        job = self.db.job(jid)
        files = [Path(f) for f in json.loads(job["files"] or "[]")]
        size = sum(f.stat().st_size for f in files if f.exists()) / 1_048_576
        self.db.update_job(jid, status="done", progress=None, pct=100, size_mb=round(size, 1),
                           sent_at=datetime.now().isoformat(timespec="seconds") if sent else None)
        log.info(f"Pedido {jid} concluído ({job.get('delivery')})")

    def cleanup(self) -> None:
        """De hora em hora: limita o cache a CACHE_GB, apagando o que foi usado há mais tempo."""
        if time.time() - self._last_cleanup < 3600:
            return
        self._last_cleanup = time.time()
        try:
            entries = []
            for kind in ("kindle", "phone"):
                entries += [d for d in (self.cache / kind).iterdir() if d.is_dir()]
            for series in (self.cache / "raw").iterdir():
                for src in (series.iterdir() if series.is_dir() else []):
                    entries += [d for d in src.iterdir() if d.is_dir()]
            sized = [(d.stat().st_mtime, dir_size(d), d) for d in entries]
            total = sum(s for _, s, _ in sized)
            cap = CACHE_GB * 1024 ** 3
            for _, s, d in sorted(sized):
                if total <= cap:
                    break
                shutil.rmtree(d, ignore_errors=True)
                total -= s
        except Exception as exc:
            log.warning(f"Limpeza do cache falhou: {exc}")


Worker = Pipeline   # nome usado pelo app


def touch(path: Path) -> None:
    try:
        os.utime(path, None)
    except OSError:
        pass


def dir_size(d: Path) -> int:
    return sum(f.stat().st_size for f in d.rglob("*") if f.is_file())


def safe(name: str) -> str:
    return "".join(c for c in name if c not in '<>:"/\\|?*').strip()


def make_cbz(dirs: list[Path], dest: Path, series: str, label: str) -> Path:
    """CBZ com as páginas originais (sem reprocessar): melhor qualidade para ler no celular."""
    tmp = dest.with_suffix(".part")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
        z.writestr("ComicInfo.xml",
                   f'<?xml version="1.0"?><ComicInfo><Series>{escape_xml(series)}</Series>'
                   f"<Title>{escape_xml(label)}</Title><Manga>YesAndRightToLeft</Manga>"
                   f"<LanguageISO>pt</LanguageISO></ComicInfo>")
        for d in dirs:
            for img in sorted(p for p in d.iterdir() if p.suffix.lower() in IMG):
                z.write(img, f"{d.name}/{img.name}")
    tmp.replace(dest)
    return dest


def escape_xml(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def friendly(exc: Exception) -> str:
    msg = str(exc)
    low = msg.lower()
    if "cloudflare" in low or "cfclearance" in low:
        return ("Essa fonte está bloqueando downloads (proteção Cloudflare). "
                "Abra o mangá, toque em “trocar fonte” e escolha outra.")
    if "authentication" in low or "username and password" in low:
        return "O e-mail de envio recusou o login. Confira o usuário e a senha de app do e-mail."
    if "timed out" in low or "timeout" in low:
        return "A fonte demorou demais para responder. Tente de novo em alguns minutos."
    if "552" in msg or "too large" in low:
        return "Arquivo grande demais para e-mail."
    return msg[:300]
