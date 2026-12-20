/* Mangá Kindle — app web (sem framework). Rotas por hash. */
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const view = $("#view");
const tabs = $("#tabs");
const store = {
  get token() { try { return localStorage.getItem("m2k_token") || ""; } catch { return ""; } },
  set token(v) { try { v ? localStorage.setItem("m2k_token", v) : localStorage.removeItem("m2k_token"); } catch {} },
};
let CONFIG = null;
let ME = null;
let pollTimer = null;

const retryBox = (msg, fn) => {
  const id = "r" + Math.random().toString(36).slice(2);
  setTimeout(() => { const b = document.getElementById(id); if (b) b.onclick = fn; });
  return `<div class="empty"><p class="error" style="margin-top:0">${esc(msg)}</p><button class="btn" id="${id}">Tentar de novo</button></div>`;
};
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function api(path, opts = {}) {
  let res;
  try {
    res = await fetch(path, {
      ...opts,
      headers: { "Content-Type": "application/json", "X-Token": store.token, ...(opts.headers || {}) },
      body: opts.body ? JSON.stringify(opts.body) : undefined,
    });
  } catch {
    throw new Error(CONFIG && CONFIG.local ? "O app não respondeu. Se acabou de abrir, espere alguns segundos e tente de novo."
      : "Sem resposta do servidor. Confira se a Tailscale está ligada no celular e tente de novo.");
  }
  if (res.status === 401) { store.token = ""; ME = null; location.hash = "#/"; route(); throw new Error("Configure seu perfil"); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = data.detail;
    // sem explicação do servidor: 502/504 costumam ser fila cheia (servidor caseiro)
    if (!d && (res.status === 502 || res.status === 504)) throw new Error(CONFIG && CONFIG.local
      ? "O app demorou para responder. Tente de novo em instantes." : "O servidor está ocupado convertendo um pedido. Tente de novo em instantes.");
    const msg = Array.isArray(d) ? d.map((x) => x.msg.replace(/^Value error, /, "")).join(". ") : d || `Erro ${res.status}`;
    throw new Error(msg);
  }
  return data;
}

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("on");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.remove("on"), 2800);
}

function setTab(name) {
  tabs.hidden = !name;
  document.body.classList.toggle("bare", !name);
  tabs.querySelectorAll("a").forEach((a) => {
    if (a.dataset.tab === name) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  });
}

function coverCard(m) {
  const book = m.kind === "book";
  const unavailable = book && m.available === false;
  const href = unavailable ? "" : `href="${book ? `#/l/${encodeURIComponent(m.id)}` : `#/m/${m.id}`}"`;
  return `<a class="cover${unavailable ? " off" : ""}" ${href}>
    <div class="art">${m.cover ? `<img loading="lazy" src="${esc(m.cover)}" alt="" onerror="this.remove()">` : `<span class="ph">${esc(m.title)}</span>`}
    ${m.in_library ? `<span class="tag">Pronto</span>` : ""}</div>
    <div class="t">${esc(m.title)}</div>
    ${book && m.author ? `<div class="a">${esc(m.author)}</div>` : ""}
    ${m.total && m.read ? `<div class="prog" role="progressbar" aria-label="Progresso de leitura" aria-valuemin="0" aria-valuemax="${m.total}" aria-valuenow="${Math.min(m.read, m.total)}"><i style="width:${Math.min(100, Math.round(m.read / m.total * 100))}%"></i></div>` : ""}
    ${m.note ? `<div class="a">${esc(m.note)}</div>` : ""}</a>`;
}

function favButton(kind, ref, title, cover, on) {
  const id = "f" + Math.random().toString(36).slice(2);
  setTimeout(() => {
    const b = document.getElementById(id);
    if (!b) return;
    b.onclick = async () => {
      const now = b.getAttribute("aria-pressed") === "true";
      try {
        if (now) await api(`/api/favorites/${kind}/${encodeURIComponent(ref)}`, { method: "DELETE" });
        else await api("/api/favorites", { method: "POST", body: { kind, ref: String(ref), title, cover } });
        b.setAttribute("aria-pressed", String(!now));
        b.querySelector("span").textContent = now ? "Favoritar" : "Favorito";
        toast(now ? "Tirado dos favoritos" : "Adicionado aos favoritos");
      } catch (e) { toast(e.message); }
    };
  });
  return `<button class="fav" id="${id}" aria-pressed="${!!on}"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 20s-7-4.4-9-8.6C1.6 8.3 3.5 5 6.8 5c2 0 3.4 1.1 4.2 2.4h2C13.8 6.1 15.2 5 17.2 5c3.3 0 5.2 3.3 3.8 6.4C19 15.6 12 20 12 20z"/></svg><span>${on ? "Favorito" : "Favoritar"}</span></button>`;
}

function profileForm(u = {}, submitLabel = "Continuar") {
  const models = Object.entries(CONFIG.models).map(([k, v]) =>
    `<option value="${k}" ${(u.kindle_model || "KPW6") === k ? "selected" : ""}>${esc(v)}</option>`).join("");
  return `<form id="pf" novalidate>
    <label for="f-name">Seu nome</label>
    <input id="f-name" name="name" autocomplete="given-name" required maxlength="40" value="${esc(u.name)}">
    <label for="f-email">E-mail do seu Kindle${CONFIG.local ? " (opcional)" : ""}
      <span class="hint">${CONFIG.local ? "Só para enviar sem cabo. " : ""}No Kindle: Configurações › Sua conta › E-mail do Send to Kindle. Termina em @kindle.com.</span></label>
    <input id="f-email" name="kindle_email" type="email" inputmode="email" autocomplete="off" autocapitalize="off"
      spellcheck="false" placeholder="nome_abc123@kindle.com" ${CONFIG.local ? "" : "required"} value="${esc(u.kindle_email)}">
    <label for="f-model">Modelo do Kindle
      <span class="hint">Define o tamanho exato das páginas. Está em Configurações › Opções do dispositivo › Informações do dispositivo.</span></label>
    <select id="f-model" name="kindle_model">${models}</select>
    <fieldset class="langs"><legend>Idiomas em que você lê
      <span class="hint">A escolha de fontes mostra primeiro esses idiomas, na ordem marcada.</span></legend>
      ${Object.entries(CONFIG.langs || {}).map(([k, v]) => `<label class="switch"><input type="checkbox" name="lang" value="${k}" ${(u.langs || ["pt-br", "en"]).includes(k) ? "checked" : ""}><span>${esc(v)}</span></label>`).join("")}
    </fieldset>
    <label class="switch"><input type="checkbox" name="rtl" ${u.rtl === false ? "" : "checked"}>
      <span>Ler da direita para a esquerda, como mangá japonês<span class="hint">Desmarque para manhwa e quadrinhos ocidentais.</span></span></label>
    ${advanced(u.kcc_opts || CONFIG.kcc_defaults)}
    <p class="error" id="pf-err" hidden></p>
    <button class="btn ink block" style="margin-top:18px">${submitLabel}</button>
  </form>`;
}

function advanced(o) {
  const ch = CONFIG.kcc_choices;
  const sel = (name, opts, cur) => `<select name="k_${name}" id="k-${name}">${opts.map(([v, t]) =>
    `<option value="${v}" ${String(cur) === String(v) ? "selected" : ""}>${esc(t)}</option>`).join("")}</select>`;
  const chk = (name, label, hint) => `<label class="switch"><input type="checkbox" name="k_${name}" ${o[name] ? "checked" : ""}>
    <span>${label}<span class="hint">${hint}</span></span></label>`;
  return `<details class="adv"><summary>Ajustes da conversão</summary>
    <p class="hint">Já vem no ponto certo para o seu modelo. Mude só se algo estiver estranho no Kindle.</p>
    <label for="k-cropping">Bordas da página</label>${sel("cropping", Object.entries(ch.cropping), o.cropping)}
    <label for="k-splitter">Páginas duplas</label>${sel("splitter", Object.entries(ch.splitter), o.splitter)}
    <label for="k-gamma">Brilho dos tons de cinza
      <span class="hint">Se o mangá aparecer escuro demais, escolha um valor mais claro.</span></label>
    ${sel("gamma", [["auto", "Automático"], ["0.8", "Mais escuro"], ["1.0", "Original"], ["1.2", "Um pouco mais claro"], ["1.5", "Bem mais claro"]], o.gamma)}
    <label for="k-jpeg_quality">Qualidade das imagens
      <span class="hint">Mais qualidade deixa o arquivo maior e o envio mais lento.</span></label>
    ${sel("jpeg_quality", [["70", "Arquivo menor"], ["80", "Equilibrada"], ["90", "Máxima"]], o.jpeg_quality)}
    ${chk("upscale", "Ampliar páginas pequenas até a tela", "Scans em baixa resolução passam a ocupar a tela toda.")}
    ${chk("stretch", "Esticar para preencher a tela", "Remove faixas brancas, mas deforma um pouco o desenho.")}
    ${chk("autocontrast", "Contraste automático", "Deixa o preto mais preto. Desligue se o scan já for bem contrastado.")}
    ${chk("forcecolor", "Manter as cores", "Só para Kindle Colorsoft. Nos outros, o arquivo fica maior sem ganho.")}
  </details>`;
}

function readProfile(form) {
  const f = new FormData(form);
  const k = {
    cropping: +f.get("k_cropping"), splitter: +f.get("k_splitter"), gamma: f.get("k_gamma"),
    jpeg_quality: +f.get("k_jpeg_quality"), upscale: f.get("k_upscale") === "on", stretch: f.get("k_stretch") === "on",
    autocontrast: f.get("k_autocontrast") === "on", forcecolor: f.get("k_forcecolor") === "on",
  };
  const langs = f.getAll("lang");
  return { name: f.get("name"), kindle_email: f.get("kindle_email"), kindle_model: f.get("kindle_model"), rtl: f.get("rtl") === "on", kcc_opts: k, langs: langs.length ? langs : ["pt-br", "en"] };
}

