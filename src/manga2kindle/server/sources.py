"""Procura um mangá do AniList nas fontes instaladas e testa se a fonte entrega páginas."""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
import unicodedata
from difflib import SequenceMatcher
from concurrent.futures import ThreadPoolExecutor, wait

from manga2kindle.config import Secrets
from manga2kindle import mangadex
from manga2kindle.server import anilist
from manga2kindle.server import langs as L
from manga2kindle.suwayomi import SuwayomiClient

PER_SOURCE_TIMEOUT = 25   # s: fonte lenta não segura a busca inteira
TOTAL_TIMEOUT = 45

# Histórico de cada fonte (gravado no cache): as que funcionaram vêm antes;
# as que falharam recentemente (Cloudflare etc.) vão para o fim.
BLOCK_TTL = 6 * 3600
_health_lock = threading.Lock()


def _health_file() -> Path:
    return Path(os.environ.get("M2K_CACHE_DIR", "/tmp")) / "source_health.json"


def _health() -> dict:
    try:
        return json.loads(_health_file().read_text())
    except Exception:
        return {}


def _mark(source_name: str, ok: bool) -> None:
    with _health_lock:
        h = _health()
        e = h.setdefault(source_name, {})
        e["ok" if ok else "fail"] = time.time()
        try:
            _health_file().write_text(json.dumps(h))
        except Exception:
            pass


def worked_before(source_name: str) -> bool:
    return bool(_health().get(source_name, {}).get("ok"))


class SourceError(RuntimeError):
    pass


def chapters_or_empty(c, manga_id: int):
    """Lista capítulos; "No chapters found" do Suwayomi vira lista vazia (não é falha da fonte)."""
    try:
        return c.chapters(manga_id)
    except Exception as exc:
        if "no chapters found" in str(exc).lower():
            return []
        raise


def _norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", t)


def client(s: Secrets, timeout: float = 60) -> SuwayomiClient:
    return SuwayomiClient(s.suwayomi_url, s.suwayomi_user, s.suwayomi_password, timeout=timeout)


def is_blocked(source_name: str) -> bool:
    e = _health().get(source_name, {})
    fail, ok = e.get("fail", 0), e.get("ok", 0)
    return fail > ok and time.time() - fail < BLOCK_TTL


