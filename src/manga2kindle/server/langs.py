"""Idiomas dos capítulos.

Fontes de um idioma só (ex.: "Manga Online (PT-BR)") → o idioma da fonte.
Fontes "ALL" (ex.: "MangaDex (ALL)") misturam idiomas; o idioma de cada capítulo
vem no começo do scanlator: "[vi] Mangatheoyeucau", "[pt-br] Fulano Scan".
"""
from __future__ import annotations

import re

NAMES = {
    "pt-br": "Português (BR)", "pt": "Português (PT)", "en": "Inglês", "es": "Espanhol",
    "es-la": "Espanhol (LatAm)", "fr": "Francês", "it": "Italiano", "de": "Alemão",
    "ja": "Japonês", "ko": "Coreano", "zh": "Chinês", "zh-hk": "Chinês (HK)", "vi": "Vietnamita",
    "id": "Indonésio", "ru": "Russo", "tr": "Turco", "ar": "Árabe", "th": "Tailandês",
    "pl": "Polonês", "uk": "Ucraniano", "fil": "Filipino", "ms": "Malaio",
}
DEFAULT_PREFS = ["pt-br", "en"]
CHOICES = {"pt-br": "Português", "en": "Inglês", "es": "Espanhol"}

_PREFIX = re.compile(r"^\s*\[([a-z]{2,3}(?:-[a-z]{2})?)\]\s*", re.I)


def norm(code: str | None) -> str | None:
    if not code:
        return None
    c = code.strip().lower().replace("_", "-")
    return {"pt_br": "pt-br", "ptbr": "pt-br", "por": "pt-br"}.get(c, c)


def name(code: str | None) -> str:
    c = norm(code)
    if not c or c == "all":
        return "Vários idiomas"
    return NAMES.get(c, c.upper())


def chapter_lang(scanlator: str | None, source_lang: str | None) -> str | None:
    """Idioma de um capítulo: o prefixo [xx] do scanlator, senão o idioma da fonte."""
    m = _PREFIX.match(scanlator or "")
    if m:
        return norm(m.group(1))
    sl = norm(source_lang)
    return None if sl == "all" else sl


def from_source_name(source_name: str | None) -> str | None:
    """'Manga Online (PT-BR)' → 'pt-br'; '(ALL)' → None."""
    m = re.search(r"\(([A-Za-z-]+)\)\s*$", source_name or "")
    c = norm(m.group(1)) if m else None
    return None if c == "all" else c


def strip_prefix(scanlator: str | None) -> str | None:
    return _PREFIX.sub("", scanlator or "") or None


def rank(code: str | None, prefs: list[str]) -> int:
    c = norm(code)
    if c in prefs:
        return prefs.index(c)
    if c and c.split("-")[0] in [p.split("-")[0] for p in prefs]:
        return len(prefs)          # mesma língua, outra variante (ex.: pt vs pt-br)
    return 50
