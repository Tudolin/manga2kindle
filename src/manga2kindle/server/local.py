"""Modo local (app no PC, M2K_LOCAL=1): uma pessoa só, sem login, Kindle pelo cabo.

- settings.json na pasta de dados: preferências do app (entrega padrão, pasta no Kindle, e-mail…)
- kindlegen: vem do Kindle Previewer da Amazon (não pode ser redistribuído); é encontrado e
  copiado para a pasta de dados na primeira vez
- Kindle pelo cabo: letra de unidade (Kindles antigos) ou dispositivo portátil/MTP (Paperwhite
  12ª geração e outros novos), via PowerShell + Shell.Application
- MOBI que não puderam ir para o Kindle ficam pendentes e vão quando ele for conectado
"""
from __future__ import annotations

import glob
import json
import os
import shutil
import string
import subprocess
import sys
import threading
import time
from pathlib import Path

from manga2kindle.utils import log

LOCAL = os.environ.get("M2K_LOCAL") == "1"
WINDOWS = sys.platform == "win32"
DATA = Path(os.environ.get("M2K_DATA_DIR") or Path.home() / ".manga2kindle")
SETTINGS_FILE = DATA / "settings.json"
PENDING_FILE = DATA / "pendentes.json"
NO_WINDOW = 0x08000000 if WINDOWS else 0   # CREATE_NO_WINDOW: sem janela preta do PowerShell

DEFAULTS: dict = {
    "delivery": "mobi",            # mobi (cabo) | kindle (e-mail) | usb | phone
    "kindle_folder": "Mangas",     # pasta dentro de documents no Kindle
    "auto_copy": True,             # copiar para o Kindle assim que o MOBI ficar pronto
    "output_dir": str(Path.home() / "Documents" / "manga2kindle"),
    "hq_zoom": True,               # --hq: zoom por quadrinhos em alta qualidade (arquivo maior)
    "source_langs": ["pt-BR", "en", "all"],
    "show_nsfw": False,
    "flaresolverr_url": "",
    "cache_gb": 20,
    "prefetch": False,
    "default_sources": True,      # na primeira abertura: repositório Keiyoushi + fontes recomendadas
    "setup_done": False,
    "smtp": {"host": "smtp.gmail.com", "port": 587, "user": "", "password": "", "from": ""},
}
_lock = threading.Lock()


# ---------------- configurações ----------------
def settings() -> dict:
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        data = {}
    out = json.loads(json.dumps(DEFAULTS))
    for k, v in data.items():
        if k == "smtp" and isinstance(v, dict):
            out["smtp"].update(v)
        elif k in out:
            out[k] = v
    return out


def save_settings(patch: dict) -> dict:
    with _lock:
        cur = settings()
        for k, v in patch.items():
            if k == "smtp" and isinstance(v, dict):
                pw = v.get("password")
                cur["smtp"].update({kk: vv for kk, vv in v.items() if kk != "password"})
                if pw:  # senha em branco = manter a atual
                    cur["smtp"]["password"] = pw
            elif k in DEFAULTS:
                cur[k] = v
        DATA.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
        return cur


def public_settings() -> dict:
    s = settings()
    s["smtp"] = {k: v for k, v in s["smtp"].items() if k != "password"} | {"has_password": bool(s["smtp"]["password"])}
    return s


# ---------------- kindlegen ----------------
def _powershell(script: str, timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                          capture_output=True, text=True, errors="replace", timeout=timeout,
                          creationflags=NO_WINDOW)


