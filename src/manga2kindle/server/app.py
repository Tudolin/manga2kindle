"""API + app web do manga2kindle (servidor caseiro ou app do PC com M2K_LOCAL=1).

uvicorn manga2kindle.server.app:app --host 0.0.0.0 --port 8300
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta
import os
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, field_validator

from manga2kindle.config import Secrets, load_config
from manga2kindle.mangadex import fetch_volume_map
from manga2kindle.pipeline.volumes import dedupe, group_into_volumes
from manga2kindle.server import anilist
from manga2kindle.server.db import DB, KINDLE_MODELS
from manga2kindle.server import kccopts, sources
from manga2kindle.server import langs as L
from manga2kindle.server.prefetch import Prefetcher
from manga2kindle.server import gutenberg, integrations, local, preview, sourcesadmin
from manga2kindle.server.bookworker import ALLOWED, BookWorker
from manga2kindle.server.worker import KEEP_DAYS, Worker
from manga2kindle.suwayomi import SuwayomiClient
from manga2kindle.utils import log

STATIC = Path(__file__).parent / "static"
CFG = load_config(Path(os.environ.get("M2K_CONFIG", "config.yaml")))
SECRETS = Secrets()
DBI = DB(CFG.paths.state_db.with_name("server.sqlite"))
LANGS = [x.strip() for x in os.environ.get("M2K_SOURCE_LANGS", "pt-BR,en,all").split(",")]
LOCAL = local.LOCAL


def source_langs() -> list[str]:
    return local.settings()["source_langs"] if LOCAL else LANGS


def _apply_local_smtp() -> None:
    """No app do PC, o e-mail para o Send to Kindle (opcional) vem das Opções."""
    sm = local.settings()["smtp"]
    for k, attr in (("host", "smtp_host"), ("port", "smtp_port"), ("user", "smtp_user"),
                    ("password", "smtp_password"), ("from", "smtp_from")):
        if sm.get(k) not in (None, ""):
            setattr(SECRETS, attr, sm[k])
WORKER = Worker(DBI, CFG, SECRETS)
PREFETCH = Prefetcher(DBI, SECRETS, LANGS)
CATALOG = gutenberg.Catalog(WORKER.cache / "gutenberg.sqlite")
BOOKS = BookWorker(DBI, CFG, SECRETS, WORKER.cache, CATALOG)
UPLOAD_MAX_MB = 200


@asynccontextmanager
async def lifespan(_: FastAPI):
    if LOCAL:
        _apply_local_smtp()
        local.ensure_kindlegen_on_path()

        def copied(jid, where):
            if jid:
                DBI.update_job(jid, progress=f"Copiado para o Kindle ({where})",
                               sent_at=datetime.now().isoformat(timespec="seconds"))
        local.start_pending_watcher(copied)
        threading.Thread(target=_auto_setup, daemon=True, name="m2k-setup").start()
    WORKER.start()
    BOOKS.start()
    if (local.settings()["prefetch"] if LOCAL else os.environ.get("M2K_PREFETCH", "1") == "1"):
        PREFETCH.start()
    yield


app = FastAPI(title="manga2kindle", lifespan=lifespan)


def client() -> SuwayomiClient:
    return SuwayomiClient(SECRETS.suwayomi_url, SECRETS.suwayomi_user, SECRETS.suwayomi_password)


# ---------------- perfil ----------------
class ProfileIn(BaseModel):
    name: str
    kindle_email: str
    kindle_model: str = "KPW6"
    rtl: bool = True
    kcc_opts: dict | None = None
    langs: list[str] | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = v.strip()
        if not 1 <= len(v) <= 40:
            raise ValueError("Nome deve ter de 1 a 40 caracteres")
        return v

    @field_validator("kindle_email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = v.strip().lower()
        if LOCAL and not v:   # no PC o e-mail do Kindle é opcional (o padrão é o cabo)
            return v
        if not re.fullmatch(r"[^@\s]+@(kindle\.com|free\.kindle\.com)", v):
            raise ValueError("Use o e-mail do Kindle (termina em @kindle.com)")
        return v

    @field_validator("kindle_model")
    @classmethod
    def _model(cls, v: str) -> str:
        if v not in KINDLE_MODELS:
            raise ValueError("Modelo de Kindle desconhecido")
        return v


def current_user(x_token: str = Header(default="")) -> dict:
    if LOCAL:   # app no PC: uma pessoa só, sem login
        return DBI.local_user()
    u = DBI.user_by_token(x_token) if x_token else None
    if not u:
        raise HTTPException(401, "Perfil não encontrado. Configure de novo.")
    return u


def public_user(u: dict) -> dict:
    opts = json.loads(u["kcc_opts"]) if u.get("kcc_opts") else None
    return ({k: u[k] for k in ("id", "name", "kindle_email", "kindle_model")}
            | {"rtl": bool(u["rtl"]), "kcc_opts": kccopts.normalize(opts), "langs": user_langs(u)})


def user_langs(u: dict) -> list[str]:
    try:
        v = json.loads(u.get("langs") or "null")
    except ValueError:
        v = None
    v = [L.norm(x) for x in (v or []) if x]
    return v or list(L.DEFAULT_PREFS)


@app.get("/api/config")
def config():
    return {"models": KINDLE_MODELS, "sender": SECRETS.smtp_from or SECRETS.smtp_user,
            "books_enabled": True, "local": LOCAL, "langs": L.CHOICES, "kcc_defaults": kccopts.DEFAULTS, "kcc_choices": kccopts.CHOICES,
            "keep_days": KEEP_DAYS}


@app.post("/api/users")
def create_user(p: ProfileIn):
    u = DBI.create_user(p.name, p.kindle_email, p.kindle_model, p.rtl)
    if p.kcc_opts or p.langs:
        u = DBI.update_user(u["id"], kcc_opts=kccopts.normalize(p.kcc_opts) if p.kcc_opts else None,
                            langs=[L.norm(x) for x in p.langs] if p.langs else None)
    return {"token": u["token"], "user": public_user(u)}


@app.get("/api/me")
def me(u: dict = Depends(current_user)):
    return public_user(u)


@app.put("/api/me")
def update_me(p: ProfileIn, u: dict = Depends(current_user)):
    return public_user(DBI.update_user(u["id"], name=p.name, kindle_email=p.kindle_email,
                                       kindle_model=p.kindle_model, rtl=int(p.rtl),
                                       kcc_opts=kccopts.normalize(p.kcc_opts) if p.kcc_opts else None,
                                       langs=[L.norm(x) for x in p.langs] if p.langs else None))


# ---------------- catálogo ----------------
def _flag(items: list[dict]) -> list[dict]:
    lib = {s["anilist_id"] for s in DBI.library()}
    return [i | {"in_library": i["id"] in lib} for i in items]


@app.get("/api/home")
def home(u: dict = Depends(current_user)):
    lib = [{"id": s["anilist_id"], "title": s["title"], "cover": s["cover"], "color": s["color"],
            "status": s["status"], "source_name": s["source_name"], "in_library": True}
           for s in DBI.library()]
    try:
        trend, pop = anilist.trending(), anilist.popular()
    except Exception as exc:
        log.warning(f"AniList indisponível: {exc}")
        trend, pop = [], []
    favs = [_shelf_item(u["id"], f, lib) for f in DBI.favorites(u["id"], "manga") if f["ref"].isdigit()]
    # quem leu algo recentemente vem primeiro
    favs.sort(key=lambda x: x.pop("_at") or "", reverse=True)
    return {"favorites": favs, "library": lib, "trending": _flag(trend), "popular": _flag(pop)}


def _shelf_item(uid: int, f: dict, lib: list[dict]) -> dict:
    aid = int(f["ref"])
    s = DBI.series_by_anilist(aid)
    r = DBI.read_summary(uid).get(s["id"]) if s else None
    total = s.get("chapter_count") if s else None
    read_n, last = (r["n"], r["last"]) if r else (0, None)
    if not read_n and f.get("progress"):  # sem marcações aqui: usa o MyAnimeList
        read_n, last = int(f["progress"]), f["progress"]
    if read_n and total:
        note = "Tudo lido" if read_n >= total else f"{read_n} de {total} lidos"
    elif read_n:
        note = f"{read_n} capítulos lidos"
    else:
        note = f["note"] or "Não começou"
    return {"id": aid, "title": f["title"], "cover": f["cover"], "note": note,
            "read": read_n, "total": total, "last": last,
            "in_library": any(x["id"] == aid for x in lib), "_at": r["at"] if r else f["created_at"]}


@app.get("/api/search")
def search(q: str, _: dict = Depends(current_user)):
    return _flag(anilist.search(q)) if q.strip() else []


@app.get("/api/manga/{aid}")
def manga(aid: int, u: dict = Depends(current_user)):
    info = anilist.get(aid)
    s = DBI.series_by_anilist(aid)
    fav = next((f for f in DBI.favorites(u["id"], "manga") if f["ref"] == str(aid)), None)
    return info | {"favorite": bool(fav), "fav_note": fav["note"] if fav else None,
                   "progress": fav["progress"] if fav else None,
                   "linked": bool(s and s["suwayomi_id"]),
                   "lang": (s.get("lang") if s else None),
                   "lang_name": L.name(s.get("lang")) if s and s.get("lang") else None,
                   "source_name": s["source_name"] if s else None,
                   "volume_map": s["volume_map"] if s else None}


@app.get("/api/manga/{aid}/sources")
def find_sources(aid: int, fresh: bool = False, lang: str = "mine", u: dict = Depends(current_user)):
    """Procura o mangá nas fontes instaladas (extensões do Mihon) em paralelo.
    Cada fonte vem com o idioma dos capítulos; fontes "ALL" aparecem uma vez por idioma.
    lang: "mine" (idiomas do perfil), "all" (todos) ou um código (pt-br, en...).
    Guarda o resultado por 30 min (a busca consulta todas as fontes e é lenta)."""
    prefs = user_langs(u)
    key = (aid, tuple(prefs))
    hit = _sources_cache.get(key)
    if hit and not fresh and time.time() - hit[0] < 1800:
        res = hit[1]
    else:
        res = sources.search_sources(SECRETS, anilist.get(aid), source_langs(), prefs)
        _sources_cache[key] = (time.time(), res)
    if lang == "all":
        return res
    want = prefs if lang == "mine" else [L.norm(lang)]
    # sem detalhes de idioma (não exatos / sem capítulos lidos) ficam se a fonte for de um idioma aceito
    return [r for r in res if (r.get("lang") in want)]


_sources_cache: dict[tuple, tuple[float, list]] = {}


class LinkIn(BaseModel):
    manga_id: int
    source_name: str
    lang: str | None = None


@app.post("/api/manga/{aid}/link")
def link(aid: int, body: LinkIn, _: dict = Depends(current_user)):
    s = DBI.upsert_series(anilist.get(aid))
    try:
        sources.verify(SECRETS, body.manga_id, body.source_name, L.norm(body.lang))
    except sources.SourceError as exc:
        raise HTTPException(409, str(exc))
    DBI.link_series(s["id"], body.manga_id, body.source_name,
                    L.norm(body.lang) or L.from_source_name(body.source_name))
    _chapter_cache.pop(body.manga_id, None)
    return {"ok": True}


_chapter_cache: dict[int, tuple[float, list]] = {}


def _chapters(suwayomi_id: int):
    hit = _chapter_cache.get(suwayomi_id)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    with client() as c:
        chs = c.chapters(suwayomi_id)
    _chapter_cache[suwayomi_id] = (time.time(), chs)
    return chs


@app.get("/api/manga/{aid}/volumes")
def volumes(aid: int, u: dict = Depends(current_user)):
    s = DBI.series_by_anilist(aid)
    if not s or not s["suwayomi_id"]:
        raise HTTPException(409, "Escolha uma fonte primeiro")
    info = anilist.get(aid)
    raw = _chapters(s["suwayomi_id"])
    src_lang = "all" if "(ALL)" in (s["source_name"] or "").upper() else L.from_source_name(s["source_name"])
    if s.get("lang"):
        raw = [c for c in raw if L.chapter_lang(c.scanlator, src_lang) == s["lang"]]
    chs = dedupe(raw, s["scanlator"])
    md = None if s["volume_map"] else fetch_volume_map(info["romaji"] or info["title"], anilist_id=aid, cache_dir=
                                                       CFG.paths.work_dir / "_cache")
    chunk = CFG.volumes.chunk_size
    if info.get("volumes") and info.get("chapters"):
        chunk = max(1, round(info["chapters"] / info["volumes"]))
    vols = group_into_volumes(chs, "auto", chunk, manual_map=s["volume_map"], mangadex_map=md)
    DBI.set_chapter_count(s["id"], len(chs))
    read = DBI.reads(u["id"], s["id"])
    got = _delivered_numbers(u["id"], s["id"], chs)
    return {
        "volumes": [{"number": v.number, "label": v.label, "range": v.chapter_range,
                     "count": len(v.chapters), "complete": v.complete, "source": v.source,
                     "chapter_ids": [c.id for c in v.chapters],
                     "numbers": [c.number for c in v.chapters],
                     "read": sum(1 for c in v.chapters if c.number in read),
                     "downloaded": bool(v.chapters) and all(c.number in got for c in v.chapters)}
                    for v in vols],
        "chapters": [{"id": c.id, "number": c.number, "name": c.name} for c in chs],
        "read": sorted(read), "downloaded": sorted(got),
        "lang": s.get("lang"), "lang_name": L.name(s.get("lang")) if s.get("lang") else None,
    }


def _delivered_numbers(uid: int, sid: int, chs) -> set[float]:
    """Capítulos que a pessoa já recebeu (pedidos prontos), pelo número do capítulo."""
    by_id = {c.id: c.number for c in chs}
    out: set[float] = set()
    for j in DBI.delivered(uid, sid):
        if j["chapter_nums"]:
            out.update(float(n) for n in json.loads(j["chapter_nums"]))
        else:  # pedidos antigos: só dá para saber se a fonte é a mesma
            out.update(by_id[i] for i in json.loads(j["chapter_ids"]) if i in by_id)
    return out


class ReadIn(BaseModel):
    numbers: list[float]
    read: bool = True


@app.post("/api/manga/{aid}/read")
def mark_read(aid: int, body: ReadIn, u: dict = Depends(current_user)):
    """Marca (ou desmarca) capítulos como lidos para esta pessoa."""
    s = DBI.series_by_anilist(aid)
    if not s:
        s = DBI.upsert_series(anilist.get(aid))
    DBI.set_read(u["id"], s["id"], body.numbers[:2000], body.read)
    return {"read": sorted(DBI.reads(u["id"], s["id"]))}


class VolumeMapIn(BaseModel):
    map: dict[int, str] | None


@app.put("/api/manga/{aid}/volume-map")
def set_map(aid: int, body: VolumeMapIn, _: dict = Depends(current_user)):
    s = DBI.series_by_anilist(aid)
    if not s:
        raise HTTPException(404)
    DBI.set_volume_map(s["id"], body.map)
    return {"ok": True}


# ---------------- pedidos ----------------
class RequestIn(BaseModel):
    anilist_id: int
    volumes: list[int] = []
    chapter_ids: list[int] = []
    label: str | None = None
    delivery: str = "kindle"   # kindle | phone | both


@app.post("/api/requests")
def create_request(body: RequestIn, u: dict = Depends(current_user)):
    s = DBI.series_by_anilist(body.anilist_id)
    if not s or not s["suwayomi_id"]:
        raise HTTPException(409, "Escolha uma fonte primeiro")
    if body.delivery not in ("kindle", "phone", "both", "usb", "pc", "mobi"):
        raise HTTPException(400, "Destino inválido")
    ids = []
    if body.volumes:
        plan = {v["number"]: v for v in volumes(body.anilist_id, u)["volumes"]}
        for n in body.volumes:
            if n in plan:
                ids.append(DBI.create_job(u["id"], s["id"], plan[n]["label"], plan[n]["chapter_ids"],
                                          body.delivery, plan[n]["numbers"]))
    if body.chapter_ids:
        label = body.label or "Capítulos"
        nums = None
        try:
            by_id = {c["id"]: c["number"] for c in volumes(body.anilist_id, u)["chapters"]}
            nums = [by_id[i] for i in body.chapter_ids if i in by_id]
        except Exception:
            pass
        ids.append(DBI.create_job(u["id"], s["id"], label, body.chapter_ids, body.delivery, nums))
    if not ids:
        raise HTTPException(400, "Nada selecionado")
    WORKER.wake.set()
    return {"jobs": ids}


def _job_files(j: dict) -> list[Path]:
    out = []
    for f in json.loads(j.get("files") or "[]"):
        p = Path(f)
        if not p.is_absolute():   # pedidos antigos: só o nome do arquivo
            p = CFG.paths.output_dir / f"job{j['id']}" / f
        out.append(p)
    return out


@app.get("/api/requests")
def my_requests(u: dict = Depends(current_user)):
    out = []
    queued = [r["id"] for r in DBI.q("SELECT id FROM jobs WHERE status='queued' ORDER BY id")]
    for j in DBI.jobs_for(u["id"]):
        paths = _job_files(j)
        j["files"] = [{"index": i, "name": p.name, "kind": {".cbz": "cbz", ".pdf": "pdf", ".mobi": "mobi", ".azw3": "mobi"}.get(p.suffix, "epub")}
                      for i, p in enumerate(paths) if p.exists()]
        j["ahead"] = queued.index(j["id"]) if j["id"] in queued else None
        j["kind"] = "manga"
        j["lang_name"] = L.name(j.get("lang")) if j.get("lang") else None
        out.append(j)
    for j in DBI.book_jobs_for(u["id"]):
        paths = _book_job_files(j)
        j.pop("files", None)
        j["files"] = [{"index": i, "name": p.name, "kind": p.suffix.lstrip(".").lower()}
                      for i, p in enumerate(paths) if p.exists()]
        j["kind"] = "book"
        j["label"] = j.pop("author") or "Livro"
        j["ahead"] = None
        out.append(j)
    out.sort(key=lambda j: j["created_at"], reverse=True)
    return out


@app.get("/api/requests/{jid}/files/{idx}")
def download_file(jid: int, idx: int, t: str = ""):
    """Link de download (token na URL porque o navegador baixa sem cabeçalhos)."""
    u = DBI.user_by_token(t)
    job = DBI.job(jid)
    if not u or not job or job["user_id"] != u["id"]:
        raise HTTPException(404, "Arquivo não encontrado")
    paths = _job_files(job)
    if not 0 <= idx < len(paths):
        raise HTTPException(404, "Arquivo não encontrado")
    path = paths[idx]
    if not path.exists():
        raise HTTPException(410, "O arquivo saiu do cache do servidor. Peça de novo.")
    mime = {".cbz": "application/vnd.comicbook+zip", ".pdf": "application/pdf",
            ".mobi": "application/x-mobipocket-ebook", ".azw3": "application/vnd.amazon.ebook"
            }.get(path.suffix, "application/epub+zip")
    return FileResponse(path, media_type=mime, filename=path.name)


# ---------------- MOBI pelo PC (programa m2k_pc.py) ----------------
@app.get("/api/pc/jobs")
def pc_jobs(u: dict = Depends(current_user)):
    """Volumes esperando conversão em MOBI no PC desta pessoa (inclui os que travaram)."""
    out = []
    for j in DBI.q("SELECT j.*, s.title AS series_title FROM jobs j JOIN series s ON s.id=j.series_id"
                   " WHERE j.user_id=? AND j.delivery='pc' AND (j.status='waiting_pc' OR"
                   " (j.status='pc_converting' AND j.updated_at < ?)) ORDER BY j.id",
                   (u["id"], (datetime.now() - timedelta(minutes=40)).isoformat(timespec="seconds"))):
        opts = json.loads(u["kcc_opts"]) if u.get("kcc_opts") else None
        args = kccopts.apply(CFG.kcc.extra_args, opts, u["kindle_model"])
        args = [a for a in args if not a.startswith("--jpeg-quality") and a != "--mozjpeg"]
        out.append({"id": j["id"], "title": f"{j['series_title']} {j['label']}",
                    "file": f"/api/requests/{j['id']}/files/0",
                    "profile": u["kindle_model"], "manga": bool(u["rtl"]),
                    "kcc_args": args + ["--hq"], "language": CFG.kcc.language})
    return out


class PcDoneIn(BaseModel):
    ok: bool = True
    size_mb: float | None = None
    where: str | None = None
    error: str | None = None


@app.post("/api/pc/jobs/{jid}/claim")
def pc_claim(jid: int, u: dict = Depends(current_user)):
    job = DBI.job(jid)
    if not job or job["user_id"] != u["id"] or job["delivery"] != "pc":
        raise HTTPException(404, "Pedido não encontrado")
    DBI.update_job(jid, status="pc_converting", progress="Convertendo em MOBI no PC", pct=70)
    return {"ok": True}


@app.post("/api/pc/jobs/{jid}/upload")
async def pc_upload(jid: int, file: UploadFile = File(...), u: dict = Depends(current_user)):
    """O PC devolve o MOBI pronto: fica disponível para baixar em Pedidos."""
    job = DBI.job(jid)
    if not job or job["user_id"] != u["id"] or job["delivery"] != "pc":
        raise HTTPException(404, "Pedido não encontrado")
    name = Path(file.filename or f"job{jid}.mobi").name
    if Path(name).suffix.lower() not in (".mobi", ".azw3"):
        raise HTTPException(400, "Só MOBI/AZW3")
    folder = Path(os.environ.get("M2K_CACHE_DIR", "/cache")) / "mobi" / f"job{jid}"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / name
    with open(dest, "wb") as out:
        while chunk := await file.read(1024 * 1024):
            out.write(chunk)
    files = [f for f in json.loads(job["files"] or "[]") if not f.endswith((".mobi", ".azw3"))]
    files.append(str(dest))
    DBI.update_job(jid, files=json.dumps(files))
    return {"ok": True, "size_mb": round(dest.stat().st_size / 1048576, 1)}


@app.post("/api/pc/jobs/{jid}/done")
def pc_done(jid: int, body: PcDoneIn, u: dict = Depends(current_user)):
    job = DBI.job(jid)
    if not job or job["user_id"] != u["id"] or job["delivery"] != "pc":
        raise HTTPException(404, "Pedido não encontrado")
    if body.ok:
        DBI.update_job(jid, status="done", pct=100, size_mb=body.size_mb, progress=body.where,
                       sent_at=datetime.now().isoformat(timespec="seconds"))
    else:
        DBI.update_job(jid, status="error", error=(body.error or "Falhou no PC")[:500], progress=None)
    return {"ok": True}


@app.post("/api/requests/{jid}/full")
def full_file(jid: int, u: dict = Depends(current_user)):
    """Pede o volume inteiro num arquivo só (para enviar pelo site do Send to Kindle, que aceita arquivos grandes)."""
    job = DBI.job(jid)
    if not job or job["user_id"] != u["id"]:
        raise HTTPException(404, "Pedido não encontrado")
    new = DBI.create_job(u["id"], job["series_id"], job["label"], json.loads(job["chapter_ids"]), "usb",
                         json.loads(job["chapter_nums"]) if job.get("chapter_nums") else None)
    WORKER.wake.set()
    return {"jobs": [new]}


@app.post("/api/requests/{jid}/cancel")
def cancel(jid: int, u: dict = Depends(current_user)):
    if not DBI.cancel(jid, u["id"]):
        raise HTTPException(409, "Esse pedido já terminou.")
    return {"ok": True}


@app.post("/api/requests/{jid}/retry")
def retry(jid: int, u: dict = Depends(current_user)):
    DBI.x("UPDATE jobs SET status='queued', error=NULL, pct=0, files=NULL WHERE id=? AND user_id=? "
          "AND status IN ('error','cancelled')",
          (jid, u["id"]))
    WORKER.wake.set()
    return {"ok": True}


@app.get("/api/thumb/{manga_id}")
def thumb(manga_id: int):
    """Capa vinda do Suwayomi (o celular não enxerga o endereço interno dele)."""
    import httpx
    from fastapi.responses import Response
    try:
        r = httpx.get(f"{SECRETS.suwayomi_url}/api/v1/manga/{manga_id}/thumbnail", timeout=30,
                      auth=(SECRETS.suwayomi_user, SECRETS.suwayomi_password)
                      if SECRETS.suwayomi_user else None)
        r.raise_for_status()
    except Exception:
        raise HTTPException(404)
    return Response(r.content, media_type=r.headers.get("content-type", "image/jpeg"),
                    headers={"Cache-Control": "public, max-age=604800"})


# ---------------- livros ----------------
def _book_view(b: dict, uid: int) -> dict:
    """Linha de `books` (upload) ou cartão do catálogo → formato do app."""
    if b.get("kind") == "book":           # cartão do Gutenberg
        return b | {"favorite": DBI.is_favorite(uid, "book", b["id"])}
    return {"kind": "book", "source": "upload", "id": f"u{b['id']}", "title": b["title"],
            "author": b.get("author"), "cover": b.get("cover"), "lang": b.get("lang"),
            "format": Path(b["file"]).suffix.lstrip(".").upper() if b.get("file") else None,
            "favorite": DBI.is_favorite(uid, "book", f"u{b['id']}")}


@app.get("/api/books/home")
def books_home(u: dict = Depends(current_user)):
    favs = [{"kind": "book", "id": f["ref"], "title": f["title"], "cover": f["cover"], "note": f["note"],
             "available": not f["ref"].startswith("ol:")} for f in DBI.favorites(u["id"], "book")]
    return {"ready": CATALOG.ready(), "favorites": favs,
            "uploads": [_book_view(b, u["id"]) for b in DBI.uploads(u["id"])],
            "popular_pt": CATALOG.popular("pt"), "popular": CATALOG.popular(None)}


@app.get("/api/books/search")
def books_search(q: str, lang: str | None = None, u: dict = Depends(current_user)):
    return [_book_view(b, u["id"]) for b in CATALOG.search(q, lang)]


def _resolve_book(ref: str, uid: int) -> tuple[dict, dict]:
    """ref 'g123' (Gutenberg) ou 'u45' (upload) → (linha em books, dados para a tela)."""
    if ref.startswith("g") and ref[1:].isdigit():
        info = CATALOG.get(int(ref[1:]))
        if not info:
            raise HTTPException(404, "Livro não encontrado no catálogo")
        row = DBI.book_row("gutenberg", ref[1:], title=info["title"], author=info["author"],
                           cover=info["cover"], lang=info["lang"])
        return row, info | {"favorite": DBI.is_favorite(uid, "book", ref)}
    if ref.startswith("u") and ref[1:].isdigit():
        row = DBI.book(int(ref[1:]))
        if not row or row["owner_id"] != uid:
            raise HTTPException(404, "Livro não encontrado")
        return row, _book_view(row, uid)
    raise HTTPException(404, "Livro não encontrado")


@app.get("/api/books/item/{ref}")
def book_item(ref: str, u: dict = Depends(current_user)):
    return _resolve_book(ref, u["id"])[1]


@app.get("/api/books/cover/{gid}")
def book_cover(gid: int):
    from fastapi.responses import Response
    path = WORKER.cache / "books" / "covers" / f"{gid}.jpg"
    if not path.exists():
        try:
            data, _ = gutenberg.cover_bytes(gid)
        except Exception:
            raise HTTPException(404)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return Response(path.read_bytes(), media_type="image/jpeg",
                    headers={"Cache-Control": "public, max-age=2592000"})


class BookRequestIn(BaseModel):
    ref: str
    delivery: str = "kindle"


@app.post("/api/books/request")
def book_request(body: BookRequestIn, u: dict = Depends(current_user)):
    if body.delivery not in ("kindle", "phone", "both"):
        raise HTTPException(400, "Destino inválido")
    row, _ = _resolve_book(body.ref, u["id"])
    jid = DBI.create_book_job(u["id"], row["id"], body.delivery)
    BOOKS.wake.set()
    return {"job": jid}


@app.post("/api/books/upload")
async def book_upload(file: UploadFile = File(...), delivery: str = Form("kindle"),
                      u: dict = Depends(current_user)):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED:
        raise HTTPException(400, "Formato não aceito. Use EPUB, PDF, MOBI, AZW3, DOCX, RTF ou TXT.")
    if delivery not in ("kindle", "phone", "both", "none"):
        raise HTTPException(400, "Destino inválido")
    folder = WORKER.cache / "uploads" / f"u{u['id']}"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"{int(time.time())}-{gutenberg._norm(Path(file.filename).stem)[:60] or 'livro'}{ext}"
    size = 0
    with open(dest, "wb") as f:
        while chunk := await file.read(1 << 20):
            size += len(chunk)
            if size > UPLOAD_MAX_MB * 1_048_576:
                f.close()
                dest.unlink(missing_ok=True)
                raise HTTPException(413, f"Arquivo maior que {UPLOAD_MAX_MB} MB.")
            f.write(chunk)
    meta = read_book_meta(dest) or {}
    title = meta.get("title") or Path(file.filename).stem.replace("_", " ").replace("-", " ").strip()
    row = DBI.book_row("upload", dest.name, owner=u["id"], title=title, author=meta.get("author"),
                       lang=meta.get("lang"), file=str(dest))
    jid = None
    if delivery != "none":
        jid = DBI.create_book_job(u["id"], row["id"], delivery)
        BOOKS.wake.set()
    return {"book": _book_view(row, u["id"]), "job": jid}


def read_book_meta(path: Path) -> dict | None:
    """Título/autor/idioma de dentro do EPUB (quando houver)."""
    if path.suffix.lower() != ".epub":
        return None
    import zipfile
    try:
        z = zipfile.ZipFile(path)
        opf = next(n for n in z.namelist() if n.endswith(".opf"))
        x = z.read(opf).decode("utf-8", "ignore")
        get = lambda tag: (re.search(rf"<dc:{tag}[^>]*>([^<]+)</dc:{tag}>", x) or [None, None])[1]  # noqa: E731
        return {"title": get("title"), "author": get("creator"), "lang": get("language")}
    except Exception:
        return None


@app.delete("/api/books/item/{ref}")
def delete_upload(ref: str, u: dict = Depends(current_user)):
    row, _ = _resolve_book(ref, u["id"])
    if row["source"] != "upload":
        raise HTTPException(400, "Só dá para apagar arquivos enviados por você")
    Path(row["file"]).unlink(missing_ok=True)
    DBI.x("DELETE FROM books WHERE id=?", (row["id"],))
    DBI.remove_favorite(u["id"], "book", ref)
    return {"ok": True}


def _book_job_files(j: dict) -> list[Path]:
    return [Path(f) for f in json.loads(j.get("files") or "[]")]


@app.get("/api/book-requests/{jid}/files/{idx}")
def book_file(jid: int, idx: int, t: str = ""):
    u = DBI.user_by_token(t)
    job = DBI.book_job(jid)
    if not u or not job or job["user_id"] != u["id"]:
        raise HTTPException(404, "Arquivo não encontrado")
    paths = _book_job_files(job)
    if not 0 <= idx < len(paths) or not paths[idx].exists():
        raise HTTPException(410, "O arquivo saiu do servidor. Peça de novo.")
    return FileResponse(paths[idx], filename=paths[idx].name)


@app.post("/api/book-requests/{jid}/cancel")
def book_cancel(jid: int, u: dict = Depends(current_user)):
    DBI.x("UPDATE book_jobs SET status='cancelled', progress=NULL WHERE id=? AND user_id=? "
          "AND status NOT IN ('done','error','cancelled')", (jid, u["id"]))
    return {"ok": True}


@app.post("/api/book-requests/{jid}/retry")
def book_retry(jid: int, u: dict = Depends(current_user)):
    DBI.x("UPDATE book_jobs SET status='queued', error=NULL, pct=0, files=NULL WHERE id=? AND user_id=? "
          "AND status IN ('error','cancelled')", (jid, u["id"]))
    BOOKS.wake.set()
    return {"ok": True}


# ---------------- favoritos ----------------
class FavoriteIn(BaseModel):
    kind: str
    ref: str
    title: str
    cover: str | None = None


@app.get("/api/favorites")
def list_favorites(u: dict = Depends(current_user)):
    return DBI.favorites(u["id"])


@app.post("/api/favorites")
def add_favorite(body: FavoriteIn, u: dict = Depends(current_user)):
    if body.kind not in ("manga", "book"):
        raise HTTPException(400, "Tipo inválido")
    DBI.add_favorite(u["id"], body.kind, body.ref, body.title, body.cover)
    return {"ok": True}


@app.delete("/api/favorites/{kind}/{ref:path}")
def remove_favorite(kind: str, ref: str, u: dict = Depends(current_user)):
    DBI.remove_favorite(u["id"], kind, ref)
    return {"ok": True}


# ---------------- perfil e contas ----------------
@app.get("/api/me/summary")
def me_summary(u: dict = Depends(current_user)):
    return {"stats": DBI.stats(u["id"]), "favorites": DBI.favorites(u["id"]),
            "accounts": {"mal_username": u.get("mal_username"), "ol_username": u.get("ol_username"),
                         "mal_enabled": bool(integrations.mal_client_id())}}


class AccountsIn(BaseModel):
    mal_username: str | None = None
    ol_username: str | None = None


@app.put("/api/me/accounts")
def set_accounts(body: AccountsIn, u: dict = Depends(current_user)):
    clean = lambda v: (v or "").strip().lstrip("@") or ""  # noqa: E731
    DBI.update_user(u["id"], mal_username=clean(body.mal_username), ol_username=clean(body.ol_username))
    return {"ok": True}


@app.post("/api/import/mal")
def import_mal(u: dict = Depends(current_user)):
    name = (DBI.user(u["id"]) or {}).get("mal_username")
    if not name:
        raise HTTPException(400, "Informe seu usuário do MyAnimeList no Perfil.")
    try:
        items = integrations.mal_list(name)
        mapping = integrations.map_to_anilist([i["mal_id"] for i in items])
    except integrations.IntegrationError as exc:
        raise HTTPException(400, str(exc))
    imported = 0
    for i in items:
        m = mapping.get(i["mal_id"])
        if not m:
            continue
        DBI.add_favorite(u["id"], "manga", str(m["id"]), m["title"] or i["title"], m["cover"] or i["cover"],
                         note=integrations.mal_note(i["status"], i["chapters_read"]),
                         progress=i["chapters_read"] or None, source="mal")
        imported += 1
    return {"imported": imported, "total": len(items)}


@app.post("/api/import/openlibrary")
def import_openlibrary(u: dict = Depends(current_user)):
    name = (DBI.user(u["id"]) or {}).get("ol_username")
    if not name:
        raise HTTPException(400, "Informe seu usuário da Open Library no Perfil.")
    try:
        items = integrations.openlibrary_list(name)
    except integrations.IntegrationError as exc:
        raise HTTPException(400, str(exc))
    found = 0
    for i in items:
        g = CATALOG.match(i["title"], i["author"]) if CATALOG.ready() else None
        if g:
            DBI.add_favorite(u["id"], "book", g["id"], g["title"], g["cover"], note=i["status"],
                             source="openlibrary")
            found += 1
        elif i["key"]:
            DBI.add_favorite(u["id"], "book", f"ol:{i['key']}", i["title"], i["cover"],
                             note=f"{i['status']} · não está em domínio público", source="openlibrary")
    return {"imported": len(items), "available": found}


@app.get("/api/health")
def health():
    with client() as c:
        up = c.ping()
    return {"suwayomi": up, "queue": len(DBI.q("SELECT id FROM jobs WHERE status='queued'")),
            "prefetch": PREFETCH.status, "library": len(DBI.library())}


@app.post("/api/prefetch")
def prefetch_now(_: dict = Depends(current_user)):
    """Força uma nova rodada de pré-carga."""
    PREFETCH.kick.set()
    return PREFETCH.status


# ---------------- app web ----------------
VERSION = __import__("hashlib").md5(b"".join(
    (STATIC / f).read_bytes() for f in ("app.js", "style.css", "index.html", "sw.js"))).hexdigest()[:10]


@app.get("/")
def index():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    html = html.replace("/static/app.js", f"/static/app.js?v={VERSION}").replace(
        "/static/style.css", f"/static/style.css?v={VERSION}")
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


@app.get("/sw.js")
def sw():
    js = (STATIC / "sw.js").read_text(encoding="utf-8").replace('"m2k-v1"', f'"m2k-{VERSION}"')
    return Response(js, media_type="application/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.exception_handler(ValueError)
def value_error(_, exc: ValueError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


# ---------------- app no PC (modo local) ----------------
# Fontes prontas na primeira abertura (plug and play): o repositório Keiyoushi e as fontes
# que funcionam bem (sem bloqueio de Cloudflare). A pessoa pode remover tudo em Opções › Fontes.
DEFAULT_REPO = "https://github.com/keiyoushi/extensions/raw/repo/index.pb"
DEFAULT_EXTS = ["eu.kanade.tachiyomi.extension.all.mangadex", "eu.kanade.tachiyomi.extension.pt.mangaonline",
                "eu.kanade.tachiyomi.extension.pt.taiyo", "eu.kanade.tachiyomi.extension.pt.pointzerotoons",
                "eu.kanade.tachiyomi.extension.pt.mangalivreto"]
SETUP = {"state": "idle", "msg": ""}


def _auto_setup() -> None:
    """Roda em segundo plano: espera o leitor de fontes e deixa as fontes padrão instaladas."""
    import httpx
    st = local.settings()
    if st.get("setup_done") or not st.get("default_sources", True):
        SETUP.update(state="done", msg="")
        return
    SETUP.update(state="waiting", msg="Esperando o leitor de fontes iniciar")
    url = SECRETS.suwayomi_url.rstrip("/") + "/api/graphql"
    for _ in range(300):   # até 10 minutos (o leitor pode reiniciar sozinho na primeira vez)
        try:
            httpx.post(url, json={"query": "{ extensionStores { nodes { indexUrl } } }"}, timeout=3).raise_for_status()
            break
        except Exception:
            time.sleep(2)
    else:
        SETUP.update(state="error", msg="O leitor de fontes não iniciou. Feche e abra o app de novo.")
        return
    try:
        with client() as c:
            if not any(r["indexUrl"] == DEFAULT_REPO for r in sourcesadmin.repos(c)):
                SETUP.update(state="running", msg="Adicionando o repositório Keiyoushi")
                sourcesadmin.add_repo(c, DEFAULT_REPO)
            SETUP.update(state="running", msg="Baixando a lista de fontes")
            exts = {e["pkgName"]: e for e in sourcesadmin.extensions(c, show_nsfw=True)}
            todo = [p for p in DEFAULT_EXTS if p in exts and not exts[p]["isInstalled"]]
            for i, pkg in enumerate(todo, 1):
                SETUP.update(state="running", msg=f"Instalando a fonte {exts[pkg]['name']} ({i} de {len(todo)})")
                try:
                    sourcesadmin.change_extension(c, pkg, "install")
                except Exception as exc:
                    log.warning(f"Fonte padrão {pkg} não instalou: {exc}")
        local.save_settings({"setup_done": True})
        _sources_cache.clear()
        SETUP.update(state="done", msg="")
        log.info("Fontes padrão prontas")
    except Exception as exc:
        SETUP.update(state="error", msg=f"Não consegui preparar as fontes ({exc}). Tento de novo na próxima abertura.")


def _local_only() -> None:
    if not LOCAL:
        raise HTTPException(404, "Só no app do PC")


STARTING = "O leitor de fontes ainda está iniciando. Na primeira vez leva até um minuto; tente de novo em instantes."


def _suwayomi_error(exc: Exception, what: str) -> HTTPException:
    import httpx
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout)):
        return HTTPException(503, STARTING)
    msg = str(exc)
    if "HTTP error 404" in msg or "404" in msg.split(":")[-1]:
        return HTTPException(400, f"{what}: esse endereço não existe mais (erro 404). Confira o endereço "
                                  "do repositório no site dele; o Keiyoushi, por exemplo, agora usa …/index.pb.")
    return HTTPException(502, f"{what}: {msg}")


@app.get("/api/local/status")
def local_status():
    """Checklist da tela de Opções: o que já está pronto para funcionar."""
    _local_only()
    import httpx
    try:   # consulta rápida (sem novas tentativas): o leitor de fontes pode estar iniciando
        r = httpx.post(SECRETS.suwayomi_url.rstrip("/") + "/api/graphql", timeout=4, json={"query":
            "query { extensionStores { nodes { indexUrl } } extensions(condition: {isInstalled: true}) { totalCount } }"})
        d = r.json()["data"]
        repos, installed, suwa = d["extensionStores"]["nodes"], d["extensions"]["totalCount"], True
    except Exception:
        repos, suwa, installed = [], False, 0
    return {"suwayomi": suwa, "repos": len(repos), "extensions": installed, "setup": SETUP,
            "kindlegen": local.find_kindlegen(), "kindle": local.kindle_status(),
            "pending": len(local.pending()), "data_dir": str(local.DATA)}


@app.get("/api/local/settings")
def local_settings():
    _local_only()
    return local.public_settings()


@app.put("/api/local/settings")
def local_settings_save(body: dict):
    _local_only()
    st = local.save_settings(body)
    _apply_local_smtp()
    if "flaresolverr_url" in body:
        try:
            with client() as c:
                sourcesadmin.apply_settings(c, st["flaresolverr_url"])
        except Exception as exc:
            raise HTTPException(502, f"Salvei, mas o leitor de fontes não respondeu: {exc}")
    _sources_cache.clear()
    return local.public_settings()


@app.post("/api/local/kindle/flush")
def local_flush():
    _local_only()
    st = local.kindle_status()
    if not st["connected"]:
        raise HTTPException(409, "Kindle não encontrado. Ligue no cabo e desbloqueie a tela.")
    n = local.flush_pending(lambda jid, where: jid and DBI.update_job(
        jid, progress=f"Copiado para o Kindle ({where})", sent_at=datetime.now().isoformat(timespec="seconds")))
    return {"copied": n, "left": len(local.pending())}


@app.post("/api/local/open-folder")
def local_open_folder():
    _local_only()
    folder = Path(local.settings()["output_dir"])
    folder.mkdir(parents=True, exist_ok=True)
    if hasattr(os, "startfile"):
        os.startfile(folder)  # noqa: S606 — abre o Explorador na pasta dos MOBI
    return {"ok": True, "path": str(folder)}


class RepoIn(BaseModel):
    url: str


@app.get("/api/local/repos")
def local_repos():
    _local_only()
    try:
        with client() as c:
            return sourcesadmin.repos(c)
    except Exception as exc:
        raise _suwayomi_error(exc, "O leitor de fontes não respondeu")


@app.post("/api/local/repos")
def local_repo_add(body: RepoIn):
    _local_only()
    try:
        with client() as c:
            out = sourcesadmin.add_repo(c, body.url)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except Exception as exc:
        raise _suwayomi_error(exc, "Não consegui adicionar o repositório")
    _sources_cache.clear()
    return out


@app.delete("/api/local/repos")
def local_repo_remove(url: str):
    _local_only()
    try:
        with client() as c:
            out = sourcesadmin.remove_repo(c, url)
    except Exception as exc:
        raise _suwayomi_error(exc, "Não consegui remover o repositório")
    _sources_cache.clear()
    return out


@app.get("/api/local/extensions")
def local_extensions():
    _local_only()
    try:
        with client() as c:
            return sourcesadmin.extensions(c, local.settings()["show_nsfw"])
    except Exception as exc:
        raise _suwayomi_error(exc, "O leitor de fontes não respondeu")


class ExtIn(BaseModel):
    pkg: str
    action: str


@app.post("/api/local/extensions")
def local_extension_change(body: ExtIn):
    _local_only()
    try:
        with client() as c:
            out = sourcesadmin.change_extension(c, body.pkg, body.action)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except Exception as exc:
        raise _suwayomi_error(exc, "Não consegui mudar a extensão")
    _sources_cache.clear()
    return out


# ---------------- Prévia no Kindle (simulador) ----------------
class PreviewIn(BaseModel):
    volume: float | None = None
    chapter_id: int | None = None
    page: int = 2                    # 3ª página: costuma pular capa e créditos
    opts: dict | None = None         # ajustes do KCC a testar (vazio = os do perfil)
    model: str | None = None
    rtl: bool | None = None
    hq: bool | None = None


@app.post("/api/manga/{aid}/preview")
def manga_preview(aid: int, body: PreviewIn, u: dict = Depends(current_user)):
    """Converte uma página com o KCC nos ajustes pedidos: é a imagem que iria para o Kindle."""
    s = DBI.series_by_anilist(aid)
    if not s or not s["suwayomi_id"]:
        raise HTTPException(409, "Escolha a fonte do mangá antes de ver a prévia.")
    vd = volumes(aid, u)
    by_id = {c["id"]: c["number"] for c in vd["chapters"]}
    cid = body.chapter_id
    if not cid or cid not in by_id:
        vols = vd["volumes"]
        if not vols:
            raise HTTPException(409, "Essa fonte ainda não tem capítulos deste mangá.")
        vol = next((v for v in vols if body.volume is not None and v["number"] == body.volume), vols[0])
        cid = vol["chapter_ids"][0]
    try:
        src, count = preview.sample_page(Path(os.environ.get("M2K_CACHE_DIR", "/cache")), s, cid,
                                         max(0, body.page), client)
    except preview.PreviewError as exc:
        raise HTTPException(409, str(exc))
    except Exception as exc:
        raise HTTPException(502, f"Não consegui pegar a página na fonte: {exc}")
    opts = body.opts if body.opts is not None else (json.loads(u["kcc_opts"]) if u.get("kcc_opts") else None)
    hq = body.hq if body.hq is not None else (bool(local.settings().get("hq_zoom")) if LOCAL else False)
    try:
        res = preview.render(Path(os.environ.get("M2K_CACHE_DIR", "/cache")), src, body.model or u["kindle_model"],
                             u["rtl"] if body.rtl is None else body.rtl, opts, hq, CFG.kcc)
    except preview.PreviewError as exc:
        raise HTTPException(500, str(exc))
    return res | {"chapter_id": cid, "chapter": by_id.get(cid), "page": min(max(0, body.page), count - 1),
                  "page_count": count, "chapters": [{"id": c["id"], "number": c["number"]} for c in vd["chapters"]]}