def search_sources(secrets: Secrets, info: dict, langs: list[str],
                   prefs: list[str] | None = None) -> list[dict]:
    """langs: idiomas de FONTE a consultar (pt-BR, en, all).
    prefs: idiomas de leitura da pessoa, em ordem (pt-br, en...), para ordenar."""
    prefs = prefs or L.DEFAULT_PREFS
    titles = anilist.search_titles(info)
    # nomes da obra em outros idiomas (MangaDex): "Boa noite Punpun!" para Goodnight Punpun
    alts = mangadex.alt_titles(info.get("romaji") or info.get("title") or "",
                               Path(os.environ.get("M2K_CACHE_DIR", "/tmp")) / "mangadex",
                               info.get("id"))
    by_lang = {lang: [t for t in alts.get(k, []) if len(t) < 80]
               for lang, k in (("pt-br", "pt-br"), ("pt", "pt"), ("en", "en"), ("es", "es-la"))}
    every = titles + [t for ts in alts.values() for t in ts if len(t) < 80]
    wanted = {_norm(t) for t in every if _norm(t)}

    def matches(name: str) -> bool:
        n = _norm(name)
        if not n:
            return False
        if n in wanted:
            return True
        # quase igual (pontuação, "!" no fim, artigo a mais); evita "Re:Monster" x "Monster"
        return any(min(len(n), len(w)) >= 10 and SequenceMatcher(None, n, w).ratio() >= 0.9 for w in wanted)

    def titles_for(src_lang: str) -> list[str]:
        lang = L.norm(src_lang) or ""
        first = by_lang.get(lang, []) + (by_lang.get("pt", []) if lang == "pt-br" else [])
        seen, out = set(), []
        for t in first + titles:
            if _norm(t) not in seen:
                seen.add(_norm(t))
                out.append(t)
        return out[:3]
    found: list[dict] = []
    with client(secrets, timeout=PER_SOURCE_TIMEOUT) as c:
        sources = [s for s in c.list_sources() if s["lang"] in langs and s["id"] != "0"]

        def one(src):
            got = []
            for t in titles_for(src["lang"]):
                try:
                    res = c.search(src["id"], t)
                except Exception:
                    break
                if any(matches(m.title) for m in res):   # achou a obra: para de procurar
                    return src, [m for m in res if matches(m.title)][:3] + [m for m in res if not matches(m.title)][:2]
                got += res[:3]
            return src, got[:3]

        pool = ThreadPoolExecutor(max_workers=6)
        futs = [pool.submit(one, s) for s in sources]
        done, _ = wait(futs, timeout=TOTAL_TIMEOUT)
        pool.shutdown(wait=False, cancel_futures=True)
        for f in done:
            try:
                src, res = f.result()
            except Exception:
                continue
            for m in res:
                found.append({"manga_id": m.id, "title": m.title, "thumbnail": f"/api/thumb/{m.id}",
                              "source_name": src["displayName"], "source_lang": src["lang"],
                              "lang": L.norm(src["lang"]),
                              "exact": matches(m.title),
                              "blocked": is_blocked(src["displayName"]),
                              "proven": worked_before(src["displayName"])})

        # detalhes de capítulos só dos títulos exatos (é o que importa para escolher)
        exact = [f for f in found if f["exact"]][:8]
        pool = ThreadPoolExecutor(max_workers=4)
        futs = {pool.submit(chapters_or_empty, c, f["manga_id"]): f for f in exact}
        done, _ = wait(futs, timeout=TOTAL_TIMEOUT)
        pool.shutdown(wait=False, cancel_futures=True)
        split: list[dict] = []
        for fut in done:
            f = futs[fut]
            try:
                chs = fut.result()
            except Exception:
                f["chapters_error"] = True
                continue
            if not chs:
                f["count"] = 0
                continue
            # separa por idioma (fontes "ALL" misturam vários)
            by_lang: dict[str | None, list] = {}
            for ch in chs:
                by_lang.setdefault(L.chapter_lang(ch.scanlator, f["source_lang"]), []).append(ch)
            entries = sorted(by_lang.items(), key=lambda kv: (L.rank(kv[0], prefs), -len(kv[1])))[:4]
            for i, (lang, subset) in enumerate(entries):
                e = f if i == 0 else dict(f)
                e["lang"] = lang
                e.update(chapter_stats(subset))
                if i:
                    split.append(e)
        found += split

    # completude: compara com o total oficial (AniList) ou, se em publicação, com a fonte mais adiantada
    ref = info.get("chapters") or max((f.get("last") or 0 for f in found
                                       if L.rank(f.get("lang"), prefs) < 50), default=0) \
        or max((f.get("last") or 0 for f in found), default=0)
    for f in found:
        if "last" in f and ref:
            f["reference"] = ref
            f["complete"] = f["last"] >= ref * 0.98 and f["missing"] <= max(1, ref * 0.02)
    found = [f for f in found if f.get("count") != 0]  # sem nenhum capítulo: não serve
    for f in found:
        f["lang_name"] = L.name(f["lang"])
        f["preferred"] = L.rank(f["lang"], prefs) < 50
    found.sort(key=lambda x: (x["blocked"], not x["exact"], L.rank(x["lang"], prefs),
                              not x.get("complete", False), not x["proven"],
                              -(x.get("count") or 0), x["source_name"]))
    return found[:24]


def chapter_stats(chs) -> dict:
    nums = sorted({c.number for c in chs if c.number >= 0})
    if not nums:
        return {"count": 0, "first": None, "last": None, "missing": 0, "updated": None}
    ints = {int(n) for n in nums}
    lo, hi = int(nums[0]), int(nums[-1])
    missing = sum(1 for n in range(max(lo, 1), hi + 1) if n not in ints)
    last_up = max((c.upload_date for c in chs), default=0)
    return {"count": len(nums), "first": nums[0], "last": nums[-1], "missing": missing,
            "updated": last_up // 1000 if last_up else None}


def verify(secrets: Secrets, manga_id: int, source_name: str, lang: str | None = None) -> int:
    """Lista os capítulos e baixa uma página do mais recente. Devolve a quantidade de capítulos."""
    with client(secrets, timeout=60) as c:
        try:
            chs = chapters_or_empty(c, manga_id)
            src_lang = "all" if "(ALL)" in source_name.upper() else L.from_source_name(source_name)
            if lang:
                chs = [ch for ch in chs if L.chapter_lang(ch.scanlator, src_lang) == lang]
            if not chs:
                raise SourceError("Essa fonte não tem capítulos deste mangá nesse idioma. Escolha outra.")
            urls = c.chapter_page_urls(chs[-1].id)
            c.download_bytes(urls[0])
        except SourceError:
            raise
        except Exception as exc:
            _mark(source_name, False)
            if "cloudflare" in str(exc).lower():
                raise SourceError("Essa fonte está bloqueando downloads agora. Escolha outra.")
            raise SourceError("Essa fonte não entregou as páginas. Escolha outra.")
        _mark(source_name, True)
        c.add_to_library(manga_id)
        return len(chs)