def find_kindlegen() -> str | None:
    """kindlegen.exe: na pasta de dados (já copiado), no PATH ou dentro do Kindle Previewer."""
    mine = DATA / "kindlegen" / ("kindlegen.exe" if WINDOWS else "kindlegen")
    if mine.exists():
        return str(mine)
    if shutil.which("kindlegen"):
        return shutil.which("kindlegen")
    if not WINDOWS:
        return None
    candidates: list[str] = []
    try:   # Kindle Previewer 4 vem da Microsoft Store/MSIX (pasta WindowsApps)
        p = _powershell("(Get-AppxPackage *KindlePreviewer*).InstallLocation")
        for loc in filter(None, (x.strip() for x in p.stdout.splitlines())):
            candidates += glob.glob(os.path.join(loc, "**", "kindlegen.exe"), recursive=True)
    except Exception:
        pass
    for root in filter(None, (os.environ.get(v) for v in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"))):
        for pat in ("*Kindle Previewer*", os.path.join("Amazon", "*Kindle Previewer*")):
            for kp in glob.glob(os.path.join(root, pat)):
                candidates += glob.glob(os.path.join(kp, "**", "kindlegen.exe"), recursive=True)
    for c in candidates:
        try:   # copia a pasta inteira (o kindlegen usa as DLLs ao lado): WindowsApps bloqueia execução direta
            dest = DATA / "kindlegen"
            shutil.copytree(Path(c).parent, dest, dirs_exist_ok=True)
            log.info(f"kindlegen copiado do Kindle Previewer: {c}")
            return str(dest / "kindlegen.exe")
        except Exception as exc:
            log.warning(f"Não consegui copiar o kindlegen de {c}: {exc}")
    return None


def ensure_kindlegen_on_path() -> str | None:
    kg = find_kindlegen()
    if kg:
        d = str(Path(kg).parent)
        if d not in os.environ.get("PATH", ""):
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
    return kg


# ---------------- Kindle no cabo ----------------
_MTP_FIND = r"""
$shell = New-Object -ComObject Shell.Application
$k = $shell.NameSpace(17).Items() | Where-Object { $_.Name -like '*Kindle*' } | Select-Object -First 1
if ($k) { Write-Output $k.Name }
"""

_MTP_COPY = r"""
param([string]$File, [string]$Folder)
$ErrorActionPreference = 'Stop'
try {
  $name = [System.IO.Path]::GetFileName($File); $base = [System.IO.Path]::GetFileNameWithoutExtension($File)
  $size = (Get-Item -LiteralPath $File).Length
  $shell = New-Object -ComObject Shell.Application
  $kindle = $shell.NameSpace(17).Items() | Where-Object { $_.Name -like '*Kindle*' } | Select-Object -First 1
  if (-not $kindle) { exit 2 }
  $storage = $kindle.GetFolder.Items() | Select-Object -First 1
  if (-not $storage) { exit 2 }
  $docs = $storage.GetFolder.Items() | Where-Object { $_.Name -eq 'documents' } | Select-Object -First 1
  if (-not $docs) { throw 'Pasta documents nao encontrada no Kindle' }
  $target = $docs.GetFolder.Items() | Where-Object { $_.Name -eq $Folder } | Select-Object -First 1
  if (-not $target) { $docs.GetFolder.NewFolder($Folder); Start-Sleep 2
    $target = $docs.GetFolder.Items() | Where-Object { $_.Name -eq $Folder } | Select-Object -First 1 }
  if (-not $target) { throw "Nao consegui criar documents\$Folder no Kindle" }
  $dest = $target.GetFolder
  if ($dest.Items() | Where-Object { $_.Name -eq $name -or $_.Name -eq $base }) { exit 0 }
  $dest.CopyHere($File, 4 + 16 + 1024)
  # A copia MTP e assincrona e o Windows nem sempre informa o tamanho do arquivo no Kindle:
  # termina quando o tamanho chega ao do arquivo ou quando o arquivo existe e para de mudar.
  $deadline = (Get-Date).AddMinutes(10); $same = 0; $last = -2
  while ((Get-Date) -lt $deadline) {
    Start-Sleep 2
    $it = $dest.Items() | Where-Object { $_.Name -eq $name -or $_.Name -eq $base } | Select-Object -First 1
    if ($it) {
      $cur = -1
      try { $cur = [int64]$it.ExtendedProperty('System.Size') } catch { try { $cur = [int64]$it.Size } catch {} }
      if ($cur -ge $size) { Start-Sleep 1; exit 0 }
      if ($cur -eq $last) { $same++ } else { $same = 0 }; $last = $cur
      if ($same -ge 4) { exit 0 }
    }
  }
  throw 'A copia para o Kindle demorou demais'
} catch { Write-Output $_.Exception.Message; exit 1 }
"""


def _drive_kindle() -> Path | None:
    if not WINDOWS:
        return None
    for letter in string.ascii_uppercase[3:]:
        root = Path(f"{letter}:\\")
        try:
            if (root / "documents").is_dir() and (root / "system").is_dir():
                return root / "documents"
        except OSError:
            continue
    return None


def kindle_status() -> dict:
    if not WINDOWS:
        return {"connected": False, "how": None, "name": None}
    d = _drive_kindle()
    if d:
        return {"connected": True, "how": "drive", "name": str(d.parent)}
    try:
        name = _powershell(_MTP_FIND, timeout=20).stdout.strip()
    except Exception:
        name = ""
    return {"connected": bool(name), "how": "mtp" if name else None, "name": name or None}


def copy_to_kindle(file: Path, folder: str | None = None) -> str | None:
    """Copia para o Kindle no cabo. Devolve onde ficou; None se o Kindle não está conectado."""
    folder = folder or settings()["kindle_folder"]
    d = _drive_kindle()
    if d:
        dest = d / folder
        dest.mkdir(exist_ok=True)
        shutil.copy2(file, dest / file.name)
        return f"{dest}"
    if not WINDOWS:
        return None
    script = DATA / "kindle_copy.ps1"
    DATA.mkdir(parents=True, exist_ok=True)
    if not script.exists() or script.read_text(encoding="utf-8") != _MTP_COPY:
        script.write_text(_MTP_COPY, encoding="utf-8")
    p = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script),
                        "-File", str(file), "-Folder", folder],
                       capture_output=True, text=True, errors="replace", creationflags=NO_WINDOW)
    if p.returncode == 0:
        return f"Kindle\\documents\\{folder}"
    if p.returncode == 2:
        return None
    raise RuntimeError((p.stdout or p.stderr).strip() or "falha ao copiar para o Kindle")