// ---------------- telas ----------------
function welcome(step = 1, draft = {}) {
  setTab(null);
  if (step === 1) {
    view.innerHTML = `<section class="welcome">
      <ol class="steps" aria-label="Passo 1 de 2"><li class="on"></li><li></li></ol>
      <h1>Mangá direto no seu Kindle</h1>
      <p class="muted">Escolha o mangá, marque os volumes e eles chegam no Kindle já no tamanho da tela. Primeiro, conte quem você é e qual Kindle usa.</p>
      <div class="panel">${profileForm(draft)}</div></section>`;
    $("#pf").onsubmit = (e) => {
      e.preventDefault();
      const p = readProfile(e.target);
      const err = $("#pf-err");
      if (!p.name.trim()) { err.hidden = false; err.textContent = "Escreva seu nome."; return; }
      if (!/@(free\.)?kindle\.com$/i.test(p.kindle_email.trim())) { err.hidden = false; err.textContent = "Use o e-mail do Kindle, que termina em @kindle.com."; return; }
      welcome(2, p);
    };
    return;
  }
  view.innerHTML = `<section class="welcome">
    <ol class="steps" aria-label="Passo 2 de 2"><li class="on"></li><li class="on"></li></ol>
    <h1>Libere o envio na Amazon</h1>
    <p>A Amazon só entrega no seu Kindle arquivos de remetentes aprovados. Faça isso uma vez:</p>
    <div class="panel">
      <p><b>1.</b> Abra <a href="https://www.amazon.com.br/myk" target="_blank" rel="noopener">amazon.com.br/myk</a> e entre na sua conta.</p>
      <p><b>2.</b> Vá em Preferências › Configurações de documentos pessoais › Lista de e-mails aprovados.</p>
      <p><b>3.</b> Adicione este endereço:</p>
      <div class="copy"><code id="sender">${esc(CONFIG.sender)}</code><button class="btn" id="cp" type="button">Copiar</button></div>
    </div>
    <p class="error" id="w-err" hidden></p>
    <button class="btn ink block" id="done">Já adicionei, criar meu perfil</button>
    <p style="margin-top:12px"><button class="linkbtn" id="backstep">Voltar e corrigir meus dados</button></p></section>`;
  $("#cp").onclick = async () => { try { await navigator.clipboard.writeText(CONFIG.sender); toast("Endereço copiado"); } catch { toast("Selecione e copie o endereço"); } };
  $("#backstep").onclick = () => welcome(1, draft);
  $("#done").onclick = async (e) => {
    e.target.disabled = true;
    try {
      const r = await api("/api/users", { method: "POST", body: draft });
      store.token = r.token; ME = r.user;
      location.hash = "#/"; route();
      toast(`Tudo pronto, ${ME.name}`);
    } catch (err) {
      const w = $("#w-err"); w.hidden = false; w.textContent = err.message; e.target.disabled = false;
    }
  };
}

function ago(sec) {
  if (!sec) return "";
  const d = Math.floor((Date.now() / 1000 - sec) / 86400);
  if (d < 1) return "atualizada hoje";
  if (d < 2) return "atualizada ontem";
  if (d < 31) return `atualizada há ${d} dias`;
  if (d < 365) return `atualizada há ${Math.floor(d / 30)} ${Math.floor(d / 30) === 1 ? "mês" : "meses"}`;
  return `sem atualização há ${Math.floor(d / 365)} ${Math.floor(d / 365) === 1 ? "ano" : "anos"}`;
}
const num = (n) => String(n).replace(".", ",");
function srcFacts(s) {
  if (s.blocked) return `<span class="facts-line warn">Bloqueando downloads agora</span>`;
  if (s.chapters_error) return `<span class="facts-line">Não respondeu a tempo</span>`;
  if (s.count == null) return "";
  if (!s.count) return `<span class="facts-line warn">Nenhum capítulo</span>`;
  const range = s.first === s.last ? `cap. ${num(s.first)}` : `caps. ${num(s.first)} a ${num(s.last)}`;
  let status = "";
  if (s.complete) status = `<span class="badge">Completa</span>`;
  else if (s.reference) status = `<span class="badge open">Até o ${num(s.last)} de ${num(s.reference)}</span>`;
  const gaps = s.missing ? ` · <span class="warn">faltam ${s.missing} no meio</span>` : "";
  const meta = [s.updated ? ago(s.updated) : "", s.proven ? "já baixou aqui sem problemas" : ""].filter(Boolean).join(" · ");
  return `<span class="facts-line">${status} ${s.count} capítulos · ${range}${gaps}</span>
    ${meta ? `<span class="facts-line muted">${meta}</span>` : ""}`;
}

let homeKind = "manga";
async function home() {
  setTab("home");
  view.innerHTML = `<div class="top"><h1>Catálogo</h1><span class="who">Olá, ${esc(ME.name)}</span></div>
    <div class="kind" role="group" aria-label="Tipo">
      <button data-k="manga" aria-pressed="${homeKind === "manga"}">Mangás</button>
      <button data-k="books" aria-pressed="${homeKind === "books"}">Livros</button></div>
    <div id="home-body"><div class="grid">${'<div class="cover"><div class="art skeleton"></div></div>'.repeat(6)}</div></div>`;
  view.querySelectorAll(".kind button").forEach((b) => b.onclick = () => { homeKind = b.dataset.k; home(); });
  const body = $("#home-body");
  if (homeKind === "books") return booksHome(body);
  try {
    const d = await api("/api/home");
    body.innerHTML = `
      <h2>Minha biblioteca</h2>
      ${d.favorites.length ? `<div class="shelf">${d.favorites.map(coverCard).join("")}</div>`
        : `<p class="muted small">Toque em “Favoritar” num mangá para ele aparecer aqui, com o quanto você já leu.</p>`}
      <h2>Prontos para enviar</h2>
      ${d.library.length ? `<div class="shelf">${d.library.map(coverCard).join("")}</div>`
        : `<div class="empty"><h3>O catálogo ainda está sendo preparado</h3><p class="muted small">O servidor está procurando fontes para os mangás populares. Enquanto isso, abra qualquer mangá abaixo ou use a busca.</p></div>`}
      ${d.trending.length ? `<h2>Em alta</h2><div class="grid">${d.trending.map(coverCard).join("")}</div>` : ""}
      ${d.popular.length ? `<h2>Mais lidos de todos os tempos</h2><div class="grid">${d.popular.map(coverCard).join("")}</div>` : ""}`;
  } catch (e) { body.innerHTML = retryBox(e.message, home); }
}

let searchQ = "", searchKind = "manga";
function search() {
  setTab("busca");
  view.innerHTML = `<div class="searchbar">
    <div class="kind" role="group" aria-label="Buscar em" style="margin:0 0 10px">
      <button data-k="manga" aria-pressed="${searchKind === "manga"}">Mangás</button>
      <button data-k="books" aria-pressed="${searchKind === "books"}">Livros</button></div>
    <input id="q" type="search" placeholder="${searchKind === "books" ? "Título ou autor" : "Nome do mangá"}" aria-label="Buscar" value="${esc(searchQ)}" enterkeyhint="search"></div><div id="res"></div>`;
  view.querySelectorAll(".kind button").forEach((b) => b.onclick = () => { searchKind = b.dataset.k; search(); });
  const q = $("#q");
  let t;
  const run = async () => {
    searchQ = q.value;
    const res = $("#res");
    if (!searchQ.trim()) { res.innerHTML = `<p class="muted">${searchKind === "books" ? "Livros em domínio público do Project Gutenberg. Para livros que você já tem, use Catálogo › Livros › Enviar um arquivo." : "Digite o nome em português, inglês ou japonês romanizado."}</p>`; return; }
    res.innerHTML = `<div class="grid">${'<div class="cover"><div class="art skeleton"></div></div>'.repeat(6)}</div>`;
    try {
      const items = await api(searchKind === "books" ? `/api/books/search?q=${encodeURIComponent(searchQ)}` : `/api/search?q=${encodeURIComponent(searchQ)}`);
      res.innerHTML = items.length ? `<div class="grid">${items.map(coverCard).join("")}</div>`
        : `<div class="empty"><h3>Nada com “${esc(searchQ)}”</h3><p class="muted small">${searchKind === "books" ? "O acervo tem livros em domínio público (autores mortos há mais de 70 anos, em geral). Tente o título original ou o sobrenome do autor." : "Tente o nome em inglês ou romanizado."}</p></div>`;
    } catch (e) { res.innerHTML = `<p class="error">${esc(e.message)}</p>`; }
  };
  q.oninput = () => { clearTimeout(t); t = setTimeout(run, 400); };
  run();
  if (!searchQ) q.focus();
}

async function manga(aid) {
  setTab("home");
  view.innerHTML = `<div class="hero"><a class="back" href="#/">Voltar</a><div class="row"><div class="art skeleton"></div></div></div><div style="height:60px"></div>`;
  let m;
  try { m = await api(`/api/manga/${aid}`); } catch (e) { view.innerHTML = retryBox(e.message, () => manga(aid)); return; }
  const facts = [m.status, m.volumes ? `${m.volumes} volumes` : null, m.year, ...(m.genres || []).slice(0, 3)].filter(Boolean);
  view.innerHTML = `
    <div class="hero"><a class="back" href="javascript:history.back()">Voltar</a>
      <div class="row"><div class="art">${m.cover ? `<img src="${esc(m.cover)}" alt="">` : ""}</div><h1>${esc(m.title)}</h1></div></div>
    <div class="facts">${facts.map((f) => `<span>${esc(f)}</span>`).join("")}</div>
    <div class="actions">${favButton("manga", aid, m.title, m.cover, m.favorite)}
      ${m.fav_note ? `<span class="small">${esc(m.fav_note)}${m.progress ? " (MyAnimeList)" : ""}</span>` : ""}</div>
    ${m.description ? `<p class="synopsis clamp" id="syn" style="margin-top:14px">${esc(m.description)}</p>
      <button class="linkbtn small" id="more">Ler sinopse inteira</button>` : ""}
    <div id="body" style="margin-top:8px"></div>`;
  const more = $("#more");
  if (more) more.onclick = () => { $("#syn").classList.toggle("clamp"); more.textContent = $("#syn").classList.contains("clamp") ? "Ler sinopse inteira" : "Mostrar menos"; };
  m.linked ? volumesView(aid, m) : sourcesView(aid);
}

