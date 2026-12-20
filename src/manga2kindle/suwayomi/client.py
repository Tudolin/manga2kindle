"""Cliente do Suwayomi-Server: é ele quem executa as extensões do Mihon/Keiyoushi."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential

from . import queries as q


class SuwayomiError(RuntimeError):
    pass


@dataclass(frozen=True)
class MangaRef:
    id: int
    title: str
    author: str | None = None
    source_name: str | None = None
    lang: str | None = None
    thumbnail_url: str | None = None


@dataclass(frozen=True)
class Chapter:
    id: int
    name: str
    number: float
    scanlator: str | None
    source_order: int
    upload_date: int = 0   # ms desde 1970 (0 = desconhecida)


class SuwayomiClient:
    def __init__(self, base_url: str, user: str | None = None, password: str | None = None,
                 timeout: float = 60.0):
        auth = (user, password) if user and password else None
        self.base_url = base_url.rstrip("/")
        self._http = httpx.Client(base_url=self.base_url, auth=auth, timeout=timeout,
                                  follow_redirects=True)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "SuwayomiClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ---------------- GraphQL ----------------
    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=10), reraise=True)
    def gql(self, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        r = self._http.post("/api/graphql", json={"query": query, "variables": variables or {}})
        r.raise_for_status()
        body = r.json()
        if body.get("errors"):
            raise SuwayomiError("; ".join(e.get("message", str(e)) for e in body["errors"]))
        return body["data"]

    def ping(self) -> bool:
        try:
            self.gql("query { __typename }")
            return True
        except Exception:
            return False

    # ---------------- Extensões ----------------
    def set_extension_repos(self, repos: list[str]) -> list[str]:
        """Adiciona os repositórios (idempotente: o servidor faz upsert)."""
        for url in repos:
            self.gql(q.ADD_EXTENSION_STORE, {"url": url})
        stores = self.gql(q.LIST_EXTENSION_STORES)["extensionStores"]["nodes"]
        return [f"{s['name']} ({s['indexUrl']})" for s in stores]

    def list_extensions(self) -> list[dict[str, Any]]:
        return self.gql(q.FETCH_EXTENSIONS)["fetchExtensions"]["extensions"]

    def install_extension(self, pkg_name: str) -> dict[str, Any]:
        return self.gql(q.INSTALL_EXTENSION, {"pkg": pkg_name})["updateExtension"]["extension"]

    def update_extension(self, pkg_name: str) -> dict[str, Any]:
        return self.gql(q.UPDATE_EXTENSION, {"pkg": pkg_name})["updateExtension"]["extension"]

    # ---------------- Fontes e busca ----------------
    def list_sources(self, lang: str | None = None) -> list[dict[str, Any]]:
        nodes = self.gql(q.LIST_SOURCES)["sources"]["nodes"]
        return [s for s in nodes if lang is None or s["lang"] == lang]

    def search(self, source_id: str, query: str, page: int = 1) -> list[MangaRef]:
        data = self.gql(q.SEARCH_SOURCE, {"source": str(source_id), "query": query, "page": page})
        return [MangaRef(id=m["id"], title=m["title"], author=m.get("author"),
                         thumbnail_url=m.get("thumbnailUrl"))
                for m in data["fetchSourceManga"]["mangas"]]

    def manga(self, manga_id: int) -> MangaRef:
        m = self.gql(q.FETCH_MANGA, {"id": manga_id})["fetchManga"]["manga"]
        src = m.get("source") or {}
        return MangaRef(id=m["id"], title=m["title"], author=m.get("author"),
                        source_name=src.get("displayName"), lang=src.get("lang"),
                        thumbnail_url=m.get("thumbnailUrl"))

    def add_to_library(self, manga_id: int) -> None:
        self.gql(q.ADD_TO_LIBRARY, {"id": manga_id})

    def chapters(self, manga_id: int) -> list[Chapter]:
        raw = self.gql(q.FETCH_CHAPTERS, {"id": manga_id})["fetchChapters"]["chapters"]
        chs = [Chapter(id=c["id"], name=c["name"] or "", number=float(c["chapterNumber"] or -1),
                       scanlator=c.get("scanlator"), source_order=c.get("sourceOrder") or 0,
                       upload_date=int(c.get("uploadDate") or 0))
               for c in raw]
        return sorted(chs, key=lambda c: (c.number, -c.source_order))

    # ---------------- Páginas ----------------
    def chapter_page_urls(self, chapter_id: int) -> list[str]:
        pages = self.gql(q.FETCH_CHAPTER_PAGES, {"id": chapter_id})["fetchChapterPages"]["pages"]
        return [p if p.startswith("http") else f"{self.base_url}{p}" for p in pages]

    def thumbnail_url(self, manga: MangaRef) -> str | None:
        """O Suwayomi também serve a capa pelo REST antigo; útil como capa do volume."""
        if not manga.thumbnail_url:
            return None
        u = manga.thumbnail_url
        return u if u.startswith("http") else f"{self.base_url}{u}"

    @retry(stop=stop_after_attempt(4), wait=wait_exponential(min=1, max=20), reraise=True)
    def download_bytes(self, url: str) -> tuple[bytes, str]:
        r = self._http.get(url)
        r.raise_for_status()
        return r.content, r.headers.get("content-type", "")
