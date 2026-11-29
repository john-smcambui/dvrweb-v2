"""Abre cada página do DVRweb v2 num Chromium headless e relata erros.

Uso (no servidor):
  docker run --rm --network host -v "$PWD/scripts:/s" -v /tmp/dvrweb2_telas:/out \
    mcr.microsoft.com/playwright/python:v1.49.0-noble python /s/verificar_telas.py [nivel]

Precisa de INOVA_AUTH (token assinado), ex.: -e INOVA_AUTH="$(docker exec dvrweb2_api python -c \"from app.core.acesso import assinar; from app.core.config import settings; print(assinar('teste', 'administrador', settings.gateway_hmac_key))\")". O nível vai no token; passe "operador" para
conferir que os botões de edição somem. Salva screenshots JPEG pequenos em /out.
"""
import os
import sys

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:59100/"
NIVEL = sys.argv[1] if len(sys.argv) > 1 else "administrador"
PAGINAS = ["#/", "#/dvrs", "#/dvrs/5", "#/cameras", "#/cameras?filtro=bitrate", "#/mosaicos", "#/mosaicos/1", "#/mosaicos/novo", "#/gravacoes", "#/mapas", "#/incidentes"]

with sync_playwright() as p:
    nav = p.chromium.launch()
    ctx = nav.new_context(viewport={"width": 1366, "height": 860},
                          extra_http_headers={"X-Inova-Auth": os.environ["INOVA_AUTH"]})   # token assinado: ver docstring
    pg = ctx.new_page()
    erros = []
    pg.on("console", lambda m: m.type in ("error", "warning") and erros.append(f"console {m.type}: {m.text}"))
    pg.on("pageerror", lambda e: erros.append(f"pageerror: {e}"))
    pg.on("response", lambda r: r.status >= 400 and erros.append(f"HTTP {r.status} {r.url}"))
    for rota in PAGINAS:
        erros.clear()
        pg.goto(BASE + rota)
        pg.wait_for_load_state("networkidle")
        pg.wait_for_timeout(800)
        titulo = pg.inner_text("#titulo")
        texto = pg.inner_text("#conteudo")
        botoes = [b.strip() for b in pg.locator("#acoes-topo button, #acoes-topo a").all_inner_texts()]
        falhou = "Não foi possível carregar" in texto
        print(f"{'ERRO' if falhou or erros else 'ok  '} {rota:28} título='{titulo}' botões={botoes} texto={len(texto)}c")
        for e in erros:
            print("      ", e[:200])
        if falhou:
            print("      ", texto[:300])
        nome = rota.strip("#/").replace("/", "_").replace("?", "_").replace("=", "-") or "painel"
        pg.screenshot(path=f"/out/{NIVEL}_{nome}.jpg", type="jpeg", quality=55, full_page=True)
    # Celular
    pg.set_viewport_size({"width": 390, "height": 800})
    pg.goto(BASE + "#/dvrs/5")
    pg.wait_for_load_state("networkidle")
    pg.wait_for_timeout(500)
    larg = pg.evaluate("document.documentElement.scrollWidth")
    print(f"celular #/dvrs/2: largura da página {larg}px (viewport 390)")
    pg.screenshot(path=f"/out/{NIVEL}_celular_dvr.jpg", type="jpeg", quality=55)
    nav.close()