let srcLang = "mine";
async function sourcesView(aid) {
  const body = $("#body");
  const opts = [["mine", "Meus idiomas"], ...Object.entries(CONFIG.langs || {}), ["all", "Todos"]];
  const filter = `<div class="chips" role="group" aria-label="Idioma">${opts.map(([k, v]) =>
    `<button data-l="${k}" aria-pressed="${srcLang === k}">${esc(v)}</button>`).join("")}</div>`;
  const bindFilter = () => body.querySelectorAll(".chips button").forEach((b) => b.onclick = () => { srcLang = b.dataset.l; sourcesView(aid); });
  body.innerHTML = `<h2>De onde baixar</h2>${filter}<p class="muted"><span class="spin"></span>Procurando nas fontes instaladas. Leva até um minuto.</p>`;
  bindFilter();
  try {
    const list = await api(`/api/manga/${aid}/sources?lang=${srcLang}`);
    if (!list.length) {
      body.innerHTML = `<h2>De onde baixar</h2>${filter}<div class="empty"><h3>${srcLang === "all" ? "Nenhuma fonte tem este mangá" : "Nenhuma fonte tem este mangá nesse idioma"}</h3>
        <p class="muted small">${srcLang === "all" ? (CONFIG.local ? "Instale outra extensão em Opções › Fontes e tente de novo." : "Peça para quem cuida do servidor instalar outra extensão de fonte e tente de novo.") : "Toque em “Todos” para ver outros idiomas."}</p></div>`;
      bindFilter();
      return;
    }
    const exact = list.filter((s) => s.exact), other = list.filter((s) => !s.exact);
    const item = (s) => `<li><button class="src" data-i="${list.indexOf(s)}" ${s.blocked ? 'aria-describedby="blk"' : ""}>
        <img src="${esc(s.thumbnail)}" alt="" loading="lazy" onerror="this.style.visibility='hidden'">
        <span class="info"><b>${esc(s.source_name.replace(/ \([A-Za-z-]+\)$/, ""))}</b><span class="lang${s.preferred ? "" : " other"}">${esc(s.lang_name || s.lang)}</span>
          ${s.preferred ? "" : `<br><span class="small warn">Idioma diferente dos seus</span>`}
          ${s.exact ? "" : `<br><span class="small">${esc(s.title)}</span>`}
          ${srcFacts(s)}</span>
      </button></li>`;
    body.innerHTML = `<h2>De onde baixar</h2>${filter}
      <p class="muted small">Escolha uma vez: depois todo mundo usa a mesma fonte e o mesmo idioma. A melhor opção aparece primeiro.</p>
      ${exact.length ? `<ul class="list">${exact.map(item).join("")}</ul>` : `<p class="muted">Nenhuma fonte com o título exato.</p>`}
      ${other.length ? `<details class="adv"><summary>Outros resultados (${other.length})</summary><ul class="list">${other.map(item).join("")}</ul></details>` : ""}`;
    bindFilter();
    body.querySelectorAll(".src").forEach((b) => b.onclick = async () => {
      const s = list[+b.dataset.i];
      body.querySelectorAll(".src").forEach((x) => x.disabled = true);
      toast(`Testando ${s.source_name}…`);
      try {
        await api(`/api/manga/${aid}/link`, { method: "POST", body: { manga_id: s.manga_id, source_name: s.source_name, lang: s.lang } });
        toast(`Fonte: ${s.source_name.replace(/ \([A-Za-z-]+\)$/, "")} · ${s.lang_name || ""}`);
        manga(aid);
      } catch (e) {
        toast(e.message);
        body.querySelectorAll(".src").forEach((x) => x.disabled = false);
        b.closest("li").style.opacity = ".45";
      }
    });
  } catch (e) { body.innerHTML = `<h2>De onde baixar</h2>` + retryBox(e.message, () => sourcesView(aid)); }
}

function readLine(rs, d, m, nv, nc) {
  if (rs.size) return `Você leu <b>${rs.size} de ${d.chapters.length}</b> capítulos.` +
    (nc ? ` Próximo: cap. ${num(nc.number)}${nv ? `, no <b>${esc(nv.label)}</b>` : ""}.` : " Terminou!");
  if (m.progress) return `Pelo seu MyAnimeList você parou no cap. ${num(m.progress)}${nv ? `: o próximo é o <b>${esc(nv.label)}</b>` : ""}.`;
  return `Para marcar o que já leu, abra “Capítulos” em um volume.`;
}

function volRow(v, nextVol, readSet) {
  const nRead = v.numbers.filter((n) => readSet.has(n)).length;
  const done = nRead === v.numbers.length && nRead > 0;
  const isNext = nextVol && v.number === nextVol.number;
  const badge = isNext ? `<span class="badge">Continuar daqui</span>`
    : done ? `<span class="badge read">Lido</span>`
    : v.complete ? `<span class="badge">Completo</span>` : `<span class="badge open">Em andamento</span>`;
  return `<li class="${done ? "isread" : ""}"><label class="vol${isNext ? " next" : ""}">
      <input type="checkbox" class="pick" value="${v.number}">
      <span class="main"><span class="name">${esc(v.label)}</span><br><span class="meta">Capítulos ${esc(v.range)} · ${v.count} cap.${nRead && !done ? ` · ${nRead} lidos` : ""}</span>
        ${v.downloaded ? `<br><span class="got">Você já recebeu este volume</span>` : ""}</span>
      ${badge}
    </label>
    <details class="chs" data-v="${v.number}"><summary>Capítulos</summary>
      <div class="chips chapters">${v.numbers.map((n) => `<button class="ch" data-n="${n}" aria-pressed="${readSet.has(n)}" aria-label="Capítulo ${num(n)}">${num(n)}</button>`).join("")}</div>
      <div class="chactions">
        <button class="linkbtn volread" data-v="${v.number}">${done ? "Desmarcar volume" : "Marcar volume como lido"}</button>
        ${done ? "" : `<button class="linkbtn upto" data-v="${v.number}">Marcar como lido até aqui</button>`}
      </div>
    </details></li>`;
}

async function volumesView(aid, m) {
  const body = $("#body");
  body.innerHTML = `<h2>Volumes</h2><p class="muted"><span class="spin"></span>Carregando capítulos de ${esc(m.source_name)}</p>`;
  let d;
  try { d = await api(`/api/manga/${aid}/volumes`); } catch (e) { body.innerHTML = `<h2>Volumes</h2>` + retryBox(e.message, () => volumesView(aid, m)); return; }
  const origin = { config: "mapa definido manualmente", mangadex: "mapa oficial (MangaDex)", nome: "nome dos capítulos" };
  const src = d.volumes[0]?.source || "";
  const guess = src.startsWith("blocos");
  const chOpts = d.chapters.map((c) => `<option value="${c.id}">${c.number}</option>`).join("");
  const numById = Object.fromEntries(d.chapters.map((c) => [c.id, c.number]));
  const readSet = new Set(d.read || []);
  const lastRead = readSet.size ? Math.max(...readSet) : (m.progress || 0);
  const nextVol = lastRead ? d.volumes.find((v) => v.numbers.some((n) => n > lastRead)) : null;
  const nextCh = lastRead ? d.chapters.find((c) => c.number > lastRead) : null;
  body.innerHTML = `
    <h2>Volumes</h2>
    <p class="small"><span class="lang">${esc(d.lang_name || "Idioma não definido")}</span>
      ${d.lang_name ? "" : `<span class="warn">Esta fonte mistura idiomas. Toque em “trocar fonte” para escolher um.</span>`}</p>
    <p class="muted small">Fonte: ${esc(m.source_name)} · ${d.chapters.length} capítulos · agrupados por ${esc(origin[src.replace(" (pendente)", "")] || src)}
      · <button class="linkbtn" id="chg">trocar fonte</button></p>
    ${guess ? `<p class="small" style="border-left:3px solid var(--hanko);padding-left:10px">A fonte não diz qual capítulo é de qual volume, então os volumes abaixo são uma estimativa. Para acertar, use “Por capítulos”.</p>` : ""}
    <p class="readline small">${readLine(readSet, d, m, nextVol, nextCh)}</p>
    <button class="btn" id="pv-open" type="button">Ver prévia no Kindle</button>
    <ul class="list" id="vols">${d.volumes.slice().reverse().map((v) => volRow(v, nextVol, readSet)).join("")}</ul>
    <h2>Por capítulos</h2>
    <div class="panel"><div style="display:flex;gap:10px;align-items:end">
      <div style="flex:1"><label for="c-from" style="margin-top:0">Do capítulo</label><select id="c-from">${chOpts}</select></div>
      <div style="flex:1"><label for="c-to" style="margin-top:0">Até o</label><select id="c-to">${chOpts}</select></div></div>
      <label for="c-dest">Para onde</label>
      <select id="c-dest">${destOptions().map(([k, t]) => `<option value="${k}" ${k === defaultDest() ? "selected" : ""}>${t}</option>`).join("")}</select>
      <button class="btn block" id="send-range" style="margin-top:12px">Pedir esses capítulos</button></div>
    <div style="height:130px"></div>
    <div class="sendbar" hidden id="bar">
      <p class="desthint small" id="dhint" hidden>Gera um arquivo por volume, sem dividir em partes e sem enviar. Quando ficar pronto, baixe em Pedidos e arraste o arquivo em <b>amazon.com/sendtokindle</b>. Chega no Kindle sem bordas e com visualização por quadrinhos.</p>
      <div class="dest" role="radiogroup" aria-label="Para onde">
        ${destRadios().map(([k, t]) => `<label><input type="radio" name="dest" value="${k}" ${k === defaultDest() ? "checked" : ""}><span>${t}</span></label>`).join("")}
      </div>
      <button class="btn send block" id="send">Enviar ao Kindle</button></div>`;
  $("#chg").onclick = () => sourcesView(aid);
  $("#pv-open").onclick = () => {
    const pick = body.querySelector("#vols input.pick:checked");
    previewSheet(aid, m, d, pick ? +pick.value : (nextVol ? nextVol.number : (d.volumes[0] || {}).number));
  };
  const to = $("#c-to"); to.selectedIndex = to.options.length - 1;
  let boxes = [...body.querySelectorAll("#vols input.pick")];
  const bar = $("#bar"), btn = $("#send");
  const dest = () => (body.querySelector('input[name="dest"]:checked') || {}).value || "kindle";
  const upd = () => {
    const n = boxes.filter((b) => b.checked).length;
    bar.hidden = !n;
    $("#dhint").hidden = !["usb", "pc", "mobi"].includes(dest());
    $("#dhint").innerHTML = dest() === "mobi"
      ? `Converte em MOBI (tela cheia, zoom por quadrinhos) e copia para o Kindle pelo cabo. Se ele não estiver conectado, o volume espera e vai quando você ligar o cabo.`
      : dest() === "pc"
      ? `O servidor prepara as páginas com a capa e o programa <b>m2k_pc</b> no seu PC converte em MOBI (tela cheia, zoom por quadrinhos em alta qualidade) e copia para o Kindle se ele estiver no cabo. Precisa do PC ligado com o programa aberto.`
      : `Gera um arquivo por volume, sem dividir em partes e sem enviar. Quando ficar pronto, baixe em Pedidos e arraste o arquivo em <b>amazon.com/sendtokindle</b>.`;
    const what = n === 1 ? "1 volume" : `${n} volumes`;
    btn.textContent = { kindle: `Enviar ${what} ao Kindle`, usb: `Montar ${what} inteiro${n === 1 ? "" : "s"}`, pc: `Converter ${what} em MOBI no PC`, mobi: `Colocar ${what} no Kindle`, phone: `Baixar ${what} aqui`, both: `Enviar ${what} e baixar` }[dest()];
  };
  boxes.forEach((b) => b.onchange = upd);
  const markRead = async (nums, read, what) => {
    try {
      const r = await api(`/api/manga/${aid}/read`, { method: "POST", body: { numbers: nums, read } });
      d.read = r.read;
      toast(read ? `${what}: marcado como lido` : `${what}: desmarcado`);
      rerender([...body.querySelectorAll("#vols details[open]")].map((x) => x.dataset.v));
    } catch (e) { toast(e.message); }
  };
  const rerender = (openVols) => {
    const rs = new Set(d.read || []);
    const last = rs.size ? Math.max(...rs) : (m.progress || 0);
    const nv = last ? d.volumes.find((v) => v.numbers.some((n) => n > last)) : null;
    const nc = last ? d.chapters.find((c) => c.number > last) : null;
    const checked = new Set(boxes.filter((b) => b.checked).map((b) => b.value));
    $("#vols").innerHTML = d.volumes.slice().reverse().map((v) => volRow(v, nv, rs)).join("");
    body.querySelector(".readline").innerHTML = readLine(rs, d, m, nv, nc);
    openVols.forEach((n) => { const x = body.querySelector(`#vols details[data-v="${n}"]`); if (x) x.open = true; });
    boxes = [...body.querySelectorAll("#vols input.pick")];
    boxes.forEach((b) => { b.checked = checked.has(b.value); b.onchange = upd; });
    bindRead();
    upd();
  };
  const bindRead = () => {
    body.querySelectorAll("#vols .ch").forEach((b) => b.onclick = () => {
      const n = +b.dataset.n, on = b.getAttribute("aria-pressed") === "true";
      markRead([n], !on, `Cap. ${num(n)}`);
    });
    body.querySelectorAll("#vols .volread").forEach((b) => b.onclick = () => {
      const v = d.volumes.find((x) => x.number === +b.dataset.v);
      const all = v.numbers.every((n) => (d.read || []).includes(n));
      markRead(v.numbers, !all, v.label);
    });
    body.querySelectorAll("#vols .upto").forEach((b) => b.onclick = () => {
      const v = d.volumes.find((x) => x.number === +b.dataset.v);
      const top = Math.max(...v.numbers);
      markRead(d.chapters.filter((c) => c.number <= top).map((c) => c.number), true, `Até o ${v.label}`);
    });
  };
  bindRead();
  body.querySelectorAll('input[name="dest"]').forEach((r) => r.onchange = upd);
  btn.onclick = async () => {
    btn.disabled = true;
    try {
      const vols = boxes.filter((b) => b.checked).map((b) => +b.value);
      await api("/api/requests", { method: "POST", body: { anilist_id: aid, volumes: vols, delivery: dest() } });
      toast(vols.length === 1 ? "Pedido enviado para a fila" : `${vols.length} pedidos na fila`);
      location.hash = "#/pedidos";
    } catch (e) { toast(e.message); btn.disabled = false; }
  };
  $("#send-range").onclick = async (e) => {
    const a = $("#c-from").selectedIndex, b = to.selectedIndex;
    const [i, j] = a <= b ? [a, b] : [b, a];
    const sel = d.chapters.slice(i, j + 1);
    const label = sel.length === 1 ? `Cap. ${sel[0].number}` : `Caps. ${sel[0].number}-${sel[sel.length - 1].number}`;
    e.target.disabled = true;
    try {
      await api("/api/requests", { method: "POST", body: { anilist_id: aid, chapter_ids: sel.map((c) => c.id), label, delivery: $("#c-dest").value } });
      toast("Pedido enviado para a fila");
      location.hash = "#/pedidos";
    } catch (err) { toast(err.message); e.target.disabled = false; }
  };
}

