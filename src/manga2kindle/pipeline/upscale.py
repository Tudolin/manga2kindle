"""Upscale com Real-ESRGAN ncnn Vulkan (GPU), só nas páginas abaixo da resolução do Kindle.

O resultado sai maior que a tela de propósito: o KCC depois reduz para 1272x1696
com um filtro bom, o que dá traço mais limpo do que ampliar direto.
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image

from manga2kindle.config import UpscaleCfg
from manga2kindle.utils import log

IMG_EXT = {".jpg", ".jpeg", ".png", ".webp"}


def fit_scale(w: int, h: int, cfg: UpscaleCfg, strip: bool) -> float:
    """Quanto a imagem precisa crescer para ocupar a tela do Kindle.

    - faixas/webtoon: só a largura importa (o KCC recorta na altura depois);
    - página dupla (paisagem): o KCC divide ao meio, então vale meia largura;
    - página normal: encaixe na tela inteira.
    """
    if strip:
        return cfg.target_width / w
    if w > h:
        w = w // 2
    return min(cfg.target_width / w, cfg.target_height / h)


MARKER = ".upscaled"
_warned: list[bool] = []


def upscale_dir(volume_dir: Path, cfg: UpscaleCfg, strip: bool = False) -> int:
    """Faz upscale in-place das páginas pequenas da pasta. Idempotente (marcador)."""
    if not cfg.enabled or (volume_dir / MARKER).exists():
        return 0
    if not Path(cfg.binary).exists():
        if _warned:
            return 0
        _warned.append(True)
        log.warning(f"Real-ESRGAN não encontrado em {cfg.binary}; pulando upscale "
                    "(rode scripts/setup_tools.ps1)")
        return 0

    targets: list[Path] = []
    gains: dict[Path, float] = {}
    for p in volume_dir.rglob("*"):
        if p.suffix.lower() not in IMG_EXT:
            continue
        with Image.open(p) as im:
            g = fit_scale(*im.size, cfg, strip)
        if g >= cfg.min_gain:
            targets.append(p)
            gains[p] = g
    if not targets:
        (volume_dir / MARKER).write_text(cfg.model)
        return 0

    log.info(f"  ↑ Upscale de {len(targets)} páginas ({cfg.model} x{cfg.scale})")
    with tempfile.TemporaryDirectory(prefix="m2k_up_") as tmp:
        src, dst = Path(tmp, "in"), Path(tmp, "out")
        src.mkdir()
        dst.mkdir()
        mapping: dict[str, Path] = {}
        for i, p in enumerate(targets):
            name = f"{i:05d}{p.suffix.lower()}"
            shutil.copy2(p, src / name)
            mapping[f"{i:05d}"] = p

        cmd = [str(cfg.binary), "-i", str(src), "-o", str(dst), "-n", cfg.model,
               "-s", str(cfg.scale), "-g", str(cfg.gpu_id), "-t", str(cfg.tile), "-f", "png"]
        subprocess.run(cmd, check=True, capture_output=True)

        for out in dst.glob("*.png"):
            original = mapping[out.stem]
            with Image.open(out) as im:
                # mangá P&B: salvar em tons de cinza reduz muito o tamanho
                if _is_grayscale(im):
                    im = im.convert("L")
                # O x4 passa muito da tela: reduz já para o tamanho final (Lanczos),
                # economizando disco e tempo do KCC sem perder o ganho de nitidez.
                with Image.open(original) as orig:
                    ow, oh = orig.size
                g = min(gains[original], cfg.scale)
                size = (round(ow * g), round(oh * g))
                if im.size != size:
                    im = im.resize(size, Image.Resampling.LANCZOS)
                final = original.with_suffix(".png")
                im.save(final, "PNG")
            if final != original:
                original.unlink(missing_ok=True)
    (volume_dir / MARKER).write_text(cfg.model)
    return len(targets)


def _is_grayscale(im: Image.Image, tolerance: int = 8) -> bool:
    if im.mode in ("L", "LA", "1"):
        return True
    small = im.convert("RGB").resize((64, 64))
    return all(max(px) - min(px) <= tolerance for px in small.getdata())
