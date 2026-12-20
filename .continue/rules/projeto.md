---
name: Regras do manga2kindle
alwaysApply: true
---
- Antes de mudar código, leia ARCHITECTURE.md (mapa dos arquivos, filas, dados e armadilhas).
- Faça mudanças pequenas, de um assunto só, e diga quais arquivos vai tocar.
- Textos do app e mensagens de erro em português do Brasil, curtos, sempre "para" (nunca "pra").
- Rotas novas em src/manga2kindle/server/app.py usam Depends(current_user) e HTTPException com mensagem em português.
- Trabalho demorado (rede, KCC, conversão) vai para um worker, nunca direto na rota.
- Coluna nova no banco: SCHEMA e também DB._migrate em db.py.
- --hq no KCC só no MOBI (app do PC, zoom por quadrinhos); não converta páginas para PNG, não descarte imagens pequenas.
- Livros só de fontes legais (domínio público ou arquivos da própria pessoa). Nada de Anna's Archive, LibGen, Z-Library.
- Nunca escreva senhas ou tokens no código; segredos ficam no .env.
- Depois de mudar, rode: pytest -q
