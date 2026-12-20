"""Prévia no Kindle: converte UMA página com o KCC, nos mesmos ajustes do arquivo final.

A página vem do cache de páginas (se o volume já foi baixado) ou é baixada da fonte na hora.
O KCC roda em CBZ (rápido, sem kindlegen) com o mesmo perfil, corte, esticar, brilho etc.;
o resultado é exatamente a imagem que vai para o Kindle. Com zoom em alta qualidade (--hq)
a imagem sai maior, como no MOBI, e a simulação do zoom por quadrinhos usa essa resolução.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import shutil
import tempfile
import time
import zipfile
from pathlib import Path

from PIL import Image
from slugify import slugify

from manga2kindle.config import KccCfg
from manga2kindle.pipeline import kcc
from manga2kindle.server import kccopts

IMG = (".jpg", ".jpeg", ".png", ".webp")
SCREENS = {"KPW6": (1272, 1696), "KPW5": (1236, 1648), "K11": (1072, 1448), "KPW34": (1072, 1448),
           "KO": (1264, 1680), "KCS": (1272, 1696), "KS": (1860, 2480)}


class PreviewError(RuntimeError):
    pass


def _raw_dir(cache: Path, series: dict) -> Path:
    return cache / "raw" / slugify(series["title"]) / f"s{series['suwayomi_id']}"


def sample_page(cache: Path, series: dict, chapter_id: int, page: int, client_factory) -> tuple[Path, int]:
    """(arquivo da página, total de páginas do capítulo). Usa o cache; senão baixa só essa página."""
    raw = _raw_dir(cache, series)
    meta = raw / "chapters.json"
    names = json.loads(meta.read_text()) if meta.exists() else {}
    if str(chapter_id) in names:
        d = raw / names[str(chapter_id)]
        imgs = sorted(p for p in d.iterdir() if p.suffix.lower() in IMG) if d.is_dir() else []
        if imgs:
            return imgs[max(0, min(page, len(imgs) - 1))], len(imgs)
    pdir = cache / "preview" / "src" / f"s{series['suwayomi_id']}" / str(chapter_id)
    pdir.mkdir(parents=True, exist_ok=True)
    count_file = pdir / "count.txt"
    have = sorted(p for p in pdir.iterdir() if p.suffix.lower() in IMG and p.stem == f"{page:03d}")
    if have and count_file.exists():
        return have[0], int(count_file.read_text())
    with client_factory() as c:
        urls = c.chapter_page_urls(chapter_id)
        if not urls:
            raise PreviewError("Esse capítulo não tem páginas na fonte.")
        page = max(0, min(page, len(urls) - 1))
        data, ctype = c.download_bytes(urls[page])
    ext = {"image/png": ".png", "image/webp": ".webp"}.get(ctype.split(";")[0].strip(), ".jpg")
    dest = pdir / f"{page:03d}{ext}"
    dest.write_bytes(data)
    count_file.write_text(str(len(urls)))
    return dest, len(urls)


def render(cache: Path, src: Path, model: str, rtl: bool, opts: dict | None, hq: bool,
           base: KccCfg) -> dict:
    """Converte a página com o KCC e devolve as imagens que iriam para o Kindle."""
    o = kccopts.normalize(opts)
    args = [a for a in kccopts.apply(base.extra_args, o, model) if a != "--mozjpeg"]
    if hq:
        args.append("--hq")
    key = hashlib.sha1(json.dumps([str(src), src.stat().st_size, model, rtl, args]).encode()).hexdigest()[:16]
    out_json = cache / "preview" / "out" / f"{key}.json"
    if out_json.exists():
        return json.loads(out_json.read_text())
    t0 = time.time()
    with tempfile.TemporaryDirectory(prefix="m2k_prev_") as tmp:
        tmp = Path(tmp)
        vol = tmp / "vol" / "Cap"
        vol.mkdir(parents=True)
        shutil.copy2(src, vol / f"001{src.suffix.lower()}")
        cfg = base.model_copy(update={"profile": model, "manga_mode": rtl, "format": "CBZ", "extra_args": args})
        try:
            out = kcc.convert(vol.parent, tmp / "out", cfg, "Previa")
        except Exception as exc:
            raise PreviewError(f"O KCC não conseguiu converter a página: {exc}") from exc
        pages = []
        with zipfile.ZipFile(out) as z:
            for n in sorted(x for x in z.namelist() if x.lower().endswith(IMG)):
                im = Image.open(io.BytesIO(z.read(n))).convert("L")
                # área com desenho (o KCC completa a tela com branco): mede as faixas que sobram
                box = im.point(lambda v: 255 if v < 235 else 0).getbbox() or (0, 0, im.width, im.height)
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=90)
                pages.append({"src": "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode(),
                              "w": im.width, "h": im.height, "box": list(box)})
    if not pages:
        raise PreviewError("O KCC não gerou nenhuma página.")
    with Image.open(src) as orig:
        ow, oh = orig.size
    res = {"pages": pages, "screen": list(SCREENS.get(model, (1272, 1696))), "hq": hq,
           "original": [ow, oh], "seconds": round(time.time() - t0, 1), "args": args}
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(res))
    return res
