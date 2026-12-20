"""Conversão com Kindle Comic Converter (kcc-c2e)."""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from manga2kindle.config import KccCfg
from manga2kindle.utils import log


class KccError(RuntimeError):
    pass


class Cancelled(RuntimeError):
    """O pedido foi cancelado durante a conversão."""


def build_args(cfg: KccCfg, title: str, author: str | None, webtoon: bool) -> list[str]:
    args = ["-p", cfg.profile, "-f", cfg.format, "-t", title, "--language", cfg.language]
    if author:
        args += ["-a", author]
    if cfg.manga_mode and not webtoon:
        args.append("-m")
    extra = list(cfg.extra_args)
    if webtoon:
        # webtoon: KCC fatia a tira longa; splitter/cropping não se aplicam
        args.append("-w")
        extra = [a for a in extra if not a.startswith(("--splitter", "-r", "--cropping", "-c"))]
    return args + extra


def _with_cropping(args: list[str], mode: str) -> list[str]:
    out = [a for a in args if not a.startswith("--cropping")]
    if "-c" in out:
        i = out.index("-c")
        del out[i:i + 2]
    return out + [f"--cropping={mode}"]


def _last_error(proc: subprocess.CompletedProcess) -> str:
    text = (proc.stderr or proc.stdout or "").strip().splitlines()
    return text[-1][:200] if text else f"código {proc.returncode}"


NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def _run(cmd: list[str], on_tick=None) -> subprocess.CompletedProcess:
    """Roda o KCC chamando on_tick(segundos) a cada 3 s (o KCC não informa progresso)."""
    if on_tick is None:
        return subprocess.run(cmd, capture_output=True, text=True, errors="replace", creationflags=NO_WINDOW)
    start = time.time()
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace",
                          creationflags=NO_WINDOW) as p:
        while True:
            try:
                out, err = p.communicate(timeout=3)
                break
            except subprocess.TimeoutExpired:
                if on_tick(time.time() - start) is True:   # True = cancelar
                    p.kill()
                    p.communicate()
                    raise Cancelled()
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def kcc_command(binary: str) -> list[str]:
    """"@module" = KCC instalado como pacote Python (no app do PC, o próprio .exe com --kcc)."""
    if binary == "@module":
        if getattr(sys, "frozen", False):
            return [sys.executable, "--kcc"]
        return [sys.executable, "-c", "import sys;from kindlecomicconverter.startup import startC2E;"
                "sys.argv[0]='kcc-c2e';sys.exit(startC2E())"]
    exe = shutil.which(binary) or binary
    if not Path(exe).exists():
        raise KccError(f"kcc-c2e não encontrado ({binary}). Veja o README.")
    return [exe]


def convert(volume_dir: Path, output_dir: Path, cfg: KccCfg, title: str,
            author: str | None = None, webtoon: bool = False, on_tick=None) -> Path:
    exe = kcc_command(cfg.binary)

    ext = {"kfx": ".epub", "pdf": ".pdf", "mobi+epub": ".epub"}.get(cfg.format.lower(),
                                                                    "." + cfg.format.lower())
    output_dir.mkdir(parents=True, exist_ok=True)
    base_args = build_args(cfg, title, author, webtoon)
    with tempfile.TemporaryDirectory(prefix="m2k_kcc_") as tmp:
        proc = None
        # O corte de nº de página do KCC às vezes quebra em páginas atípicas:
        # tenta de novo com corte só de margens e, por fim, sem corte.
        for crop in (None, "1", "0"):
            args = base_args if crop is None else _with_cropping(base_args, crop)
            log.info(f"  ⚙ KCC {cfg.profile} → {cfg.format}"
                     + ("" if crop is None else f" (cropping={crop})"))
            proc = _run([*exe, *args, "-o", tmp, str(volume_dir)], on_tick)
            if proc.returncode == 0 and list(Path(tmp).glob(f"*{ext}")):
                break
            log.warning(f"  KCC falhou: {_last_error(proc)}")
        else:
            raise KccError(proc.stderr[-2000:] or proc.stdout[-2000:])
        produced = sorted(Path(tmp).glob(f"*{ext}"), key=lambda p: p.stat().st_mtime)
        if not produced:
            raise KccError(f"KCC não gerou {ext}. Saída:\n{proc.stdout[-2000:]}")
        safe = re.sub(r'[<>:"/\\|?*]', "", title).strip()
        final = output_dir / f"{safe}{ext}"
        shutil.move(str(produced[-1]), final)
    return final
