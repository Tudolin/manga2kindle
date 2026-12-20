# manga2kindle

Baixa mangás pelas extensões do **Mihon**, monta os **volumes** (com a **capa original**),
converte com o **KCC** no tamanho exato da tela do seu Kindle e coloca no Kindle sozinho:
**MOBI pelo cabo**, em tela cheia e com **zoom por quadrinhos** nítido.

Dois jeitos de usar:

- **App para Windows**: instalador, roda tudo no seu PC, sem configurar nada na mão.
- **Servidor caseiro** (Docker): fila para várias pessoas, app web no celular e envio por e-mail.

> O app não vem com nenhuma fonte de mangá. Você adiciona um repositório de extensões, como no
> Mihon. Respeite os direitos autorais: leia o que você tem direito de ler. Livros só de domínio
> público (Project Gutenberg) ou arquivos seus.

---

## App para Windows

### Instalar

1. Baixe o `manga2kindle-setup-x.y.z.exe` em **[Releases](https://github.com/Tudolin/manga2kindle/releases)** e instale.
   Não precisa ser administrador. Já vêm junto:
   - [Suwayomi-Server](https://github.com/Suwayomi/Suwayomi-Server) com Java: o leitor das extensões do Mihon;
   - [Kindle Comic Converter (KCC)](https://github.com/ciromattia/kcc): o conversor;
   - [WebView2](https://developer.microsoft.com/microsoft-edge/webview2/) da Microsoft, só se faltar no seu Windows.
2. Instale o **[Kindle Previewer](https://kdp.amazon.com/pt_BR/help/topic/G202131170)** (grátis, da Amazon).
   Ele traz o `kindlegen`, que gera o MOBI. Por licença, ele não pode vir no instalador.
   O app encontra e usa o kindlegen sozinho.
3. Abra o manga2kindle. Na primeira vez ele abre em **Opções › Começar**, com o que falta.

### Primeiros passos no app

1. **Fontes:** em Opções › Fontes, adicione um repositório de extensões.
   O **[Keiyoushi](https://keiyoushi.github.io/)** está na lista de repositórios conhecidos, a um clique.
   Endereço, se quiser colar à mão:
   `https://raw.githubusercontent.com/keiyoushi/extensions/repo/index.min.json`.
   Depois instale as extensões que quiser, filtrando por idioma. São as mesmas do [Mihon](https://mihon.app/).
2. **Kindle:** em Opções › Kindle e conversão, escolha o modelo. Isso define o tamanho exato das páginas.
3. Ligue o Kindle no **cabo USB** e desbloqueie a tela.
4. No catálogo, abra um mangá, escolha a fonte e marque os volumes. Toque em **Colocar no Kindle**.
   O MOBI fica em `Documentos\manga2kindle` e é copiado para `documents\Mangas` no Kindle.
   Se o Kindle não estiver no cabo, o volume espera e vai quando você conectar.
5. No Kindle, abra o mangá, toque em **Aa** e ative a **visualização de quadrinhos**. Dois toques na página entram no zoom.

### Opções

| Onde | O quê |
|---|---|
| Fontes | repositórios (adicionar e remover), extensões (instalar, atualizar e remover), conteúdo adulto oculto por padrão |
| Kindle e conversão | destino padrão (cabo, e-mail, volume inteiro, CBZ), pasta no Kindle, cópia automática, zoom em alta qualidade, modelo do Kindle, sentido de leitura, corte de margens, páginas duplas, brilho, ampliar ou esticar, contraste, cores |
| Avançado | idiomas das fontes, [FlareSolverr](https://github.com/FlareSolverr/FlareSolverr) para sites com Cloudflare, espaço do cache, pré-carga, e-mail para o Send to Kindle |

**Envio sem cabo (opcional):** cadastre o remetente em
[amazon.com.br/myk](https://www.amazon.com.br/myk) › Preferências › Documentos pessoais › E-mails aprovados.
Use uma [senha de app do Gmail](https://myaccount.google.com/apppasswords).

Os dados do app ficam em `%LOCALAPPDATA%\manga2kindle`: banco, páginas baixadas, opções e logs.

### Gerar o instalador

O GitHub Actions gera o instalador (`.github/workflows/windows.yml`):

- a cada push na `main`, o `.exe` fica nos *Artifacts* da execução;
- ao criar uma tag `v1.2.3`, ele é publicado num *Release*.

Na mão, no Windows, com Python 3.12:

```powershell
pip install ".[server,desktop]" "KindleComicConverter @ git+https://github.com/ciromattia/kcc.git" pyinstaller
pyinstaller packaging/windows/manga2kindle.spec --noconfirm
# baixe o Suwayomi-Server para Windows e extraia em dist\manga2kindle\suwayomi
# baixe o MicrosoftEdgeWebview2Setup.exe em packaging\windows
iscc /DAppVersion=1.0.0 packaging\windows\installer.iss
```

Para rodar a partir do código: `python -m manga2kindle.desktop`.

---

## Servidor caseiro (Docker) + app no celular

```
Celular (app web instalável) ──Tailscale──► servidor :8300
                                              ├─ manga2kindle (FastAPI + fila + KCC)
                                              └─ Suwayomi (extensões do Mihon) ── fontes
```

- **Perfis:** cada pessoa informa o nome, o e-mail do Kindle, o modelo e o sentido de leitura.
- **Destinos:** Kindle por e-mail (EPUB, dividido em partes por causa do limite de anexo),
  volume inteiro para o [site do Send to Kindle](https://www.amazon.com/sendtokindle),
  CBZ para o celular, ou **MOBI pelo PC** (o programa `m2k_pc` converte no Windows e copia pelo cabo).
- **Extras:** biblioteca com progresso de leitura, capítulos lidos, idiomas por fonte, capas originais
  ([MangaDex](https://mangadex.org)), catálogo do [AniList](https://anilist.co) e livros do
  [Project Gutenberg](https://www.gutenberg.org).

```bash
cp deploy/docker-compose.yml docker-compose.yml
cp .env.example .env          # SMTP, M2K_BIND_IP, M2K_CACHE_HOST_DIR, M2K_EXTENSION_REPOS
mkdir -p data/app && cp deploy/config.server.yaml data/app/config.yaml
docker compose up -d --build
```

## Linha de comando

```powershell
pip install -e .[dev]
m2k ext search mangadex ; m2k ext install <pkgName>
m2k search "titulo" -s <source_id>
m2k volumes 12 ; m2k build 12 -v 1 -v 2
```

## Por que o Suwayomi?

As extensões do Mihon são APKs Android e não rodam direto no Python. O
[Suwayomi-Server](https://github.com/Suwayomi/Suwayomi-Server) executa essas mesmas extensões
e oferece uma API GraphQL, que é o que o manga2kindle usa.

Detalhes de código, filas e armadilhas: [ARCHITECTURE.md](ARCHITECTURE.md).