const STATE = { queued: "Na fila", downloading: "Baixando", downloaded: "Esperando a vez na conversão", cancelled: "Cancelado", packing: "Preparando o arquivo", upscaling: "Melhorando a imagem", converting: "Convertendo", sending: "Enviando", waiting_pc: "Esperando o PC", pc_converting: "Convertendo no PC", done: "Pronto", error: "Falhou" };
const DEST = { kindle: "Kindle", phone: "Baixar aqui", both: "Kindle e download", usb: "Volume inteiro (site da Amazon)", pc: "MOBI pelo PC", mobi: "Kindle pelo cabo" };
const destRadios = () => CONFIG.local
  ? [["mobi", "Kindle pelo cabo"], ["kindle", "Por e-mail"], ["usb", "Volume inteiro"], ["phone", "CBZ"]]
  : [["kindle", "Kindle"], ["pc", "MOBI pelo PC"], ["usb", "Volume inteiro"], ["phone", "Baixar aqui"], ["both", "Os dois"]];
const destOptions = () => CONFIG.local ? DELIVERY_LOCAL
  : [["kindle", "Enviar ao Kindle"], ["phone", "Baixar aqui, em partes"], ["both", "Os dois"], ["usb", "Arquivo único, para o site da Amazon"], ["pc", "MOBI pelo PC"]];
const defaultDest = () => CONFIG.local ? ((SETTINGS && SETTINGS.delivery) || "mobi") : "kindle";
const hhmm = (iso) => iso ? new Date(iso).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" }) : "";
const day = (iso) => { if (!iso) return ""; const d = new Date(iso), t = new Date(); return d.toDateString() === t.toDateString() ? `hoje às ${hhmm(iso)}` : `${d.toLocaleDateString("pt-BR")} às ${hhmm(iso)}`; };
function doneText(j) {
  const size = j.size_mb ? ` · ${String(j.size_mb).replace(".", ",")} MB` : "";
  if (j.delivery === "phone") return `Pronto para baixar${size}`;
  if (j.delivery === "usb") return `Pronto para enviar pelo site da Amazon${size}`;
  if (j.delivery === "pc") return `MOBI pronto no PC${size}`;
  if (j.delivery === "mobi") return `MOBI pronto${size}`;
  return `Enviado ao Kindle ${day(j.sent_at)}${size}`;
}
async function requests() {
  setTab("pedidos");
  view.innerHTML = `<h1>Pedidos</h1><div id="jobs" style="margin-top:16px"></div>`;
  const draw = async () => {
    let jobs;
    try { jobs = await api("/api/requests"); } catch (e) { $("#jobs").innerHTML = `<p class="error">${esc(e.message)}</p>`; return; }
    const box = $("#jobs");
    if (!box) return;
    if (!jobs.length) { box.innerHTML = `<div class="empty"><h3>Nenhum pedido ainda</h3><p class="muted small">Abra um mangá ou livro no catálogo e escolha o que quer ler.</p><a class="btn" href="#/" style="margin-top:8px">Ver catálogo</a></div>`; return; }
    box.innerHTML = `<ul class="list">${jobs.map((j) => {
      const active = !["done", "error", "cancelled"].includes(j.status);
      const base = j.kind === "book" ? "/api/book-requests" : "/api/requests";
      const key = `${j.kind}:${j.id}`;
      const link = (f, label) => `<a class="btn dl" href="${base}/${j.id}/files/${f.index}?t=${encodeURIComponent(store.token)}" download>${label}</a>`;
      if (j.kind === "book") {
        const bfiles = (j.files || []).map((f) => link(f, `Baixar ${f.kind.toUpperCase()}`)).join("");
        return `<li class="job">${j.cover ? `<img src="${esc(j.cover)}" alt="" onerror="this.remove()">` : ""}
          <div class="main"><div class="t">${esc(j.title)}</div><div class="small">${esc(j.label)}</div>
          <div class="small muted">Livro · para: ${DEST[j.delivery] || "Kindle"} · pedido ${day(j.created_at)}</div>
          ${active ? `<div class="state">${esc(j.progress || STATE[j.status])}</div>
            <div class="bar"><i style="width:${Math.max(3, j.pct || 0)}%"></i></div>
            <button class="linkbtn small" data-cancel="${key}">Cancelar pedido</button>` : ""}
          ${j.status === "done" ? `<div class="state done">${esc(doneText(j))}</div>${bfiles ? `<div class="dls">${bfiles}</div>` : ""}` : ""}
          ${j.status === "cancelled" ? `<div class="state">Cancelado</div><button class="linkbtn small" data-retry="${key}">Pedir de novo</button>` : ""}
          ${j.status === "error" ? `<div class="state error">Falhou</div><div class="small">${esc(j.error)}</div><button class="linkbtn small" data-retry="${key}">Tentar de novo</button>` : ""}
          </div></li>`;
      }
      const cbz = (j.delivery === "pc" || j.delivery === "mobi") ? [] : (j.files || []).filter((f) => f.kind === "cbz");
      const epub = (j.files || []).filter((f) => f.kind === "epub" || f.kind === "pdf");
      let files = cbz.map((f) => link(f, "Baixar para ler no celular (CBZ)")).join("");
      const mobi = (j.files || []).filter((f) => f.kind === "mobi");
      if (j.delivery === "pc" || j.delivery === "mobi") files += mobi.map((f) => link(f, "Baixar o MOBI (para o cabo)")).join("");
      else if (j.delivery === "usb") files += epub.map((f) => link(f, f.kind === "pdf" ? "Baixar o volume inteiro (PDF)" : "Baixar o volume inteiro")).join("");
      else if (epub.length === 1) files += link(epub[0], "Baixar cópia do EPUB");
      else if (epub.length > 1) files += `<details class="parts"><summary>${epub.length} partes enviadas ao Kindle</summary>
          <p class="small muted">O volume foi dividido porque o e-mail aceita até 25 MB por arquivo. Todas já foram enviadas; baixe só se alguma não chegar.</p>
          ${epub.map((f, i) => link(f, `Parte ${i + 1} de ${epub.length}`)).join("")}</details>`;
      const fullBtn = (j.delivery !== "usb" && j.delivery !== "phone" && epub.length > 1)
        ? `<button class="btn dl" data-full="${j.id}">Pedir o volume inteiro em 1 arquivo (para o site da Amazon)</button>` : "";
      return `<li class="job">${j.cover ? `<img src="${esc(j.cover)}" alt="">` : ""}
        <div class="main"><div class="t">${esc(j.title)} — ${esc(j.label)}</div>
        <div class="small muted">${j.lang_name ? `${esc(j.lang_name)} · ` : ""}Para: ${DEST[j.delivery] || "Kindle"} · pedido ${day(j.created_at)}</div>
        ${active ? `<div class="state">${esc(j.progress || STATE[j.status])}</div>
          <div class="bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${j.pct || 0}"><i style="width:${Math.max(3, j.pct || 0)}%"></i></div>
          <div class="small muted">${j.status === "queued" ? (j.ahead ? `${j.ahead} ${j.ahead === 1 ? "pedido" : "pedidos"} na frente` : "Começa em instantes") : `${j.pct || 0}%`}</div>
          <button class="linkbtn small" data-cancel="${key}">Cancelar pedido</button>` : ""}
        ${j.status === "done" ? `<div class="state done">${esc(doneText(j))}</div>
          ${j.delivery === "mobi" ? `<div class="small">${esc(j.progress || "")}</div><button class="linkbtn small" data-openf="1">Abrir a pasta dos MOBI</button>`
            : j.delivery === "pc" ? `<div class="small">${esc(j.progress || "Salvo na pasta do programa no PC.")}</div>`
            : j.delivery === "usb" ? `<div class="small">Não vai sozinho para o Kindle: baixe o arquivo e envie em <a href="https://www.amazon.com/sendtokindle" target="_blank" rel="noopener">amazon.com/sendtokindle</a>. Chega como um livro só, sem partes.</div>`
            : j.delivery !== "phone" ? `<div class="small muted">Aparece no Kindle em alguns minutos, com o Wi-Fi ligado.</div>` : ""}
          ${files || fullBtn ? `<div class="dls">${files}${fullBtn}</div>` : `<div class="small muted">O arquivo saiu do cache do servidor. Para baixar, peça de novo.</div>`}` : ""}
        ${j.status === "cancelled" ? `<div class="state">Cancelado</div><button class="linkbtn small" data-retry="${key}">Pedir de novo</button>` : ""}
        ${j.status === "error" ? `<div class="state error">Falhou</div><div class="small">${esc(j.error)}</div><button class="linkbtn small" data-retry="${key}">Tentar de novo</button>` : ""}
        </div></li>`;
    }).join("")}</ul>`;
    const path = (k) => { const [kind, id] = k.split(":"); return `${kind === "book" ? "/api/book-requests" : "/api/requests"}/${id}`; };
    box.querySelectorAll("[data-retry]").forEach((b) => b.onclick = async () => { await api(`${path(b.dataset.retry)}/retry`, { method: "POST" }); draw(); });
    box.querySelectorAll("[data-full]").forEach((b) => b.onclick = async () => {
      b.disabled = true;
      try {
        await api(`/api/requests/${b.dataset.full}/full`, { method: "POST" });
        toast("Gerando o arquivo único. Ele aparece no topo da lista.");
        window.scrollTo(0, 0);
      } catch (e) { toast(e.message); b.disabled = false; }
      draw();
    });
    box.querySelectorAll("[data-openf]").forEach((b) => b.onclick = () => api("/api/local/open-folder", { method: "POST" }).catch((e) => toast(e.message)));
    box.querySelectorAll("[data-cancel]").forEach((b) => b.onclick = async () => {
      if (!confirm("Cancelar este pedido?")) return;
      try { await api(`${path(b.dataset.cancel)}/cancel`, { method: "POST" }); toast("Pedido cancelado"); } catch (e) { toast(e.message); }
      draw();
    });
    clearTimeout(pollTimer);
    if (jobs.some((j) => !["done", "error", "cancelled"].includes(j.status))) pollTimer = setTimeout(draw, 2500);
  };
  draw();
}

