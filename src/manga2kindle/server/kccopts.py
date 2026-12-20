"""Ajustes do KCC por perfil (o que cada pessoa pode personalizar no app)."""
from __future__ import annotations

DEFAULTS = {
    "cropping": 2,        # 0 sem corte · 1 margens · 2 margens + nº de página
    "splitter": 0,        # página dupla: 0 dividir · 1 girar · 2 os dois
    "upscale": True,      # ampliar páginas pequenas até a tela
    "stretch": False,     # esticar até preencher (deforma um pouco)
    "autocontrast": True,
    "gamma": "auto",      # "auto" ou número (1.0 = sem correção; >1 clareia)
    "jpeg_quality": 80,
    "forcecolor": False,  # manter cores (Kindle Colorsoft)
}

CHOICES = {
    "cropping": {0: "Não cortar", 1: "Cortar margens", 2: "Cortar margens e números de página"},
    "splitter": {0: "Dividir em duas páginas", 1: "Girar a página", 2: "Girar e também dividir"},
}

# flags que o perfil controla; são removidos do config global antes de aplicar o perfil
MANAGED = ("--hq", "-q", "--cropping", "-c", "--splitter", "-r", "--upscale", "-u", "--stretch", "-s",
           "--noautocontrast", "--gamma", "-g", "--jpeg-quality", "--forcecolor")


def normalize(opts: dict | None) -> dict:
    out = dict(DEFAULTS)
    for k, v in (opts or {}).items():
        if k not in DEFAULTS:
            continue
        if k in ("cropping", "splitter"):
            v = int(v)
            if v not in CHOICES[k]:
                continue
        elif k == "jpeg_quality":
            v = max(60, min(95, int(v)))
        elif k == "gamma":
            if v not in ("auto", None, ""):
                v = round(max(0.5, min(2.0, float(v))), 2)
            else:
                v = "auto"
        else:
            v = bool(v)
        out[k] = v
    return out


def apply(extra_args: list[str], opts: dict | None, model: str) -> list[str]:
    o = normalize(opts)
    keep = [a for a in extra_args if not a.split("=")[0] in MANAGED]
    args = keep + [f"--cropping={o['cropping']}", f"--splitter={o['splitter']}",
                   f"--jpeg-quality={o['jpeg_quality']}"]
    if o["upscale"]:
        args.append("--upscale")
    if o["stretch"]:
        args.append("--stretch")
    if not o["autocontrast"]:
        args.append("--noautocontrast")
    if o["gamma"] != "auto":
        args.append(f"--gamma={o['gamma']}")
    if o["forcecolor"] or model in ("KCS",):
        args.append("--forcecolor")
    return args
