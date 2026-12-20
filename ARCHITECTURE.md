# Arquitetura do manga2kindle

Guia para quem vai mexer no código, inclusive modelos de IA. Leia antes de mudar
qualquer coisa. Para instalar e usar, veja o `README.md`.

## O que o sistema faz

Duas formas, com o mesmo código:

- **Servidor caseiro:** app web instalável no celular onde cada pessoa escolhe um
  mangá ou livro e recebe no Kindle (por e-mail, Send to Kindle) ou baixa no
  celular. Pensado para máquinas modestas (ex.: i3, 8 GB, sem GPU), acessado pela Tailscale.
- **App do PC (Windows, `M2K_LOCAL=1`):** `desktop.py` sobe Suwayomi + API + janela
  (WebView2) no próprio PC, uma pessoa só, sem login. Entrega padrão: MOBI (KCC +
  kindlegen do Kindle Previewer, com `--hq`) copiado para o Kindle pelo cabo (MTP).

```
Celular (app web) ──Tailscale/HTTPS──► manga2kindle (FastAPI, porta 8300)
                                         ├─ fila de mangás  (worker.py)
                                         ├─ fila de livros  (bookworker.py)
                                         ├─ pré-carga       (prefetch.py)
                                         └─ SQLite /data/server.sqlite
                                              │
               Suwayomi-Server (extensões do Mihon/Keiyoushi) ── sites das fontes
               AniList (catálogo de mangás) · MangaDex (mapa de volumes)
               Project Gutenberg (livros) · MyAnimeList · Open Library
               Gmail SMTP ──► e-mail @kindle.com da pessoa
```

## Mapa dos arquivos

### Núcleo (também usado pela CLI `m2k`)
| Arquivo | Papel |
|---|---|
| `config.py` | Segredos do `.env` (prefixo `M2K_`, classe `Secrets`) e comportamento do `config.yaml` (classe `AppConfig`). |
| `suwayomi/client.py` | Cliente GraphQL do Suwayomi: extensões, fontes, busca, capítulos, URLs das páginas. |
| `suwayomi/queries.py` | Todas as queries GraphQL. Se o schema do Suwayomi mudar, ajuste só aqui. |
| `pipeline/downloader.py` | Baixa as páginas de um capítulo. Mantém JPEG/PNG/WEBP originais. Marca `.done` na pasta do capítulo. |
| `pipeline/volumes.py` | Agrupa capítulos em volumes: mapa manual > "Vol.X" no nome > MangaDex > blocos de N. |
| `pipeline/layout.py` | Detecta páginas fatiadas em faixas (usa o modo webtoon do KCC). |
| `pipeline/compiler.py` | Monta a pasta do volume para o KCC (reduz páginas gigantes em paralelo) e divide em partes equilibradas (`split_by_weight`). |
| `pipeline/kcc.py` | Chama o `kcc-c2e`. Tenta de novo com corte mais simples se falhar. Pode ser cancelado (`on_tick` devolve True). |
| `pipeline/sender.py` | Envia o arquivo por SMTP ao e-mail do Kindle. |
| `pipeline/upscale.py` | Real-ESRGAN (só no PC com GPU; no servidor sem GPU fica desligado). |
| `mangadex.py` | Mapa oficial volume → capítulos (cache de 7 dias). |
| `cli.py`, `orchestrator.py`, `state.py` | CLI `m2k` para uso no PC. O servidor não usa. |

### Servidor (`src/manga2kindle/server/`)
| Arquivo | Papel |
|---|---|
| `app.py` | Todas as rotas da API e o app web estático. Cria os singletons `DBI`, `WORKER`, `BOOKS`, `CATALOG`, `PREFETCH`. |
| `db.py` | SQLite com lock. Tabelas, migração automática de colunas (`_migrate`) e funções de acesso. |
| `worker.py` | Fila de mangás em duas etapas, com cache no HD externo. |
| `bookworker.py` | Fila de livros (rápida, uma thread). |
| `gutenberg.py` | Catálogo do Gutenberg em SQLite FTS5 local, populares, capas e download do EPUB. |
| `sources.py` | Procura um mangá nas fontes instaladas, mostra capítulos/completude e testa se a fonte entrega páginas. Guarda o histórico de cada fonte. |
| `prefetch.py` | Em segundo plano, vincula uma fonte que funciona aos ~140 mangás populares. Só roda com a fila vazia. |
| `anilist.py` | Catálogo de mangás (busca, em alta, populares, detalhes). Cache de 1 h. |
| `integrations.py` | Importação do MyAnimeList (lista pública, precisa de `M2K_MAL_CLIENT_ID`) e da Open Library. |
| `kccopts.py` | Ajustes do KCC por perfil (corte, páginas duplas, brilho, qualidade…). |
| `static/` | App web sem framework: `index.html`, `app.js` (rotas por hash), `style.css`, `sw.js`, `manifest.webmanifest`, ícones. |

