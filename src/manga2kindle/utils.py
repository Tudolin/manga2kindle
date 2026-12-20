from __future__ import annotations

import logging
import re
import unicodedata

from rich.logging import RichHandler

logging.basicConfig(level=logging.INFO, format="%(message)s", datefmt="%H:%M:%S",
                    handlers=[RichHandler(rich_tracebacks=True, show_path=False)])
log = logging.getLogger("m2k")


def slugify(value: str) -> str:
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    value = re.sub(r"[^\w\s-]", "", value).strip()
    return re.sub(r"[\s]+", " ", value)[:80] or "manga"
