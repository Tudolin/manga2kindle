"""Mapa oficial volume → capítulos via API pública do MangaDex (/manga/{id}/aggregate).

As fontes do Mihon raramente dizem a qual volume o capítulo pertence. O MangaDex
mantém essa informação para a maioria das séries publicadas em volume.
O resultado fica em cache em disco por 7 dias.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import httpx

from manga2kindle.utils import log

API = "https://api.mangadex.org"
HEADERS = {"User-Agent": "manga2kindle/0.1 (uso pessoal)"}
CACHE_TTL_S = 7 * 24 * 3600

VolumeMap = dict[int, list[float]]


def _norm(s: str) -> str:
    return "".join(ch for ch in s.lower() if ch.isalnum())


def find_manga_id(title: str, client: httpx.Client, anilist_id: int | None = None) -> str | None:
    r = client.get(f"{API}/manga", params={"title": title, "limit": 10, "order[relevance]": "desc"})
    r.raise_for_status()
    want = _norm(title)
    data = r.json().get("data", [])
    if anilist_id:  # o mesmo mangá do AniList (evita homônimos)
        for m in data:
            if str((m["attributes"].get("links") or {}).get("al")) == str(anilist_id):
                return m["id"]
    for m in data:
        attrs = m["attributes"]
        names = list(attrs.get("title", {}).values())
        names += [v for alt in attrs.get("altTitles", []) for v in alt.values()]
        if any(_norm(n) == want for n in names):
            return m["id"]
    return data[0]["id"] if data else None


def parse_aggregate(payload: dict) -> VolumeMap:
    out: VolumeMap = {}
    for vkey, vol in (payload.get("volumes") or {}).items():
        try:
            vnum = int(float(vkey))
        except (TypeError, ValueError):
            continue  # "none" = capítulos ainda sem volume
        chs = []
        for ckey in (vol.get("chapters") or {}):
            try:
                chs.append(float(ckey))
            except ValueError:
                pass
        if chs:
            out[vnum] = sorted(chs)
    return out


def fetch_volume_map(title: str, cache_dir: Path, mangadex_id: str | None = None,
                     anilist_id: int | None = None) -> VolumeMap:
    cache = cache_dir / f"mangadex_{_norm(mangadex_id or (f'al{anilist_id}' if anilist_id else title))}.json"
    if cache.exists() and time.time() - cache.stat().st_mtime < CACHE_TTL_S:
        return {int(k): v for k, v in json.loads(cache.read_text()).items()}
    try:
        with httpx.Client(headers=HEADERS, timeout=20) as c:
            mid = mangadex_id or find_manga_id(title, c, anilist_id)
            if not mid:
                return {}
            r = c.get(f"{API}/manga/{mid}/aggregate")
            r.raise_for_status()
            vmap = parse_aggregate(r.json())
    except Exception as exc:
        log.warning(f"MangaDex indisponível ({exc}); usando outra estratégia de volume")
        return {}
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(vmap))
    log.info(f"Mapa de volumes do MangaDex: {len(vmap)} volumes")
    return vmap


def volume_cover(title: str, volume: int, cache_dir: Path, anilist_id: int | None = None) -> bytes | None:
    """Capa oficial do volume (prefere a original japonesa). Guarda em disco; None se não houver."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    key = f"al{anilist_id}" if anilist_id else _norm(title)
    img = cache_dir / f"{key}_v{volume}.jpg"
    miss = cache_dir / f"{key}_v{volume}.none"
    if img.exists():
        return img.read_bytes()
    if miss.exists() and time.time() - miss.stat().st_mtime < CACHE_TTL_S:
        return None
    try:
        with httpx.Client(headers=HEADERS, timeout=30, follow_redirects=True) as c:
            mid = find_manga_id(title, c, anilist_id)
            if not mid:
                miss.touch()
                return None
            # a API não filtra por volume: lista todas as capas da obra e escolhe aqui
            r = c.get(f"{API}/cover", params={"manga[]": mid, "limit": 100, "order[volume]": "asc"})
            r.raise_for_status()
            covers = [x for x in r.json().get("data", [])
                      if _vol_eq(x["attributes"].get("volume"), volume)]
            if not covers:
                miss.touch()
                return None
            rank = {"ja": 0, "ko": 1, "zh": 1, "pt-br": 2, "en": 3}
            best = min(covers, key=lambda x: rank.get(x["attributes"].get("locale"), 5))
            url = f"https://uploads.mangadex.org/covers/{mid}/{best['attributes']['fileName']}"
            resp = c.get(url)
            resp.raise_for_status()
            data = resp.content
    except Exception as exc:
        log.warning(f"Capa do volume {volume} indisponível: {exc}")
        return None
    img.write_bytes(data)
    return data


def _vol_eq(v, volume: int) -> bool:
    try:
        return int(float(v)) == volume
    except (TypeError, ValueError):
        return False


def alt_titles(title: str, cache_dir: Path, anilist_id: int | None = None) -> dict[str, list[str]]:
    """Títulos da obra na MangaDex por idioma ({"pt-br": ["Boa noite Punpun!"], "en": [...]}).
    As fontes brasileiras costumam usar o nome em português, que o AniList não tem."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    key = f"al{anilist_id}" if anilist_id else _norm(title)
    f = cache_dir / f"titles_{key}.json"
    if f.exists() and time.time() - f.stat().st_mtime < CACHE_TTL_S:
        try:
            return json.loads(f.read_text())
        except ValueError:
            pass
    out: dict[str, list[str]] = {}
    try:
        with httpx.Client(headers=HEADERS, timeout=15, follow_redirects=True) as c:
            mid = find_manga_id(title, c, anilist_id)
            if mid:
                r = c.get(f"{API}/manga/{mid}")
                r.raise_for_status()
                a = r.json()["data"]["attributes"]
                for d in [a.get("title") or {}, *(a.get("altTitles") or [])]:
                    for lang, t in d.items():
                        if t and t not in out.setdefault(lang.lower(), []):
                            out[lang.lower()].append(t)
    except Exception as exc:
        log.warning(f"Títulos alternativos indisponíveis para {title}: {exc}")
        return {}
    f.write_text(json.dumps(out, ensure_ascii=False))
    return out