## Dados (SQLite `/data/server.sqlite`)

- **users:** perfil (nome, `kindle_email`, `kindle_model` = perfil do KCC, `rtl`, `kcc_opts` em JSON, `mal_username`, `ol_username`). O login é um `token` aleatório guardado no `localStorage` e enviado no cabeçalho `X-Token`.
- **series:** um mangá do catálogo (`anilist_id`) vinculado a uma fonte (`suwayomi_id`, `source_name`). `volume_map` (JSON) força o agrupamento. Compartilhado entre todos.
- **jobs:** pedidos de mangá. `chapter_ids` (JSON), `delivery` (kindle | phone | both | usb), `status`, `pct`, `progress` (texto da tela), `files` (JSON com caminhos absolutos).
- **books / book_jobs:** livros (Gutenberg ou upload, com `owner_id`) e os pedidos deles.
- **favorites:** `(user_id, kind, ref)`. `ref` de mangá = id do AniList; de livro = `g<id>` (Gutenberg), `u<id>` (upload) ou `ol:<obra>` (Open Library, só lembrete). `note`/`progress` vêm do MAL.

Para adicionar coluna: coloque em `SCHEMA` e também em `wanted` dentro de `DB._migrate`, para bancos já existentes.

## Fila de mangás (`worker.py`)

```
queued ─(2 threads de download)─► downloaded ─(1 thread de conversão)─► done
          │  "Celular": monta o CBZ e termina      │ KCC (usa os 4 núcleos) + envio
```
- **Fila justa:** `DB.claim` escolhe primeiro quem tem menos pedidos em andamento.
- **Cancelar:** o status vira `cancelled`. Os passos chamam `check()`/`step()`, que levantam `Stop`; o KCC é morto pelo `ticker`.
- **Cache (`M2K_CACHE_DIR=/cache`, HD externo exFAT):**
  - `raw/<mangá>/s<id-fonte>/Ch NNNN/` páginas originais, mais `chapters.json` (id do capítulo → pasta);
  - `kindle/<chave>/*.epub` com a chave = hash(capítulos, modelo, rtl, args do KCC, limite);
  - `phone/<chave>/*.cbz`; `books/`; `uploads/`; `stats.json` (MB por página, aprendido);
  - `source_health.json` (fontes que funcionaram/falharam).
  - Limite `M2K_CACHE_GB` (250). Sai primeiro o que foi usado há mais tempo.
- **Divisão:** o Gmail aceita até 25 MB por e-mail, ou seja, 18 MB de arquivo (`send.max_attachment_mb`). O worker estima o tamanho pelo `stats.json`, já converte em partes e, se uma parte estourar, refaz a divisão do restante. `delivery=usb` não divide nem envia.
- **Reinício:** os pedidos em andamento voltam para a fila (`reset_running`). Os arquivos já enviados não são reenviados (estão em `files`).

## Fila de livros (`bookworker.py`)

Gutenberg: baixa `epub3.images` (ou `epub.noimages` se passar do limite). Upload:
usa o arquivo salvo. MOBI/AZW3 → EPUB com a biblioteca `mobi`. EPUB, PDF, DOCX,
RTF, TXT e HTML vão direto (a Amazon aceita).

## App web (`static/app.js`)

- **Rotas:** `#/` catálogo (abas Mangás/Livros), `#/busca`, `#/m/<anilist_id>`, `#/l/<ref>`, `#/pedidos`, `#/perfil`. Sem token aparece o cadastro (`welcome`).
- **Chamadas:** sempre por `api(path, {method, body})`, que trata erro de rede, 401 e mensagens em português. Downloads usam `?t=<token>` na URL.
- **Visual:** papel de e-ink com quadros de mangá. Cores em `:root` no `style.css`. O vermelho `--hanko` é só para o botão de envio e alertas. Fontes Dela Gothic One (títulos) e Zen Kaku Gothic New (texto).
- **Textos:** português do Brasil, frases curtas, sempre "para" (nunca "pra"). Erros dizem o que aconteceu e o que fazer.

## Regras e armadilhas conhecidas