async function profile() {
  setTab("perfil");
  view.innerHTML = `<h1>Perfil</h1><div id="pbody"><p class="muted"><span class="spin"></span>Carregando</p></div>`;
  let d;
  try { d = await api("/api/me/summary"); } catch (e) { $("#pbody").innerHTML = retryBox(e.message, profile); return; }
  const st = d.stats, acc = d.accounts;
  const favs = d.favorites.map((f) => ({ kind: f.kind, id: f.kind === "manga" ? +f.ref : f.ref, title: f.title,
    cover: f.cover, note: f.note, available: !f.ref.startsWith("ol:") }));
  const favM = favs.filter((f) => f.kind === "manga"), favB = favs.filter((f) => f.kind === "book");
  $("#pbody").innerHTML = `
    <div class="me">
      <div class="who-big">${esc(ME.name)}</div>
      <div class="small muted">${esc(CONFIG.models[ME.kindle_model] || ME.kindle_model)} · ${esc(ME.kindle_email)}</div>
      <dl class="stats">
        <div><dt>Volumes de mangá</dt><dd>${st.manga_done}</dd></div>
        <div><dt>Livros</dt><dd>${st.books_done}</dd></div>
        <div><dt>Enviados</dt><dd>${num(st.mb >= 1024 ? (st.mb / 1024).toFixed(1) : Math.round(st.mb))} ${st.mb >= 1024 ? "GB" : "MB"}</dd></div>
        <div><dt>Favoritos</dt><dd>${st.favorites}</dd></div>
      </dl>
    </div>
    <h2>Mangás favoritos</h2>
    ${favM.length ? `<div class="shelf">${favM.map(coverCard).join("")}</div>` : `<p class="muted small">Toque em “Favoritar” na página de um mangá, ou importe sua lista do MyAnimeList abaixo.</p>`}
    <h2>Livros favoritos</h2>
    ${favB.length ? `<div class="shelf">${favB.map(coverCard).join("")}</div>` : `<p class="muted small">Toque em “Favoritar” na página de um livro, ou importe sua estante da Open Library abaixo.</p>`}
    <h2>Contas conectadas</h2>
    <div class="panel">
      <form id="acc-mal" class="acc">
        <label for="mal">MyAnimeList (mangás)
          <span class="hint">Traz sua lista para os favoritos, com o capítulo em que você parou. A lista precisa estar pública.</span></label>
        <div class="row2"><input id="mal" name="mal" placeholder="seu usuário" autocapitalize="off" value="${esc(acc.mal_username)}" ${acc.mal_enabled ? "" : "disabled"}>
          <button class="btn" ${acc.mal_enabled ? "" : "disabled"}>Importar</button></div>
        ${acc.mal_enabled ? "" : `<p class="small muted">Ainda não ativado no servidor.</p>`}
      </form>
      <form id="acc-ol" class="acc">
        <label for="ol">Open Library (livros)
          <span class="hint">Traz suas estantes “Quero ler”, “Lendo” e “Lido”. Os livros em domínio público ficam prontos para enviar.</span></label>
        <div class="row2"><input id="ol" name="ol" placeholder="seu usuário" autocapitalize="off" value="${esc(acc.ol_username)}">
          <button class="btn">Importar</button></div>
      </form>
    </div>
    <h2>Seus dados e Kindle</h2>
    <div class="panel">${profileForm(ME, "Salvar alterações")}</div>
    <div class="panel flat"><h3>Remetente aprovado</h3><p class="small muted" style="margin-top:6px">Se os arquivos não chegarem, confira se este endereço está na lista de e-mails aprovados em amazon.com.br/myk:</p>
    <div class="copy"><code>${esc(CONFIG.sender)}</code></div></div>
    <p class="small muted">Para instalar como app: no Android, menu do Chrome › Instalar app. No iPhone, Safari › Compartilhar › Adicionar à Tela de Início.</p>`;
  $("#pf").onsubmit = async (e) => {
    e.preventDefault();
    const err = $("#pf-err"); err.hidden = true;
    try { ME = await api("/api/me", { method: "PUT", body: readProfile(e.target) }); toast("Alterações salvas"); }
    catch (x) { err.hidden = false; err.textContent = x.message; }
  };
  const doImport = (which) => async (e) => {
    e.preventDefault();
    const btn = e.target.querySelector("button");
    btn.disabled = true; btn.textContent = "Importando…";
    try {
      await api("/api/me/accounts", { method: "PUT", body: { mal_username: $("#mal").value, ol_username: $("#ol").value } });
      const r = await api(`/api/import/${which}`, { method: "POST" });
      toast(which === "mal" ? `${r.imported} de ${r.total} mangás importados` : `${r.imported} livros importados, ${r.available} disponíveis para enviar`);
      profile();
    } catch (x) { toast(x.message); btn.disabled = false; btn.textContent = "Importar"; }
  };
  $("#acc-mal").onsubmit = doImport("mal");
  $("#acc-ol").onsubmit = doImport("openlibrary");
}

// ---------------- livros ----------------
async function booksHome(body) {
  try {
    const d = await api("/api/books/home");
    body.innerHTML = `
      <div class="upload panel">
        <h3>Enviar um livro que você já tem</h3>
        <p class="small muted">EPUB, PDF, MOBI, AZW3, DOCX, RTF ou TXT, sem proteção (DRM). O app converte se precisar.</p>
        <label for="up-dest">Para onde</label>
        <select id="up-dest"><option value="kindle">Enviar ao Kindle</option><option value="phone">Guardar para baixar no celular</option><option value="both">Os dois</option></select>
        <label class="btn ink block" style="margin-top:12px">Escolher arquivo
          <input type="file" id="up-file" accept=".epub,.pdf,.mobi,.azw3,.azw,.prc,.docx,.doc,.rtf,.txt,.html,.htm" hidden></label>
        <p class="small" id="up-status" role="status"></p>
      </div>
      ${d.favorites.length ? `<h2>Seus favoritos</h2><div class="shelf">${d.favorites.map(coverCard).join("")}</div>` : ""}
      ${d.uploads.length ? `<h2>Seus arquivos</h2><div class="shelf">${d.uploads.map(coverCard).join("")}</div>` : ""}
      ${!d.ready ? `<div class="empty"><h3>O catálogo de livros está sendo preparado</h3><p class="muted small">Leva cerca de um minuto na primeira vez. Volte daqui a pouco.</p></div>` : ""}
      ${d.popular_pt.length ? `<h2>Mais baixados em português</h2><div class="grid">${d.popular_pt.map(coverCard).join("")}</div>` : ""}
      ${d.popular.length ? `<h2>Mais baixados no Project Gutenberg</h2><div class="grid">${d.popular.map(coverCard).join("")}</div>` : ""}
      <p class="small muted" style="margin-top:20px">Os livros do catálogo estão em domínio público, pelo Project Gutenberg.</p>`;
    $("#up-file").onchange = async (e) => {
      const f = e.target.files[0];
      if (!f) return;
      const st = $("#up-status");
      st.textContent = `Enviando ${f.name}…`;
      const fd = new FormData();
      fd.append("file", f);
      fd.append("delivery", $("#up-dest").value);
      try {
        const res = await fetch("/api/books/upload", { method: "POST", headers: { "X-Token": store.token }, body: fd });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.detail || `Erro ${res.status}`);
        toast(`“${data.book.title}” na fila`);
        location.hash = "#/pedidos";
      } catch (x) { st.textContent = x.message.startsWith("Failed") ? "Sem resposta do servidor. Confira a Tailscale." : x.message; }
    };
  } catch (e) { body.innerHTML = retryBox(e.message, () => booksHome(body)); }
}

async function bookPage(ref) {
  setTab("home");
  homeKind = "books";
  view.innerHTML = `<div class="hero"><a class="back" href="javascript:history.back()">Voltar</a><div class="row"><div class="art skeleton"></div></div></div><div style="height:60px"></div>`;
  let b;
  try { b = await api(`/api/books/item/${encodeURIComponent(ref)}`); } catch (e) { view.innerHTML = retryBox(e.message, () => bookPage(ref)); return; }
  const facts = [b.author, b.lang_name || b.lang, b.format, ...(b.shelves || []).filter((x) => !x.startsWith("PT ")).slice(0, 2)].filter(Boolean);
  view.innerHTML = `
    <div class="hero"><a class="back" href="javascript:history.back()">Voltar</a>
      <div class="row"><div class="art">${b.cover ? `<img src="${esc(b.cover)}" alt="" onerror="this.remove()">` : ""}</div>
      <h1>${esc(b.title)}</h1></div></div>
    ${b.subtitle ? `<p class="muted" style="margin-top:40px">${esc(b.subtitle)}</p>` : ""}
    <div class="facts" ${b.subtitle ? 'style="margin-top:8px"' : ""}>${facts.map((f) => `<span>${esc(f)}</span>`).join("")}</div>
    <div class="actions">${favButton("book", b.id, b.title, b.cover, b.favorite)}
      ${b.source === "upload" ? `<button class="linkbtn small" id="del">Apagar arquivo do servidor</button>` : ""}</div>
    ${b.subjects && b.subjects.length ? `<p class="small muted">${b.subjects.map(esc).join(" · ")}</p>` : ""}
    ${b.source === "gutenberg" ? `<p class="small muted">Domínio público · <a href="${esc(b.url)}" target="_blank" rel="noopener">ver no Project Gutenberg</a></p>` : `<p class="small muted">Arquivo enviado por você. Só você vê.</p>`}
    <div style="height:130px"></div>
    <div class="sendbar">
      <div class="dest" role="radiogroup" aria-label="Para onde">
        <label><input type="radio" name="dest" value="kindle" checked><span>Kindle</span></label>
        <label><input type="radio" name="dest" value="phone"><span>Celular</span></label>
        <label><input type="radio" name="dest" value="both"><span>Os dois</span></label>
      </div>
      <button class="btn send block" id="send">Enviar ao Kindle</button></div>`;
  const btn = $("#send");
  const dest = () => (view.querySelector('input[name="dest"]:checked') || {}).value || "kindle";
  view.querySelectorAll('input[name="dest"]').forEach((r) => r.onchange = () => {
    btn.textContent = { kindle: "Enviar ao Kindle", phone: "Baixar no celular", both: "Enviar e baixar" }[dest()];
  });
  btn.onclick = async () => {
    btn.disabled = true;
    try {
      await api("/api/books/request", { method: "POST", body: { ref: b.id, delivery: dest() } });
      toast("Pedido enviado para a fila");
      location.hash = "#/pedidos";
    } catch (e) { toast(e.message); btn.disabled = false; }
  };
  const del = $("#del");
  if (del) del.onclick = async () => {
    if (!confirm("Apagar este arquivo do servidor?")) return;
    try { await api(`/api/books/item/${encodeURIComponent(b.id)}`, { method: "DELETE" }); toast("Arquivo apagado"); location.hash = "#/"; }
    catch (e) { toast(e.message); }
  };
}

