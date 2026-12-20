"""Configuração: segredos no .env (prefixo M2K_) e comportamento no config.yaml."""
from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict



class Secrets(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="M2K_", env_file=".env", extra="ignore")

    suwayomi_url: str = "http://localhost:4567"
    suwayomi_user: str | None = None
    suwayomi_password: str | None = None

    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    kindle_email: str = ""


class Paths(BaseModel):
    work_dir: Path = Path("./data/work")
    output_dir: Path = Path("./data/output")
    state_db: Path = Path("./data/state.sqlite")


class SuwayomiCfg(BaseModel):
    # repositórios de extensões (como no Mihon); vazio = configure no Suwayomi ou nas Opções do app
    extension_repos: list[str] = []
    request_delay_s: float = 0.4
    page_concurrency: int = 4


VolumeStrategy = Literal["auto", "map", "mangadex", "chunk"]


class VolumesCfg(BaseModel):
    strategy: VolumeStrategy = "auto"
    chunk_size: int = 10
    only_complete: bool = True


class UpscaleCfg(BaseModel):
    enabled: bool = True
    binary: Path = Path("./tools/realesrgan/realesrgan-ncnn-vulkan.exe")
    model: str = "realesrgan-x4plus-anime"
    scale: int = 4
    # resolução do Paperwhite 12ª geração (perfil KPW6)
    target_width: int = 1272
    target_height: int = 1696
    # só faz upscale se a página precisar crescer mais que isso para caber na tela
    min_gain: float = 1.15
    gpu_id: int = 0
    tile: int = 0


class KccCfg(BaseModel):
    binary: str = "kcc-c2e"
    profile: str = "KPW6"
    format: str = "EPUB"
    manga_mode: bool = True
    language: str = "pt-BR"
    extra_args: list[str] = ["--upscale", "--cropping=2", "--splitter=0", "--mozjpeg"]


class SendCfg(BaseModel):
    enabled: bool = True
    max_attachment_mb: float = 18


class MangaEntry(BaseModel):
    title: str
    manga_id: int
    language: str | None = None
    scanlator: str | None = None
    volume_strategy: VolumeStrategy | None = None
    chunk_size: int | None = None
    # volume → capítulos, ex.: {17: "140-148"}. Tem prioridade sobre tudo.
    volume_map: dict[int, str] | None = None
    mangadex_id: str | None = None   # força a série certa no MangaDex
    # auto = detecta páginas fatiadas em faixas e usa o modo webtoon do KCC
    webtoon: bool | Literal["auto"] = "auto"
    start_volume: int = 1


class AppConfig(BaseModel):
    paths: Paths = Field(default_factory=Paths)
    suwayomi: SuwayomiCfg = Field(default_factory=SuwayomiCfg)
    volumes: VolumesCfg = Field(default_factory=VolumesCfg)
    upscale: UpscaleCfg = Field(default_factory=UpscaleCfg)
    kcc: KccCfg = Field(default_factory=KccCfg)
    send: SendCfg = Field(default_factory=SendCfg)
    mangas: list[MangaEntry] = Field(default_factory=list)

    def ensure_dirs(self) -> None:
        for p in (self.paths.work_dir, self.paths.output_dir, self.paths.state_db.parent):
            p.mkdir(parents=True, exist_ok=True)


def load_config(path: Path = Path("config.yaml")) -> AppConfig:
    data = {}
    if path.exists():
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    cfg = AppConfig.model_validate(data)
    cfg.ensure_dirs()
    return cfg