- **Não use `--hq` no KCC:** dobra o tamanho do EPUB.
- **Não converta páginas para PNG:** um volume chegou a quase 1 GB. Mantenha o formato original.
- **Não descarte imagens pequenas:** algumas fontes fatiam a página em faixas, e as faixas são conteúdo.
- **Fontes atrás de Cloudflare** podem falhar mesmo com o FlareSolverr. O vínculo testa uma página antes de aceitar.
- **Caminhos do Suwayomi** (`/api/v1/...`) são internos. Para o celular, passe pelo servidor (ex.: `/api/thumb/{id}`).
- **O i3 é lento:** nada pesado em rotas HTTP (use a fila). Rotas que consultam fontes têm tempo limite.
- **HD exFAT:** sem dono/permissões nem links. Pastas com muitos arquivos minúsculos desperdiçam espaço (cluster de 128 KB).
- **Segredos** ficam só no `.env` (fora do git). Nunca escreva senha ou token em código ou log.
- **Livros só de fontes legais:** domínio público (Gutenberg) ou arquivos que a própria pessoa enviou. Não integrar bibliotecas piratas (Anna's Archive, LibGen, Z-Library ou APIs que as usam).

## Como trabalhar

1. Mudanças pequenas e de um assunto só. Diga quais arquivos vai tocar.
2. Rotas novas em `app.py` usam `Depends(current_user)` e respondem erros com `HTTPException(código, "mensagem em português")`.
3. Trabalho demorado (rede, KCC, conversão) vai para um worker, nunca direto na rota.
4. Rode os testes: `pytest -q`. Ao mexer em `volumes.py`, `compiler.py` ou `kccopts.py`, acrescente um teste em `tests/`.
5. Teste local do servidor (sem Suwayomi):
   ```bash
   M2K_PREFETCH=0 M2K_CONFIG=config.yaml M2K_CACHE_DIR=/tmp/m2k uvicorn manga2kindle.server.app:app --port 8399
   ```
6. Antes de publicar, confira se não há pedido em andamento (`/api/health` mostra a fila), porque reconstruir reinicia o container.

### Publicar num servidor
```bash
# copie o projeto para <pasta>/project no servidor (scp/rsync), depois:
cd <pasta> && docker compose up -d --build app
docker logs -f manga2kindle
```
Arquivos na pasta: `docker-compose.yml` (cópia de `deploy/docker-compose.yml`),
`.env` (com `M2K_BIND_IP` e `M2K_CACHE_HOST_DIR`), `data/app/config.yaml`
(cópia de `deploy/config.server.yaml`), `project/`.
HTTPS pela Tailscale: `sudo tailscale serve --bg --https=<porta> http://127.0.0.1:8300`.

## App do PC (Windows)

| Arquivo | Papel |
|---|---|
| `desktop.py` | Lançador: pasta de dados em `%LOCALAPPDATA%\manga2kindle`, Suwayomi (portas 47901), API (47900), janela pywebview; `manga2kindle.exe --kcc …` roda o KCC empacotado. |
| `server/local.py` | Modo local: `settings.json`, achar/copiar o kindlegen do Kindle Previewer, Kindle no cabo (letra de unidade ou MTP via PowerShell), fila de pendentes. |
| `server/sourcesadmin.py` | Repositórios e extensões do Suwayomi (tela Opções › Fontes). |
| `packaging/windows/` | `manga2kindle.spec` (PyInstaller), `installer.iss` (Inno Setup), `antes_de_usar.txt`, ícone. |
| `.github/workflows/windows.yml` | Gera o instalador (baixa o Suwayomi para Windows + Java se faltar + WebView2) e publica no Release ao criar tag `v*`. |

Entrega `mobi` em `worker.convert_stage` → `deliver_mobi`. O `pc` (programa
`m2k_pc` separado, para o servidor caseiro) segue existindo.

## Receitas comuns

- **Novo campo no perfil:** coluna em `db.py` (SCHEMA + `_migrate`) → `ProfileIn`/`public_user` em `app.py` → `profileForm` e `readProfile` em `app.js`.
- **Novo destino de entrega:** validar em `create_request`/`book_request` → tratar em `worker.convert_stage`/`bookworker.process` → `DEST` e opções no `app.js`.
- **Nova fonte de livros (legal):** módulo como `gutenberg.py` (busca, item, download) → ramo em `_resolve_book` e em `bookworker.process` → cartão com `kind: "book"` e `id` com prefixo próprio.
- **Ajuste novo do KCC:** `kccopts.DEFAULTS`/`apply` → `advanced()` e `readProfile` em `app.js`.
- **Nova extensão de mangá:** não precisa de código: `docker exec manga2kindle m2k ext search <nome>` e `m2k ext install <pkgName>`.