// ---------------- roteador ----------------
async function route() {
  clearTimeout(pollTimer);
  if (!CONFIG) CONFIG = await fetch("/api/config").then((r) => r.json());
  if (CONFIG.local) {   // app no PC: sem login; primeira vez abre o “Começar”
    $("#tab-opts").hidden = false;
    if (!ME) { try { ME = await api("/api/me"); } catch { return; } }
    if (!SETTINGS) { try { await loadSettings(); } catch { /* o app ainda está iniciando */ } }
    let seen = false; try { seen = !!localStorage.getItem("m2k_seen"); localStorage.setItem("m2k_seen", "1"); } catch {}
    if (!seen && !location.hash) { location.hash = "#/opcoes"; return; }   // o hashchange monta a tela
  } else {
    if (!store.token) { welcome(1); return; }
    if (!ME) { try { ME = await api("/api/me"); } catch { return; } }
  }
  const h = location.hash.replace(/^#/, "") || "/";
  const mm = h.match(/^\/m\/(\d+)/);
  const lm = h.match(/^\/l\/(.+)$/);
  if (mm) manga(+mm[1]);
  else if (lm) bookPage(decodeURIComponent(lm[1]));
  else if (h.startsWith("/busca")) search();
  else if (h.startsWith("/pedidos")) requests();
  else if (h.startsWith("/perfil")) profile();
  else if (h.startsWith("/opcoes") && CONFIG.local) optionsView(h.split("/")[2] || "");
  else home();
  window.scrollTo(0, 0);
  view.focus({ preventScroll: true });
}
window.addEventListener("hashchange", route);
route();

if ("serviceWorker" in navigator && window.isSecureContext) {
  // versão nova publicada: o service worker novo assume e a página recarrega sozinha uma vez
  const hadController = !!navigator.serviceWorker.controller;
  let reloaded = false;
  navigator.serviceWorker.addEventListener("controllerchange", () => {
    if (hadController && !reloaded) { reloaded = true; location.reload(); }
  });
  navigator.serviceWorker.register("/sw.js", { updateViaCache: "none" }).then((r) => {
    document.addEventListener("visibilitychange", () => { if (!document.hidden) r.update().catch(() => {}); });
  }).catch(() => {});
}

// ---------------- Opções (app no PC) ----------------
let SETTINGS = null;
const DELIVERY_LOCAL = [["mobi", "Kindle pelo cabo (MOBI)"], ["kindle", "Kindle por e-mail"], ["usb", "Volume inteiro (site da Amazon)"], ["phone", "Arquivo para ler no PC/celular (CBZ)"]];
// Repositórios de extensões conhecidos (os mesmos que se usam no Mihon). Nada vem ativado:
// a pessoa escolhe adicionar.
const KNOWN_REPOS = [
  { name: "Keiyoushi", url: "https://github.com/keiyoushi/extensions/raw/repo/index.pb",
    site: "https://keiyoushi.github.io/", about: "O repositório mais usado com o Mihon: centenas de fontes em vários idiomas, incluindo português." },
];
const LANG_SRC = [["pt-BR", "Português (BR)"], ["en", "Inglês"], ["es", "Espanhol"], ["all", "Fontes multilíngues (MangaDex e outras)"]];

async function loadSettings() { SETTINGS = await api("/api/local/settings"); return SETTINGS; }

function checkRow(ok, title, okText, badText) {
  return `<li class="${ok ? "ok" : "todo"}"><span class="mark" aria-hidden="true">${ok ? "✓" : "!"}</span>
    <span><b>${esc(title)}</b><br><span class="small ${ok ? "muted" : ""}">${ok ? okText : badText}</span></span></li>`;
}

async function optionsView(section) {
  setTab("opcoes");
  view.innerHTML = `<h1>Opções</h1>
    <div class="chips" role="tablist" aria-label="Seções">
      ${[["", "Começar"], ["fontes", "Fontes"], ["kindle", "Kindle e conversão"], ["avancado", "Avançado"]].map(([k, t]) =>
        `<a class="chip" role="tab" href="#/opcoes${k ? "/" + k : ""}" aria-selected="${(section || "") === k}">${t}</a>`).join("")}
    </div><div id="obody"><p class="muted"><span class="spin"></span>Carregando</p></div>`;
  const body = $("#obody");
  try { await loadSettings(); } catch (e) { body.innerHTML = retryBox(e.message, () => optionsView(section)); return; }
  if (section === "fontes") return optSources(body);
  if (section === "kindle") return optKindle(body);
  if (section === "avancado") return optAdvanced(body);
  return optStart(body);
}

async function optStart(body) {
  let st;
  try { st = await api("/api/local/status"); } catch (e) { body.innerHTML = retryBox(e.message, () => optionsView("")); return; }
  const kg = !!st.kindlegen, kin = st.kindle.connected;
  const ready = st.suwayomi && st.extensions > 0;
  body.innerHTML = `<p class="muted">${ready ? "Tudo pronto para procurar mangás. O que estiver com ! só é preciso para colocar no Kindle." : "Na primeira abertura o app prepara tudo sozinho: leva um ou dois minutos."}</p>
    ${ready ? `<a class="btn ink block" href="#/busca" style="margin:10px 0 4px">Procurar um mangá</a>` : ""}
    <ul class="checklist">
      ${checkRow(st.suwayomi, "Leitor de fontes", "Funcionando.", "Ainda iniciando. Na primeira vez leva até um minuto; esta tela atualiza sozinha.")}
      ${["waiting", "running"].includes(st.setup.state)
        ? `<li class="todo"><span class="mark" aria-hidden="true"><span class="spin"></span></span><span><b>Fontes de mangá</b><br><span class="small">Preparando as fontes padrão: ${esc(st.setup.msg)}…</span></span></li>`
        : checkRow(st.repos > 0 && st.extensions > 0, "Fontes de mangá", `${st.extensions} fonte(s) prontas. Para ter mais, vá em <a href="#/opcoes/fontes">Opções › Fontes</a>.`,
          st.setup.state === "error" ? esc(st.setup.msg)
          : st.repos ? `Instale pelo menos uma extensão em <a href="#/opcoes/fontes">Opções › Fontes</a>.`
          : `Adicione um repositório em <a href="#/opcoes/fontes">Opções › Fontes</a> (o Keiyoushi está na lista, a um clique).`)}
      ${checkRow(kg, "Conversor para MOBI (kindlegen)", "Encontrado no Kindle Previewer.",
        `Instale o <a href="https://kdp.amazon.com/pt_BR/help/topic/G202131170" target="_blank" rel="noopener">Kindle Previewer</a> (grátis, da Amazon) e reabra o app. Ele traz o kindlegen, que gera o MOBI.`)}
      ${checkRow(kin, "Kindle no cabo", `${esc(st.kindle.name || "Kindle")} conectado.`, "Ligue o Kindle no cabo USB e desbloqueie a tela. Os volumes prontos são copiados assim que ele aparecer.")}
    </ul>
    ${st.pending ? `<div class="panel flat"><p><b>${st.pending} volume(s) esperando o Kindle.</b></p>
      <button class="btn" id="flush" ${kin ? "" : "disabled"}>Copiar para o Kindle agora</button></div>` : ""}
    <div class="row2" style="margin-top:14px"><button class="btn" id="openf">Abrir a pasta dos MOBI</button>
      <a class="btn ink" href="#/">Ir para o catálogo</a></div>
    <p class="small muted" style="margin-top:14px">Seus dados ficam em ${esc(st.data_dir)}.</p>`;
  body.querySelector("#openf").onclick = () => api("/api/local/open-folder", { method: "POST" }).catch((e) => toast(e.message));
  const fl = body.querySelector("#flush");
  if (fl) fl.onclick = async () => {
    fl.disabled = true;
    try { const r = await api("/api/local/kindle/flush", { method: "POST" }); toast(`${r.copied} copiado(s) para o Kindle`); optionsView(""); }
    catch (e) { toast(e.message); fl.disabled = false; }
  };
  if (!st.suwayomi || !kin || ["waiting", "running"].includes(st.setup.state)) pollTimer = setTimeout(() => { if (location.hash.replace(/^#/, "") === "/opcoes") optionsView(""); }, 8000);
}

async function optSources(body) {
  body.innerHTML = `<h2>Repositórios de extensões</h2>
    <p class="small muted">O app não vem com fontes. Cole o endereço de um repositório de extensões, o mesmo que você usaria no Mihon, e depois instale as extensões que quiser.</p>
    <div id="repos"><p class="muted"><span class="spin"></span>Carregando</p></div>
    <div class="panel flat known"><h3>Repositórios conhecidos</h3>
      ${KNOWN_REPOS.map((r) => `<div class="rowline"><span><b>${esc(r.name)}</b> · <a href="${r.site}" target="_blank" rel="noopener">site</a><br>
        <span class="small muted">${esc(r.about)}</span><br><code class="small">${esc(r.url)}</code></span>
        <button class="btn" data-known="${esc(r.url)}">Adicionar</button></div>`).join("")}
    </div>
    <form id="addrepo" class="row2"><input id="repo-url" placeholder="https://…/index.pb ou …/index.min.json" autocapitalize="off" spellcheck="false" aria-label="Endereço do repositório">
      <button class="btn ink">Adicionar</button></form>
    <h2>Extensões</h2>
    <div class="row2"><input id="ext-q" placeholder="Procurar extensão" aria-label="Procurar extensão">
      <select id="ext-lang" aria-label="Idioma">${[["", "Todos os idiomas"], ["pt-BR", "Português (BR)"], ["en", "Inglês"], ["es", "Espanhol"], ["all", "Multilíngue"], ["ja", "Japonês"]].map(([k, t]) => `<option value="${k}">${t}</option>`).join("")}</select></div>
    <label class="switch"><input type="checkbox" id="ext-inst"><span>Mostrar só as instaladas</span></label>
    <label class="switch"><input type="checkbox" id="ext-nsfw" ${SETTINGS.show_nsfw ? "checked" : ""}><span>Mostrar extensões de conteúdo adulto</span></label>
    <ul class="list" id="exts"><li class="muted" style="padding:14px"><span class="spin"></span>Buscando extensões nos repositórios</li></ul>`;
  const drawRepos = (list) => {
    $("#repos").innerHTML = list.length ? `<ul class="list">${list.map((r) => `<li class="rowline"><span><b>${esc(r.name || "Repositório")}</b><br><span class="small muted">${esc(r.indexUrl)}</span></span>
      <button class="linkbtn" data-del="${esc(r.indexUrl)}">Remover</button></li>`).join("")}</ul>` : `<p class="small">Nenhum repositório ainda.</p>`;
    $("#repos").querySelectorAll("[data-del]").forEach((b) => b.onclick = async () => {
      try { drawRepos(await api(`/api/local/repos?url=${encodeURIComponent(b.dataset.del)}`, { method: "DELETE" })); loadExts(); }
      catch (e) { toast(e.message); }
    });
  };
  let EXTS = [];
  const drawExts = () => {
    const q = $("#ext-q").value.trim().toLowerCase(), lang = $("#ext-lang").value, inst = $("#ext-inst").checked;
    const list = EXTS.filter((e) => (!q || e.name.toLowerCase().includes(q)) && (!lang || e.lang === lang) && (!inst || e.isInstalled)).slice(0, 150);
    $("#exts").innerHTML = list.length ? list.map((e) => `<li class="rowline">
      <span><b>${esc(e.name)}</b> <span class="lang">${esc(e.lang)}</span>${e.isObsolete ? ` <span class="small warn">obsoleta</span>` : ""}<br>
        <span class="small muted">versão ${esc(e.versionName || "?")}</span></span>
      <span class="acts">${e.isInstalled
        ? `${e.hasUpdate ? `<button class="btn" data-x="update" data-p="${esc(e.pkgName)}">Atualizar</button>` : ""}<button class="linkbtn" data-x="uninstall" data-p="${esc(e.pkgName)}">Remover</button>`
        : `<button class="btn" data-x="install" data-p="${esc(e.pkgName)}">Instalar</button>`}</span></li>`).join("")
      : `<li class="muted" style="padding:14px">${EXTS.length ? "Nenhuma extensão com esse filtro." : "Adicione um repositório para ver as extensões."}</li>`;
    $("#exts").querySelectorAll("[data-x]").forEach((b) => b.onclick = async () => {
      b.disabled = true; b.textContent = "…";
      try { await api("/api/local/extensions", { method: "POST", body: { pkg: b.dataset.p, action: b.dataset.x } }); toast("Pronto"); await loadExts(); }
      catch (e) { toast(e.message); b.disabled = false; }
    });
  };
  const loadExts = async () => {
    try { EXTS = await api("/api/local/extensions"); drawExts(); }
    catch (e) { $("#exts").innerHTML = `<li style="padding:14px">${retryBox(e.message, loadExts)}</li>`; }
  };
  ["ext-q", "ext-lang", "ext-inst"].forEach((id) => $("#" + id).addEventListener("input", drawExts));
  $("#ext-nsfw").onchange = async (e) => { await api("/api/local/settings", { method: "PUT", body: { show_nsfw: e.target.checked } }); loadExts(); };
  body.querySelectorAll("[data-known]").forEach((b) => b.onclick = async () => {
    b.disabled = true;
    try { drawRepos(await api("/api/local/repos", { method: "POST", body: { url: b.dataset.known } })); toast("Repositório adicionado"); loadExts(); }
    catch (x) { toast(x.message); } finally { b.disabled = false; }
  });
  $("#addrepo").onsubmit = async (e) => {
    e.preventDefault();
    const url = $("#repo-url").value.trim();
    if (!url) return;
    try { drawRepos(await api("/api/local/repos", { method: "POST", body: { url } })); $("#repo-url").value = ""; toast("Repositório adicionado"); loadExts(); }
    catch (x) { toast(x.message); }
  };
  try { drawRepos(await api("/api/local/repos")); } catch (e) { $("#repos").innerHTML = retryBox(e.message, () => optionsView("fontes")); }
  loadExts();
}

function optKindle(body) {
  const s = SETTINGS;
  body.innerHTML = `<form id="kset" class="panel">
      <h2 style="margin-top:0">Entrega</h2>
      <label for="o-del">Destino padrão dos volumes</label>
      <select id="o-del" name="delivery">${DELIVERY_LOCAL.map(([k, t]) => `<option value="${k}" ${s.delivery === k ? "selected" : ""}>${t}</option>`).join("")}</select>
      <label class="switch"><input type="checkbox" name="auto_copy" ${s.auto_copy ? "checked" : ""}><span>Copiar para o Kindle assim que ficar pronto
        <span class="hint">Se o Kindle não estiver no cabo, o volume espera e vai quando você conectar.</span></span></label>
      <label for="o-kf">Pasta dentro de “documents” no Kindle</label>
      <input id="o-kf" name="kindle_folder" value="${esc(s.kindle_folder)}">
      <label for="o-out">Onde guardar os MOBI no PC</label>
      <input id="o-out" name="output_dir" value="${esc(s.output_dir)}">
      <label class="switch"><input type="checkbox" name="hq_zoom" ${s.hq_zoom ? "checked" : ""}><span>Zoom por quadrinhos em alta qualidade
        <span class="hint">O MOBI guarda imagens maiores para o zoom ficar nítido. Os arquivos ficam maiores.</span></span></label>
      <button class="btn ink block" style="margin-top:14px">Salvar entrega</button>
    </form>
    <h2>Seu Kindle e a conversão</h2>
    <div class="panel">${profileForm(ME, "Salvar Kindle e conversão")}</div>`;
  $("#kset").onsubmit = async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    try {
      await api("/api/local/settings", { method: "PUT", body: { delivery: f.get("delivery"), auto_copy: f.get("auto_copy") === "on",
        kindle_folder: f.get("kindle_folder").trim() || "Mangas", output_dir: f.get("output_dir").trim(), hq_zoom: f.get("hq_zoom") === "on" } });
      toast("Entrega salva");
    } catch (x) { toast(x.message); }
  };
  $("#pf").onsubmit = async (e) => {
    e.preventDefault();
    const err = $("#pf-err"); err.hidden = true;
    try { ME = await api("/api/me", { method: "PUT", body: readProfile(e.target) }); toast("Alterações salvas"); }
    catch (x) { err.hidden = false; err.textContent = x.message; }
  };
}

function optAdvanced(body) {
  const s = SETTINGS, sm = s.smtp;
  body.innerHTML = `<form id="aset" class="panel">
      <h2 style="margin-top:0">Onde procurar os mangás</h2>
      <fieldset class="langs"><legend>Idiomas das fontes consultadas</legend>
        ${LANG_SRC.map(([k, t]) => `<label class="switch"><input type="checkbox" name="src" value="${k}" ${s.source_langs.includes(k) ? "checked" : ""}><span>${t}</span></label>`).join("")}
      </fieldset>
      <label for="o-fs">FlareSolverr (opcional)
        <span class="hint">Ajuda com fontes protegidas pelo Cloudflare. Endereço de um FlareSolverr seu, por exemplo http://localhost:8191.</span></label>
      <input id="o-fs" name="flaresolverr_url" value="${esc(s.flaresolverr_url)}" placeholder="http://localhost:8191">
      <h2>Armazenamento</h2>
      <label for="o-cache">Espaço máximo para páginas baixadas (GB)
        <span class="hint">As páginas ficam guardadas para não baixar de novo. Passando disso, sai o que foi usado há mais tempo. Vale ao reabrir o app.</span></label>
      <input id="o-cache" name="cache_gb" type="number" min="2" max="2000" value="${esc(s.cache_gb)}">
      <label class="switch"><input type="checkbox" name="prefetch" ${s.prefetch ? "checked" : ""}><span>Pré-carregar mangás populares
        <span class="hint">Liga sozinho as fontes dos mangás mais populares quando o app está parado. Usa internet e espaço. Vale ao reabrir o app.</span></span></label>
      <h2>Enviar por e-mail (opcional)</h2>
      <p class="small muted">Só para a entrega “Kindle por e-mail”, sem cabo. Use uma senha de app do seu e-mail e adicione o remetente em amazon.com.br/myk › Lista de e-mails aprovados. O e-mail do seu Kindle fica em Kindle e conversão.</p>
      <div class="row2"><div><label for="o-sh">Servidor SMTP</label><input id="o-sh" name="smtp_host" value="${esc(sm.host)}"></div>
        <div><label for="o-sp">Porta</label><input id="o-sp" name="smtp_port" type="number" value="${esc(sm.port)}"></div></div>
      <label for="o-su">Usuário (seu e-mail)</label><input id="o-su" name="smtp_user" autocomplete="off" value="${esc(sm.user)}">
      <label for="o-spw">Senha de app ${sm.has_password ? `<span class="hint">Já salva. Deixe em branco para manter.</span>` : ""}</label>
      <input id="o-spw" name="smtp_password" type="password" autocomplete="new-password">
      <button class="btn ink block" style="margin-top:14px">Salvar</button>
    </form>`;
  $("#aset").onsubmit = async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    const src = f.getAll("src");
    try {
      await api("/api/local/settings", { method: "PUT", body: {
        source_langs: src.length ? src : ["pt-BR", "en", "all"], flaresolverr_url: f.get("flaresolverr_url").trim(),
        cache_gb: +f.get("cache_gb") || 20, prefetch: f.get("prefetch") === "on",
        smtp: { host: f.get("smtp_host").trim(), port: +f.get("smtp_port") || 587, user: f.get("smtp_user").trim(),
          from: f.get("smtp_user").trim(), password: f.get("smtp_password") } } });
      toast("Opções salvas");
    } catch (x) { toast(x.message); }
  };
}

// ---------------- Prévia no Kindle (simulador) ----------------
// A imagem vem do próprio KCC (mesmos ajustes do arquivo final); aqui só se desenha o aparelho.
const QUAD_ORDER = { rtl: [[1, 0], [0, 0], [1, 1], [0, 1]], ltr: [[0, 0], [1, 0], [0, 1], [1, 1]] };

function kindleFrame(res, pageIdx, mode, quad, rtl, label) {
  const [W, H] = res.screen;
  const p = res.pages[Math.min(pageIdx, res.pages.length - 1)];
  const inner = quad === null
    ? `<img class="ink" src="${p.src}" alt="Página como fica no Kindle">`
    : `<canvas class="ink quad" width="${W}" height="${H}" data-src="${p.src}" data-q="${quad}" data-rtl="${rtl ? 1 : 0}" aria-label="Zoom por quadrinhos, parte ${quad + 1} de 4"></canvas>`;
  return `<figure class="kindle">
    <div class="bezel"><div class="screen" style="aspect-ratio:${W}/${H}">
      <div class="page ${mode === "stk" ? "stk" : ""}">${inner}</div>
      ${mode === "stk" ? `<span class="foot l">Página 2</span><span class="foot r">3%</span>` : ""}
    </div><span class="brand">kindle</span></div>
    <figcaption>${label}</figcaption></figure>`;
}

function drawQuads(root) {
  root.querySelectorAll("canvas.quad").forEach((cv) => {
    const im = new Image();
    im.onload = () => {
      const g = cv.getContext("2d"), q = +cv.dataset.q;
      const [cx, cy] = QUAD_ORDER[cv.dataset.rtl === "1" ? "rtl" : "ltr"][q];
      const sw = im.width / 2, sh = im.height / 2;
      g.fillStyle = "#fff"; g.fillRect(0, 0, cv.width, cv.height);
      const s = Math.min(cv.width / sw, cv.height / sh);   // o Kindle amplia o quadrante até caber na tela
      const dw = sw * s, dh = sh * s;
      g.imageSmoothingQuality = "high";
      g.drawImage(im, cx * sw, cy * sh, sw, sh, (cv.width - dw) / 2, (cv.height - dh) / 2, dw, dh);
    };
    im.src = cv.dataset.src;
  });
}

function previewInfo(res) {
  const [W, H] = res.screen, p = res.pages[0];
  const [x0, y0, x1, y1] = p.box || [0, 0, p.w, p.h];
  const side = Math.round(Math.min(x0, p.w - x1) * W / p.w), top = Math.round(Math.min(y0, p.h - y1) * H / p.h);
  const bands = side > 12 ? `sobram faixas brancas de uns ${side} px nas laterais`
    : top > 12 ? `sobram faixas brancas de uns ${top} px em cima e embaixo` : "o desenho ocupa a tela inteira";
  return `Tela ${W}×${H}: ${bands}.${res.hq ? ` Imagem de ${p.w}×${p.h} para o zoom ficar nítido.` : ""}${res.pages.length > 1 ? ` Página dupla: virou ${res.pages.length} páginas.` : ""}`;
}

async function previewSheet(aid, m, d, volNumber) {
  let dlg = $("#prev");
  if (!dlg) { dlg = document.createElement("dialog"); dlg.id = "prev"; document.body.appendChild(dlg); }
  const vol = d.volumes.find((v) => v.number === volNumber) || d.volumes[0];
  const st = { chapter_id: vol ? vol.chapter_ids[0] : null, page: 2, idx: 0, mode: CONFIG.local ? "mobi" : "stk", quad: null,
               compare: false, model: ME.kindle_model, rtl: ME.rtl !== false, hq: CONFIG.local ? !!(SETTINGS && SETTINGS.hq_zoom) : false };
  const o = Object.assign({}, CONFIG.kcc_defaults, ME.kcc_opts || {});
  dlg.innerHTML = `<div class="prevwrap">
    <header class="prevhead"><h2>Prévia no Kindle · ${esc(m.title)}</h2><button class="linkbtn" id="pv-close">Fechar</button></header>
    <div class="prevgrid">
      <section class="prevstage" aria-live="polite"><div id="pv-frames"><p class="muted"><span class="spin"></span>Convertendo a página com o KCC…</p></div>
        <p class="small muted" id="pv-info"></p>
        <div class="pvnav">
          <button class="btn" id="pv-prev" aria-label="Página anterior">‹</button>
          <span class="small" id="pv-where"></span>
          <button class="btn" id="pv-next" aria-label="Próxima página">›</button>
        </div>
        <div class="chips" role="group" aria-label="Como ver">
          <button data-mode="mobi" aria-pressed="${st.mode === "mobi"}">MOBI pelo cabo</button>
          <button data-mode="stk" aria-pressed="${st.mode === "stk"}">Send to Kindle</button>
          <button id="pv-zoom" aria-pressed="false">Zoom por quadrinhos</button>
          <button id="pv-cmp" aria-pressed="false">Comparar com o perfil salvo</button>
          <button id="pv-real">Ver em tamanho real</button>
        </div>
        <p class="small muted" id="pv-modehint"></p>
      </section>
      <form class="prevctl" id="pv-form">
        <label for="pv-model">Modelo do Kindle</label>
        <select id="pv-model" name="kindle_model">${Object.entries(CONFIG.models).map(([k, t]) => `<option value="${k}" ${k === st.model ? "selected" : ""}>${esc(t)}</option>`).join("")}</select>
        <label class="switch"><input type="checkbox" name="rtl" ${st.rtl ? "checked" : ""}><span>Leitura de mangá (direita para a esquerda)</span></label>
        <label class="switch"><input type="checkbox" name="hq" ${st.hq ? "checked" : ""}><span>Zoom por quadrinhos em alta qualidade<span class="hint">Usado no MOBI pelo cabo. Teste com “Zoom por quadrinhos” e “Ver em tamanho real”.</span></span></label>
        ${advanced(o).replace("<details class=\"adv\">", "<details class=\"adv\" open>")}
        <button class="btn ink block" type="button" id="pv-save">Usar estes ajustes nos próximos volumes</button>
        <p class="small muted">A imagem é gerada pelo mesmo conversor e com os mesmos ajustes do arquivo final. Só o tom do papel e a luz variam de um Kindle para outro.</p>
      </form>
    </div></div>`;
  dlg.showModal();
  const close = () => { dlg.close(); dlg.innerHTML = ""; };
  $("#pv-close").onclick = close;
  dlg.addEventListener("cancel", close, { once: true });
  const form = $("#pv-form");
  let cur = null, saved = null, timer = null, seq = 0;
  const formOpts = () => {
    const p = readProfile(form), f = new FormData(form);
    return { opts: p.kcc_opts, model: f.get("kindle_model"), rtl: f.get("rtl") === "on", hq: f.get("hq") === "on" };
  };
  const draw = () => {
    if (!cur) return;
    const fo = formOpts();
    const one = kindleFrame(cur, st.idx, st.mode, st.quad, fo.rtl, st.compare ? "Com os ajustes ao lado" : "");
    const two = st.compare && saved ? kindleFrame(saved, st.idx, st.mode, st.quad, ME.rtl !== false, "Perfil salvo") : "";
    $("#pv-frames").innerHTML = `<div class="frames ${two ? "two" : ""}">${two}${one}</div>`;
    drawQuads($("#pv-frames"));
    $("#pv-info").textContent = previewInfo(cur) + ` Gerada em ${String(cur.seconds).replace(".", ",")} s.`;
    $("#pv-where").textContent = `Cap. ${num(cur.chapter)} · página ${cur.page + 1} de ${cur.page_count}${cur.pages.length > 1 ? ` (${st.idx + 1}/${cur.pages.length})` : ""}${st.quad !== null ? ` · quadrinho ${st.quad + 1} de 4` : ""}`;
    $("#pv-modehint").textContent = st.mode === "stk"
      ? "Pelo Send to Kindle (e-mail ou site), o Kindle atual coloca margens e o rodapé de página: é assim que aparece."
      : "Pelo cabo, em MOBI, a página usa a tela inteira.";
  };
  const load = async () => {
    const my = ++seq, fo = formOpts();
    $("#pv-frames").insertAdjacentHTML("afterbegin", `<p class="muted pvbusy"><span class="spin"></span>Convertendo com o KCC…</p>`);
    try {
      const body = { chapter_id: st.chapter_id, page: st.page, ...fo };
      const r = await api(`/api/manga/${aid}/preview`, { method: "POST", body });
      if (my !== seq) return;
      cur = r; st.chapter_id = r.chapter_id; st.page = r.page; st.idx = Math.min(st.idx, r.pages.length - 1);
      if (st.compare && !saved) saved = await api(`/api/manga/${aid}/preview`, { method: "POST", body: { chapter_id: st.chapter_id, page: st.page } });
      draw();
    } catch (e) {
      if (my === seq) $("#pv-frames").innerHTML = retryBox(e.message, load);
    }
  };
  const reload = (resetSaved) => { if (resetSaved) saved = null; clearTimeout(timer); timer = setTimeout(load, 500); };
  form.addEventListener("change", () => reload(false));
  $("#pv-prev").onclick = () => {
    if (cur && st.idx > 0) { st.idx--; return draw(); }
    if (st.page > 0) { st.page--; st.idx = 0; reload(true); }
  };
  $("#pv-next").onclick = () => {
    if (cur && st.idx < cur.pages.length - 1) { st.idx++; return draw(); }
    if (!cur || st.page < cur.page_count - 1) { st.page++; st.idx = 0; reload(true); }
  };
  dlg.querySelectorAll("[data-mode]").forEach((b) => b.onclick = () => {
    st.mode = b.dataset.mode;
    dlg.querySelectorAll("[data-mode]").forEach((x) => x.setAttribute("aria-pressed", x === b));
    draw();
  });
  $("#pv-zoom").onclick = (e) => {
    st.quad = st.quad === null ? 0 : st.quad < 3 ? st.quad + 1 : null;
    e.currentTarget.setAttribute("aria-pressed", st.quad !== null);
    e.currentTarget.textContent = st.quad === null ? "Zoom por quadrinhos" : st.quad < 3 ? `Próximo quadrinho (${st.quad + 1}/4)` : "Sair do zoom (4/4)";
    draw();
  };
  $("#pv-cmp").onclick = (e) => {
    st.compare = !st.compare; e.currentTarget.setAttribute("aria-pressed", st.compare);
    if (st.compare && !saved) load(); else draw();
  };
  $("#pv-real").onclick = () => {
    const el = $("#pv-frames .frames > figure:last-child .ink");
    if (!el) return;
    const w = window.open("", "_blank");
    if (!w) { toast("O navegador bloqueou a janela. Permita pop-ups para este app."); return; }
    const src = el.tagName === "CANVAS" ? el.toDataURL("image/png") : el.src;
    w.document.write(`<title>Tamanho real</title><body style="margin:0;background:#888"><img src="${src}" style="display:block;margin:auto;image-rendering:auto;filter:grayscale(1)"></body>`);
  };
  $("#pv-save").onclick = async () => {
    const fo = formOpts();
    try {
      ME = await api("/api/me", { method: "PUT", body: { name: ME.name, kindle_email: ME.kindle_email, kindle_model: fo.model, rtl: fo.rtl, kcc_opts: fo.opts, langs: ME.langs } });
      if (CONFIG.local) await api("/api/local/settings", { method: "PUT", body: { hq_zoom: fo.hq } }).then((s) => { SETTINGS = s; });
      saved = null; toast("Ajustes salvos: os próximos volumes saem assim");
    } catch (e) { toast(e.message); }
  };
  load();
}