# ---------------- pendentes ----------------
def pending() -> list[dict]:
    try:
        return [x for x in json.loads(PENDING_FILE.read_text(encoding="utf-8")) if Path(x["file"]).exists()]
    except Exception:
        return []


def _save_pending(items: list[dict]) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    PENDING_FILE.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")


def add_pending(file: Path, job_id: int | None) -> None:
    with _lock:
        items = [x for x in pending() if x["file"] != str(file)]
        items.append({"file": str(file), "job": job_id})
        _save_pending(items)


def flush_pending(on_copied=None) -> int:
    """Copia os pendentes se o Kindle estiver no cabo. on_copied(job_id, onde) para avisar o pedido."""
    items = pending()
    if not items:
        return 0
    left, done = [], 0
    for i, it in enumerate(items):
        try:
            where = copy_to_kindle(Path(it["file"]))
        except Exception as exc:
            log.warning(f"Não consegui copiar {Path(it['file']).name}: {exc}")
            left.append(it)
            continue
        if where is None:
            left += items[i:]
            break
        done += 1
        log.info(f"Copiado para o Kindle: {Path(it['file']).name}")
        if on_copied:
            on_copied(it.get("job"), where)
    with _lock:
        _save_pending(left)
    return done


_wake = threading.Event()


def wake_pending() -> None:
    """Pede a cópia dos pendentes agora (sem esperar a próxima conferência)."""
    _wake.set()


def start_pending_watcher(on_copied=None, every: int = 15) -> None:
    def loop():
        while True:
            try:
                flush_pending(on_copied)
            except Exception as exc:
                log.warning(f"Pendentes: {exc}")
            _wake.wait(every)
            _wake.clear()
    threading.Thread(target=loop, daemon=True, name="m2k-kindle").start()
