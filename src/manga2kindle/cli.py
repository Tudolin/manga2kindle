"""CLI: m2k <comando>. Rode `m2k --help` para a lista."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Optional

import typer
import yaml
from rich.console import Console
from rich.table import Table

from manga2kindle.config import MangaEntry, Secrets, load_config
from manga2kindle.orchestrator import Pipeline
from manga2kindle.pipeline.sender import send_to_kindle
from manga2kindle.suwayomi import SuwayomiClient

app = typer.Typer(help="Mihon/Keiyoushi → volume → upscale → KCC → Kindle", no_args_is_help=True)
ext_app = typer.Typer(help="Extensões (Keiyoushi)", no_args_is_help=True)
app.add_typer(ext_app, name="ext")
console = Console()

CONFIG_OPT = typer.Option(Path("config.yaml"), "--config", "-c", help="Arquivo de configuração")


def _client() -> SuwayomiClient:
    s = Secrets()
    c = SuwayomiClient(s.suwayomi_url, s.suwayomi_user, s.suwayomi_password)
    if not c.ping():
        console.print(f"[red]Suwayomi não respondeu em {s.suwayomi_url}. "
                      "Suba com `docker compose up -d` ou rode o release do Windows.[/]")
        raise typer.Exit(1)
    return c


# ---------------- setup / extensões ----------------
@app.command()
def setup(config: Path = CONFIG_OPT):
    """Configura o repositório Keiyoushi no Suwayomi e atualiza a lista de extensões."""
    cfg = load_config(config)
    with _client() as c:
        repos = c.set_extension_repos(cfg.suwayomi.extension_repos)
        exts = c.list_extensions()
    console.print(f"[green]Repositórios:[/] {repos}")
    console.print(f"[green]{len(exts)} extensões disponíveis.[/] Use `m2k ext search <nome>`.")


@ext_app.command("search")
def ext_search(query: str, lang: Optional[str] = typer.Option(None, help="ex.: pt-BR, en, all")):
    """Procura extensões pelo nome."""
    with _client() as c:
        exts = [e for e in c.list_extensions()
                if query.lower() in e["name"].lower() and (lang is None or e["lang"] == lang)]
    t = Table("pkgName", "Nome", "Idioma", "Versão", "Instalada")
    for e in exts:
        t.add_row(e["pkgName"], e["name"], e["lang"], e["versionName"],
                  "✓" if e["isInstalled"] else "")
    console.print(t)


@ext_app.command("install")
def ext_install(pkg_name: str):
    """Instala uma extensão pelo pkgName (ex.: eu.kanade.tachiyomi.extension.all.mangadex)."""
    with _client() as c:
        e = c.install_extension(pkg_name)
    console.print(f"[green]Instalada:[/] {e['name']}")


@ext_app.command("update-all")
def ext_update_all():
    """Atualiza todas as extensões instaladas que têm versão nova."""
    with _client() as c:
        for e in c.list_extensions():
            if e["isInstalled"] and e["hasUpdate"]:
                c.update_extension(e["pkgName"])
                console.print(f"↻ {e['name']}")


# ---------------- fontes e busca ----------------
@app.command()
def sources(lang: Optional[str] = typer.Option(None, help="Filtra por idioma (pt-BR, en...)")):
    """Lista as fontes das extensões instaladas."""
    with _client() as c:
        srcs = c.list_sources(lang)
    t = Table("ID", "Fonte", "Idioma")
    for s in srcs:
        t.add_row(str(s["id"]), s["displayName"], s["lang"])
    console.print(t)


@app.command()
def search(query: str, source: str = typer.Option(..., "--source", "-s", help="ID da fonte")):
    """Busca um mangá numa fonte e mostra o manga_id para usar nos outros comandos."""
    with _client() as c:
        results = c.search(source, query)
    t = Table("manga_id", "Título", "Autor")
    for m in results:
        t.add_row(str(m.id), m.title, m.author or "")
    console.print(t)


MAP_OPT = typer.Option(None, "--map", help='Volume→capítulos, ex.: --map "17=140-148"')
STRATEGY_OPT = typer.Option(None, help="auto | map | mangadex | chunk")


def _parse_map(items: Optional[list[str]]) -> Optional[dict[int, str]]:
    if not items:
        return None
    out = {}
    for it in items:
        v, _, rng = it.partition("=")
        out[int(v)] = rng
    return out


@app.command()
def volumes(manga_id: int, config: Path = CONFIG_OPT, strategy: Optional[str] = STRATEGY_OPT,
            chunk: Optional[int] = typer.Option(None, help="capítulos por volume no modo chunk"),
            map_: Optional[list[str]] = MAP_OPT):
    """Mostra como os capítulos serão agrupados em volumes."""
    cfg = load_config(config)
    entry = _entry(cfg, manga_id, strategy=strategy, chunk_size=chunk, volume_map=_parse_map(map_))
    p = Pipeline(cfg, Secrets())
    t = Table("Volume", "Capítulos", "Qtd", "Fechado", "Origem")
    for v in p.plan(entry):
        t.add_row(v.label, v.chapter_range, str(len(v.chapters)),
                  "✓" if v.complete else "…", v.source)
    console.print(t)


# ---------------- build / follow / watch ----------------
@app.command()
def build(manga_id: int, volume: list[int] = typer.Option(..., "--volume", "-v"),
          send: bool = typer.Option(True, help="--no-send só gera o EPUB"),
          force: bool = typer.Option(False, help="Refaz mesmo se já foi enviado"),
          map_: Optional[list[str]] = MAP_OPT, strategy: Optional[str] = STRATEGY_OPT,
          config: Path = CONFIG_OPT):
    """Baixa, compila, faz upscale, converte e envia volumes específicos."""
    cfg = load_config(config)
    entry = _entry(cfg, manga_id, strategy=strategy, volume_map=_parse_map(map_))
    p = Pipeline(cfg, Secrets())
    plan = {v.number: v for v in p.plan(entry)}
    for n in volume:
        if n not in plan:
            console.print(f"[yellow]Volume {n} não existe no plano.[/]")
            continue
        r = p.build_volume(entry, plan[n], send=send, force=force)
        for f in r.files:
            console.print(f"[green]✓[/] {f}")


@app.command()
def follow(manga_id: int, title: Optional[str] = None, scanlator: Optional[str] = None,
           webtoon: bool = False, start_volume: int = 1, config: Path = CONFIG_OPT):
    """Adiciona o mangá à biblioteca do Suwayomi e ao modo automático (config.yaml)."""
    with _client() as c:
        m = c.manga(manga_id)
        c.add_to_library(manga_id)
    data = yaml.safe_load(config.read_text(encoding="utf-8")) if config.exists() else {}
    data = data or {}
    mangas = [x for x in data.get("mangas") or [] if x.get("manga_id") != manga_id]
    mangas.append(MangaEntry(title=title or m.title, manga_id=manga_id, language=m.lang,
                             scanlator=scanlator, webtoon=webtoon,
                             start_volume=start_volume).model_dump(exclude_none=True))
    data["mangas"] = mangas
    config.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    console.print(f"[green]Acompanhando:[/] {title or m.title} ({m.source_name})")


@app.command("run-once")
def run_once(send: bool = True, config: Path = CONFIG_OPT):
    """Processa todos os mangás acompanhados uma vez (bom para o Agendador de Tarefas)."""
    Pipeline(load_config(config), Secrets()).run_once(send=send)


@app.command()
def watch(interval_min: int = typer.Option(360, help="Intervalo entre verificações"),
          config: Path = CONFIG_OPT):
    """Fica rodando e envia cada volume novo assim que ele fecha."""
    while True:
        Pipeline(load_config(config), Secrets()).run_once(send=True)
        console.print(f"Próxima verificação em {interval_min} min")
        time.sleep(interval_min * 60)


@app.command()
def doctor(config: Path = CONFIG_OPT, smtp: bool = typer.Option(True, help="Testa login SMTP")):
    """Verifica Suwayomi, KCC, Real-ESRGAN, MangaDex e o login do e-mail."""
    import shutil
    import smtplib
    import ssl
    import subprocess

    import httpx

    cfg = load_config(config)
    s = Secrets()
    ok = lambda b: "[green]OK[/]" if b else "[red]FALHOU[/]"  # noqa: E731
    t = Table("Item", "Status", "Detalhe")

    c = SuwayomiClient(s.suwayomi_url, s.suwayomi_user, s.suwayomi_password)
    up = c.ping()
    detail = s.suwayomi_url
    if up:
        try:
            srcs = c.list_sources()
            detail += f" — {len(srcs)} fontes instaladas"
        except Exception as exc:
            detail += f" — {exc}"
    t.add_row("Suwayomi", ok(up), detail)
    c.close()

    kcc = shutil.which(cfg.kcc.binary) or (cfg.kcc.binary if Path(cfg.kcc.binary).exists() else None)
    kd = "não encontrado"
    if kcc:
        out = subprocess.run([kcc, "--help"], capture_output=True, text=True).stdout
        kd = out.splitlines()[0] if out else kcc
        if cfg.kcc.profile not in out:
            kd += f" — perfil {cfg.kcc.profile} AUSENTE (atualize o KCC)"
    t.add_row("KCC", ok(bool(kcc) and "AUSENTE" not in kd), kd)

    esr = Path(cfg.upscale.binary).exists()
    t.add_row("Real-ESRGAN", ok(esr) if cfg.upscale.enabled else "desligado", str(cfg.upscale.binary))

    try:
        md = httpx.get("https://api.mangadex.org/ping", timeout=10).status_code == 200
    except Exception:
        md = False
    t.add_row("MangaDex (mapa de volumes)", ok(md), "opcional")

    if smtp:
        try:
            with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=15) as sm:
                sm.starttls(context=ssl.create_default_context())
                sm.login(s.smtp_user, s.smtp_password)
            t.add_row("SMTP", ok(True), f"{s.smtp_user} → {s.kindle_email}")
        except Exception as exc:
            t.add_row("SMTP", ok(False), str(exc)[:80])
    console.print(t)


@app.command()
def send(file: Path):
    """Envia um arquivo qualquer (EPUB/PDF) para o Kindle."""
    send_to_kindle(file, Secrets())


@app.command()
def history(manga_id: Optional[int] = None, config: Path = CONFIG_OPT):
    """Mostra o que já foi gerado/enviado."""
    p = Pipeline(load_config(config), Secrets())
    t = Table("manga_id", "Vol", "Parte", "Arquivo", "Enviado em")
    for row in p.state.history(manga_id):
        t.add_row(*[str(x or "") for x in row])
    console.print(t)


def _entry(cfg, manga_id: int, **overrides) -> MangaEntry:
    base = next((m for m in cfg.mangas if m.manga_id == manga_id), None)
    if base is None:
        with _client() as c:
            base = MangaEntry(title=c.manga(manga_id).title, manga_id=manga_id)
    clean = {k: v for k, v in overrides.items() if v is not None}
    if "strategy" in clean:
        clean["volume_strategy"] = clean.pop("strategy")
    return base.model_copy(update=clean)


if __name__ == "__main__":
    app()
