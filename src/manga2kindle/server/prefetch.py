"""Pré-carrega o catálogo: vincula uma fonte que funciona aos mangás populares/em alta.

Roda em segundo plano, um mangá por vez, e só quando a fila de pedidos está vazia
(servidores modestos: pedidos das pessoas têm prioridade). Assim, quando alguém abre
um mangá do catálogo, os volumes já aparecem sem esperar a busca nas fontes.
"""
from __future__ import annotations

import os
import threading
import time
from datetime import datetime

from manga2kindle.config import Secrets
from manga2kindle.server import anilist, sources
from manga2kindle.server.db import DB
from manga2kindle.utils import log

PAGES_POPULAR = 4     # 4 × 24 = 96 mais lidos
PAGES_TRENDING = 2    # 48 em alta
RETRY_FAILED_DAYS = 7
EVERY_HOURS = 24


class Prefetcher(threading.Thread):
    def __init__(self, db: DB, secrets: Secrets, langs: list[str]):
        super().__init__(daemon=True, name="m2k-prefetch")
        self.db, self.secrets, self.langs = db, secrets, langs
        self.status = {"running": False, "done": 0, "linked": 0, "total": 0, "current": None,
                       "last_run": None}
        self.kick = threading.Event()

    def busy(self) -> bool:
        return bool(self.db.q("SELECT 1 FROM jobs WHERE status NOT IN ('done','error') LIMIT 1"))

    def run(self) -> None:
        time.sleep(60)  # deixa o servidor subir
        while True:
            try:
                self.round()
            except Exception as exc:
                log.warning(f"Pré-carga interrompida: {exc}")
            self.kick.wait(timeout=EVERY_HOURS * 3600)
            self.kick.clear()

    def candidates(self) -> list[dict]:
        seen, out = set(), []
        lists = [anilist.trending(p) for p in range(1, PAGES_TRENDING + 1)]
        lists += [anilist.popular(p) for p in range(1, PAGES_POPULAR + 1)]
        for lst in lists:
            for m in lst:
                if m["id"] not in seen:
                    seen.add(m["id"])
                    out.append(m)
        return out

    def round(self) -> None:
        items = self.candidates()
        st = self.status
        st.update(running=True, done=0, linked=0, total=len(items))
        for m in items:
            st["done"] += 1
            s = self.db.series_by_anilist(m["id"])
            if s and s["suwayomi_id"]:
                continue
            if s and s.get("link_failed_at") and _days_since(s["link_failed_at"]) < RETRY_FAILED_DAYS:
                continue
            while self.busy():          # pedidos primeiro
                time.sleep(20)
            st["current"] = m["title"]
            if self.link_one(m):
                st["linked"] += 1
            time.sleep(3)
        st.update(running=False, current=None, last_run=datetime.now().isoformat(timespec="seconds"))
        log.info(f"Pré-carga: {st['linked']} novos vínculos de {st['total']} mangás")

    def link_one(self, m: dict) -> bool:
        s = self.db.upsert_series(m)
        try:
            found = sources.search_sources(self.secrets, m, self.langs, ["pt-br", "en"])
        except Exception as exc:
            log.warning(f"Pré-carga: busca falhou em {m['title']}: {exc}")
            return False
        # só títulos exatos; idioma preferido primeiro (a lista já vem ordenada)
        ok_langs = [x.strip() for x in os.environ.get("M2K_PREFETCH_LANGS", "pt-br,en").split(",")]
        for cand in [c for c in found if c["exact"] and not c["blocked"] and c.get("lang") in ok_langs][:4]:
            try:
                n = sources.verify(self.secrets, cand["manga_id"], cand["source_name"], cand.get("lang"))
            except sources.SourceError:
                continue
            if m.get("chapters") and n < 0.5 * m["chapters"]:
                continue  # fonte muito incompleta
            self.db.link_series(s["id"], cand["manga_id"], cand["source_name"], cand.get("lang"))
            log.info(f"Pré-carga: {m['title']} → {cand['source_name']} ({n} caps)")
            return True
        self.db.x("UPDATE series SET link_failed_at=? WHERE id=?",
                  (datetime.now().isoformat(timespec="seconds"), s["id"]))
        return False


def _days_since(iso: str) -> float:
    try:
        return (datetime.now() - datetime.fromisoformat(iso)).total_seconds() / 86400
    except ValueError:
        return 999
