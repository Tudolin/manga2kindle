"""Gerenciar as fontes no Suwayomi: repositórios de extensões (como no Mihon) e extensões."""
from __future__ import annotations

from manga2kindle.suwayomi import SuwayomiClient

REPOS = "query { extensionStores { nodes { name indexUrl badgeLabel } } }"
ADD_REPO = "mutation($u: String!) { addExtensionStore(input: {indexUrl: $u}) { clientMutationId } }"
DEL_REPO = "mutation($u: String!) { removeExtensionStore(input: {indexUrl: $u}) { clientMutationId } }"
FETCH = """mutation { fetchExtensions(input: {}) { extensions {
  pkgName name lang versionName isInstalled hasUpdate isNsfw isObsolete iconUrl } } }"""
UPDATE = """mutation($pkg: String!, $patch: UpdateExtensionPatchInput!) {
  updateExtension(input: {id: $pkg, patch: $patch}) { extension { pkgName isInstalled hasUpdate } } }"""
SOURCES = "query { sources { nodes { id displayName lang isNsfw extension { pkgName } } } }"
SETTINGS = "mutation($s: PartialSettingsTypeInput!) { setSettings(input: {settings: $s}) { clientMutationId } }"


def repos(c: SuwayomiClient) -> list[dict]:
    return c.gql(REPOS)["extensionStores"]["nodes"]


def add_repo(c: SuwayomiClient, url: str) -> list[dict]:
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        raise ValueError("Cole o endereço completo do repositório (começa com https://)")
    c.gql(ADD_REPO, {"u": url})
    return repos(c)


def remove_repo(c: SuwayomiClient, url: str) -> list[dict]:
    c.gql(DEL_REPO, {"u": url})
    return repos(c)


def extensions(c: SuwayomiClient, show_nsfw: bool = False) -> list[dict]:
    exts = c.gql(FETCH)["fetchExtensions"]["extensions"]
    out = [e for e in exts if show_nsfw or not e["isNsfw"]]
    out.sort(key=lambda e: (not e["isInstalled"], not e["hasUpdate"], e["lang"], e["name"].lower()))
    return out


def change_extension(c: SuwayomiClient, pkg: str, action: str) -> dict:
    if action not in ("install", "uninstall", "update"):
        raise ValueError("Ação inválida")
    return c.gql(UPDATE, {"pkg": pkg, "patch": {action: True}})["updateExtension"]["extension"]


def apply_settings(c: SuwayomiClient, flaresolverr_url: str) -> None:
    """FlareSolverr (opcional) ajuda com fontes protegidas pelo Cloudflare."""
    url = (flaresolverr_url or "").strip()
    c.gql(SETTINGS, {"s": {"flareSolverrEnabled": bool(url), "flareSolverrUrl": url or "http://localhost:8191"}})
