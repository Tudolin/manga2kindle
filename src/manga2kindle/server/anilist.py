"""AniList (GraphQL público, sem chave): busca, catálogo, capas e sinopses."""
from __future__ import annotations

import re
import time
from html import unescape

import httpx

URL = "https://graphql.anilist.co"
FIELDS = """
  id title { romaji english native } synonyms
  coverImage { extraLarge large color } bannerImage
  description(asHtml: false) status volumes chapters genres format
  countryOfOrigin averageScore startDate { year }
"""
SEARCH = f"""query($q: String, $page: Int) {{
  Page(page: $page, perPage: 24) {{
    media(search: $q, type: MANGA, sort: SEARCH_MATCH, isAdult: false) {{ {FIELDS} }} }} }}"""
LIST = f"""query($sort: [MediaSort], $page: Int) {{
  Page(page: $page, perPage: 24) {{
    media(type: MANGA, sort: $sort, isAdult: false, format_in: [MANGA, ONE_SHOT]) {{ {FIELDS} }} }} }}"""
ONE = f"""query($id: Int) {{ Media(id: $id, type: MANGA) {{ {FIELDS} }} }}"""

STATUS_PT = {"RELEASING": "Em publicação", "FINISHED": "Finalizado", "HIATUS": "Em hiato",
             "CANCELLED": "Cancelado", "NOT_YET_RELEASED": "Ainda não lançado"}

_cache: dict[str, tuple[float, object]] = {}
TTL = 3600


def _post(query: str, variables: dict) -> dict:
    key = query[:40] + repr(sorted(variables.items()))
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]  # type: ignore[return-value]
    r = httpx.post(URL, json={"query": query, "variables": variables}, timeout=20,
                   headers={"Accept": "application/json"})
    r.raise_for_status()
    data = r.json()["data"]
    _cache[key] = (time.time(), data)
    return data


def _clean(desc: str | None) -> str:
    if not desc:
        return ""
    desc = re.sub(r"<br\s*/?>", "\n", desc)
    desc = re.sub(r"<[^>]+>", "", desc)
    return unescape(desc).strip()


def normalize(m: dict) -> dict:
    t = m["title"]
    return {
        "id": m["id"],
        "title": t.get("english") or t.get("romaji") or t.get("native"),
        "romaji": t.get("romaji"),
        "native": t.get("native"),
        "synonyms": m.get("synonyms") or [],
        "cover": (m.get("coverImage") or {}).get("extraLarge") or (m.get("coverImage") or {}).get("large"),
        "color": (m.get("coverImage") or {}).get("color"),
        "banner": m.get("bannerImage"),
        "description": _clean(m.get("description")),
        "status": STATUS_PT.get(m.get("status") or "", m.get("status")),
        "volumes": m.get("volumes"),
        "chapters": m.get("chapters"),
        "genres": m.get("genres") or [],
        "country": m.get("countryOfOrigin"),
        "score": m.get("averageScore"),
        "year": (m.get("startDate") or {}).get("year"),
    }


def search(q: str, page: int = 1) -> list[dict]:
    return [normalize(m) for m in _post(SEARCH, {"q": q, "page": page})["Page"]["media"]]


def trending(page: int = 1) -> list[dict]:
    return [normalize(m) for m in _post(LIST, {"sort": ["TRENDING_DESC"], "page": page})["Page"]["media"]]


def popular(page: int = 1) -> list[dict]:
    return [normalize(m) for m in _post(LIST, {"sort": ["POPULARITY_DESC"], "page": page})["Page"]["media"]]


def get(anilist_id: int) -> dict:
    return normalize(_post(ONE, {"id": anilist_id})["Media"])


def search_titles(m: dict) -> list[str]:
    """Títulos para procurar nas fontes do Suwayomi, do mais provável ao menos."""
    seen, out = set(), []
    for t in [m.get("romaji"), m.get("title"), *m.get("synonyms", [])]:
        if t and t.lower() not in seen and len(t) < 80:
            seen.add(t.lower())
            out.append(t)
    return out[:4]
