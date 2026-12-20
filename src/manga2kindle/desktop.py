"""App do PC (Windows): sobe tudo localmente e abre a janela.

    manga2kindle.exe            abre o app
    manga2kindle.exe --kcc …    (interno) roda o Kindle Comic Converter com esses argumentos

Ao abrir:
  1. pasta de dados em %LOCALAPPDATA%\\manga2kindle (banco, cache de páginas, opções)
  2. Suwayomi-Server (leitor das extensões do Mihon) com o Java que vem junto, só em 127.0.0.1
  3. a API + tela do manga2kindle (FastAPI) em 127.0.0.1
  4. uma janela (WebView2) com o app; fechar a janela encerra tudo
"""
from __future__ import annotations

import atexit
import glob
import json
import logging
import multiprocessing
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

APP_PORT = 47900
SUWA_PORT = 47901
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def app_dir() -> Path:
    """Pasta do programa instalado (onde ficam o .exe e a pasta suwayomi)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    d = Path(os.environ.get("M2K_DATA_DIR") or Path(base) / "manga2kindle")
    d.mkdir(parents=True, exist_ok=True)
    return d


def run_kcc(args: list[str]) -> None:
    """Modo interno: o próprio .exe faz o papel do kcc-c2e (KCC vem empacotado)."""
    from kindlecomicconverter.startup import startC2E
    sys.argv = ["kcc-c2e", *args]
    sys.exit(startC2E())


def port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def already_running() -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{APP_PORT}/api/config", timeout=2) as r:
            return json.loads(r.read()).get("local") is True
    except Exception:
        return False


def write_config(data: Path) -> Path:
    cfg = data / "config.yaml"
    cfg.write_text(
        "paths:\n"
        f"  work_dir: '{(data / 'work').as_posix()}'\n"
        f"  output_dir: '{(data / 'output').as_posix()}'\n"
        f"  state_db: '{(data / 'state.sqlite').as_posix()}'\n"
        "upscale:\n  enabled: false\n"
        "kcc:\n  binary: '@module'\n  language: pt-BR\n"
        "  extra_args: ['--upscale', '--cropping=2', '--splitter=1', '--stretch']\n"
        "suwayomi:\n  extension_repos: []\n",
        encoding="utf-8")
    return cfg


def find_suwayomi() -> tuple[str, str] | None:
    """(java, jar) da pasta suwayomi que o instalador coloca ao lado do .exe."""
    root = app_dir() / "suwayomi"
    javas = glob.glob(str(root / "**" / "bin" / "javaw.exe"), recursive=True) or \
        glob.glob(str(root / "**" / "bin" / "java.exe"), recursive=True) or \
        glob.glob(str(root / "**" / "bin" / "java"), recursive=True)
    jars = [j for j in glob.glob(str(root / "**" / "*.jar"), recursive=True)
            if "suwayomi" in Path(j).name.lower() or "tachidesk" in Path(j).name.lower()]
    if not javas or not jars:
        return None
    return javas[0], max(jars, key=os.path.getsize)


def _launch_suwayomi(data: Path) -> subprocess.Popen | None:
    found = find_suwayomi()
    if not found:
        logging.error("Suwayomi não encontrado na pasta do programa")
        return None
    java, jar = found
    root = data / "suwayomi"
    root.mkdir(exist_ok=True)
    p = "-Dsuwayomi.tachidesk.config.server."
    cmd = [java, "-Xmx768m", "--enable-native-access=ALL-UNNAMED",
           f"{p}rootDir={root}", f"{p}ip=127.0.0.1", f"{p}port={SUWA_PORT}",
           f"{p}webUIEnabled=false", f"{p}initialOpenInBrowserEnabled=false", f"{p}systemTrayEnabled=false",
           "-jar", jar]
    log = open(data / "logs" / "suwayomi.log", "a", encoding="utf-8", errors="replace")
    log.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} iniciando o Suwayomi =====\n")
    log.flush()
    return subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=str(root), creationflags=NO_WINDOW)


def start_suwayomi(data: Path, attempts: int = 4, wait_s: int = 90) -> None:
    """Sobe o Suwayomi e fica de olho: se não abrir a porta a tempo (ele às vezes trava na
    primeira inicialização) ou cair depois, encerra e sobe de novo."""
    if port_open(SUWA_PORT):        # já está rodando (de uma abertura anterior)
        return
    state = {"proc": None}

    def stop():
        p = state["proc"]
        if p and p.poll() is None:
            p.terminate()
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
    atexit.register(stop)

    def guard():
        tries = 0
        while tries < attempts:
            tries += 1
            proc = state["proc"] = _launch_suwayomi(data)
            if proc is None:
                return
            deadline = time.time() + wait_s
            while time.time() < deadline and proc.poll() is None and not port_open(SUWA_PORT):
                time.sleep(1)
            if port_open(SUWA_PORT):
                logging.info("Suwayomi pronto")
                tries = 0
                while proc.poll() is None:       # funcionando: só observa
                    time.sleep(5)
                logging.warning(f"Suwayomi encerrou (código {proc.returncode}); subindo de novo")
                continue
            logging.warning(f"Suwayomi não respondeu (tentativa {tries} de {attempts}); reiniciando")
            stop()
            time.sleep(2)
        logging.error("Suwayomi não conseguiu iniciar")
    threading.Thread(target=guard, daemon=True, name="m2k-suwayomi").start()


def start_api(data: Path) -> None:
    st = {}
    try:
        st = json.loads((data / "settings.json").read_text(encoding="utf-8"))
    except Exception:
        pass
    os.environ.update({
        "M2K_LOCAL": "1", "M2K_DATA_DIR": str(data), "M2K_CONFIG": str(write_config(data)),
        "M2K_CACHE_DIR": str(data / "cache"), "M2K_CACHE_GB": str(st.get("cache_gb", 20)),
        "M2K_DOWNLOADERS": "2", "M2K_SUWAYOMI_URL": f"http://127.0.0.1:{SUWA_PORT}",
        # 2 conversões ao mesmo tempo em PCs com 6 núcleos ou mais
        "M2K_CONVERTERS": str(st.get("converters") or (2 if (os.cpu_count() or 2) >= 12 else 1)),
        "M2K_SOURCE_LANGS": ",".join(st.get("source_langs", ["pt-BR", "en", "all"])),
    })
    import uvicorn
    from manga2kindle.server.app import app as api_app
    server = uvicorn.Server(uvicorn.Config(api_app, host="127.0.0.1", port=APP_PORT, log_config=None,
                                           access_log=False))
    threading.Thread(target=server.run, daemon=True, name="m2k-api").start()
    for _ in range(100):
        if port_open(APP_PORT):
            return
        time.sleep(0.2)


def open_window(url: str) -> None:
    try:
        import webview
        webview.settings["ALLOW_DOWNLOADS"] = True
        webview.create_window("manga2kindle", url, width=1180, height=860, min_size=(420, 600))
        webview.start()
    except Exception as exc:   # sem WebView2: usa o navegador e fica rodando até fechar o console
        logging.warning(f"Janela própria indisponível ({exc}); abrindo no navegador")
        webbrowser.open(url)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass


def fix_stdio(fallback: Path | None = None) -> None:
    """No .exe sem console, sys.stdout/stderr são None e qualquer print quebraria.
    Usa os canais herdados (quando o app chama o KCC, a saída vai para ele) ou um arquivo."""
    for name, fd in (("stdout", 1), ("stderr", 2)):
        if getattr(sys, name) is not None:
            continue
        stream = None
        try:
            stream = open(fd, "w", encoding="utf-8", errors="replace", closefd=False, buffering=1)
            stream.write("")
        except Exception:
            stream = None
        if stream is None:
            target = fallback or Path(os.devnull)
            stream = open(target, "a", encoding="utf-8", errors="replace", buffering=1)
        setattr(sys, name, stream)


def main() -> None:
    multiprocessing.freeze_support()
    fix_stdio()
    if len(sys.argv) > 1 and sys.argv[1] == "--kcc":
        run_kcc(sys.argv[2:])
        return
    url = f"http://127.0.0.1:{APP_PORT}/"
    if already_running():
        open_window(url)
        return
    data = data_dir()
    (data / "logs").mkdir(exist_ok=True)
    logging.basicConfig(filename=data / "logs" / "app.log", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    start_suwayomi(data)
    start_api(data)
    open_window(url)


if __name__ == "__main__":
    main()
