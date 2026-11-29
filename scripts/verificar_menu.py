"""Confere a barra lateral: recolher/expandir, lembrar a escolha e a gaveta do celular.
Mesmo uso do verificar_telas.py (INOVA_AUTH no ambiente)."""
import os

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:59100/"

with sync_playwright() as p:
    nav = p.chromium.launch()
    ctx = nav.new_context(viewport={"width": 1366, "height": 800}, extra_http_headers={"X-Inova-Auth": os.environ["INOVA_AUTH"]})
    pg = ctx.new_page()
    erros = []
    pg.on("pageerror", lambda e: erros.append(str(e)))
    pg.goto(BASE + "#/")
    pg.wait_for_load_state("networkidle")
    larg = lambda: round(pg.locator("#menu").bounding_box()["width"])
    visivel = lambda sel: pg.locator(sel).first.is_visible()
    print("inicio: largura", larg(), "| rótulo Dashboard visível:", visivel("#menu .nav-label"))
    pg.click("#btn-recolher"); pg.wait_for_timeout(400)
    print("recolhido: largura", larg(), "| rótulo visível:", visivel("#menu a[data-rota=painel] .nav-label"), "| title:", pg.get_attribute("#btn-recolher", "title"))
    pg.reload(); pg.wait_for_load_state("networkidle"); pg.wait_for_timeout(300)
    print("depois de recarregar: largura", larg())
    pg.click("#menu a[data-rota=dvrs]"); pg.wait_for_timeout(500)
    print("navegou recolhido:", pg.inner_text("#titulo"))
    pg.click("#btn-recolher"); pg.wait_for_timeout(400)
    print("expandido: largura", larg(), "| Sair (direto, sem gateway) escondido:", not visivel("#btn-sair"))
    pg.set_viewport_size({"width": 390, "height": 800}); pg.wait_for_timeout(300)
    x = lambda: round(pg.locator("#menu").bounding_box()["x"])
    print("celular: menu fora da tela (x<0):", x() < 0)
    pg.click("#btn-menu"); pg.wait_for_timeout(400)
    print("celular aberto: x =", x(), "| largura", larg())
    pg.click("#btn-recolher"); pg.wait_for_timeout(400)
    print("celular fechou pelo ☰:", x() < 0)
    print("erros JS:", erros or "nenhum")
    nav.close()
