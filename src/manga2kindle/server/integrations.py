"""Importação de listas: MyAnimeList (mangás) e Open Library (livros).

MyAnimeList: API oficial v2, lista pública pelo nome de usuário. Precisa de um
Client ID (grátis): myanimelist.net/apiconfig → M2K_MAL_CLIENT_ID no .env.
Os ids do MAL viram ids do AniList (catálogo do app) pelo campo idMal do AniList.

Open Library: estantes públicas pelo nome de usuário, sem chave. Cada livro é
procurado no catálogo do Gutenberg; o que não estiver em domínio público entra
nos favoritos só como lembrete.
"""
from __future__ import annotations

import os

import httpx

from manga2kindle.server import anilist

MAL_API = "https://api.myanimelist.net/v2"
MAL_STATUS = {"reading": "Lendo", "plan_to_read": "Quero ler", "completed": "Lido",
              "on_hold": "Pausado", "dropped": "Larguei"}
OL_SHELVES = {"currently-reading": "Lendo", "want-to-read": "Quero ler", "already-read": "Lido"}


class IntegrationError(RuntimeError):
    pass


def mal_client_id() -> str | None:
    return os.environ.get("M2K_MAL_CLIENT_ID") or None


def mal_list(username: str) -> list[dict]:
    cid = mal_client_id()
    if not cid:
        raise IntegrationError("O MyAnimeList ainda não foi ativado (falta M2K_MAL_CLIENT_ID no .env).")
    items, url = [], f"{MAL_API}/users/{username}/mangalist"
    params = {"fields": "list_status,num_chapters,num_volumes", "limit": 1000, "nsfw": "true"}
    with httpx.Client(headers={"X-MAL-CLIENT-ID": cid}, timeout=30) as c:
        while url:
            r = c.get(url, params=params)
            if r.status_code == 404:
                raise IntegrationError(f"Não achei o usuário “{username}” no MyAnimeList.")
            if r.status_code == 403:
                raise IntegrationError("A lista desse usuário no MyAnimeList é privada.")
            r.raise_for_status()
            data = r.json()
            for e in data.get("data", []):
                n, st = e["node"], e.get("list_status", {})
                items.append({"mal_id": n["id"], "title": n["title"],
                              "cover": (n.get("main_picture") or {}).get("medium"),
                              "status": st.get("status"), "chapters_read": st.get("num_chapters_read") or 0,
                              "volumes_read": st.get("num_volumes_read") or 0})
            url, params = (data.get("paging") or {}).get("next"), None
    return items


ANILIST_BY_MAL = """query($ids: [Int]) { Page(perPage: 50) {
  media(idMal_in: $ids, type: MANGA) { id idMal title { romaji english } coverImage { large } } } }"""


def map_to_anilist(mal_ids: list[int]) -> dict[int, dict]:
    out: dict[int, dict] = {}
    for i in range(0, len(mal_ids), 50):
        chunk = mal_ids[i:i + 50]
        r = httpx.post(anilist.URL, json={"query": ANILIST_BY_MAL, "variables": {"ids": chunk}}, timeout=30)
        r.raise_for_status()
        for m in r.json()["data"]["Page"]["media"]:
            out[m["idMal"]] = {"id": m["id"],
                               "title": m["title"].get("english") or m["title"].get("romaji"),
                               "cover": (m.get("coverImage") or {}).get("large")}
    return out


def mal_note(status: str | None, chapters: int) -> str:
    label = MAL_STATUS.get(status or "", "Na lista")
    return f"{label} · cap. {chapters}" if chapters and status in ("reading", "on_hold", "dropped") else label


def openlibrary_list(username: str) -> list[dict]:
    items = []
    with httpx.Client(timeout=30, headers={"User-Agent": "manga2kindle/0.1 (uso pessoal)"}) as c:
        for shelf, label in OL_SHELVES.items():
            page = 1
            while True:
                r = c.get(f"https://openlibrary.org/people/{username}/books/{shelf}.json",
                          params={"page": page})
                if r.status_code == 404:
                    raise IntegrationError(f"Não achei o usuário “{username}” na Open Library.")
                r.raise_for_status()
                entries = r.json().get("reading_log_entries", [])
                for e in entries:
                    w = e.get("work") or {}
                    cover = w.get("cover_id")
                    items.append({"key": w.get("key"), "title": w.get("title") or "Sem título",
                                  "author": ", ".join(w.get("author_names") or []),
                                  "cover": f"https://covers.openlibrary.org/b/id/{cover}-M.jpg" if cover else None,
                                  "status": label})
                if len(entries) < 100:
                    break
                page += 1
    return items
