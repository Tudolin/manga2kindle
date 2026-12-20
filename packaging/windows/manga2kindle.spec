# PyInstaller: gera dist/manga2kindle/manga2kindle.exe (pasta, não arquivo único: abre mais rápido)
# Uso (na raiz do repositório):  pyinstaller packaging/windows/manga2kindle.spec --noconfirm
import importlib.util
import os
from PyInstaller.utils.hooks import collect_all

datas, binaries, hiddenimports = [], [], []
for pkg in ("manga2kindle", "kindlecomicconverter", "webview", "uvicorn", "mozjpeg_lossless_optimization",
            "pillow_jxl", "pymupdf", "fitz", "psutil", "natsort", "slugify", "mobi", "clr_loader", "pythonnet"):
    if importlib.util.find_spec(pkg) is None:
        continue
    d, b, h = collect_all(pkg)
    datas += d; binaries += b; hiddenimports += h

# tela do app (HTML/JS/CSS/ícones): sempre junto, mesmo sem o pacote instalado via pip
datas.append((os.path.join(SPECPATH, "..", "..", "src", "manga2kindle", "server", "static"),
              os.path.join("manga2kindle", "server", "static")))

a = Analysis(
    [os.path.join(SPECPATH, "entry.py")],
    pathex=[os.path.join(SPECPATH, "..", "..", "src")],
    datas=datas,
    binaries=binaries,
    hiddenimports=hiddenimports + ["uvicorn.logging", "uvicorn.loops.auto", "uvicorn.protocols.http.auto",
                                   "uvicorn.lifespan.on", "multipart", "python_multipart"],
    excludes=["PySide6", "shiboken6", "tkinter", "matplotlib", "IPython", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="manga2kindle", icon=os.path.join(SPECPATH, "icon.ico"),
          console=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="manga2kindle", upx=False)
