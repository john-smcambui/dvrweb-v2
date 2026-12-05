// Mapas: planta da loja com um pino por câmera, colorido pelo estado dela.
// Clicar no pino mostra foto de campo, foto ao vivo e atalhos. Gerente posiciona pinos
// (clicar no mapa para incluir, arrastar para mover).
import { api } from "../api.js";
import { aviso, campo, cartao, dialogo, h, limpar, seloSimNao, vazio } from "../ui.js";

function corPino(c) {
  if (!c) return "bg-slate-400";
  if (!c.ativa) return "bg-slate-400";
  if (c.sinal_video === false) return "bg-red-600";
  if (c.gravando === false) return "bg-amber-500";
  return "bg-emerald-600";
}

export async function render(ctx) {
  const lista = await api.get("mapas");
  if (!lista.length) return vazio("Nenhuma loja com plantas na pasta de campo (cameras-lojas/<loja>/Mapas).");

  const opcoes = lista.flatMap((l) => l.mapas.map((m) => ({ loja: l.loja_codigo, lojaNome: l.loja_nome, ...m })));
  const chave = (o) => `${o.loja}|${o.arquivo}`;
  let atual = opcoes.find((o) => chave(o) === ctx.consulta.get("mapa")) || opcoes[0];
  const gerente = ctx.sessao.gerente;
  let editando = false;

  const area = h("div", { class: "relative select-none" });
  const painel = h("div", { class: "space-y-3" });
  const btnEditar = gerente ? h("button", { class: "btn-sec", onclick: () => {
    editando = !editando;
    limpar(btnEditar, editando ? "Concluir edição" : "Editar posições");
    btnEditar.className = editando ? "btn-primario" : "btn-sec";
    area.classList.toggle("cursor-crosshair", editando);
    aviso(editando ? "Clique no mapa para incluir uma câmera; arraste um pino para mover." : "Edição concluída.");
  } }, "Editar posições") : null;

  const seletor = h("select", { class: "campo w-auto", onchange: (e) => {
    atual = opcoes.find((o) => chave(o) === e.target.value);
    history.replaceState(null, "", `#/mapas?mapa=${encodeURIComponent(chave(atual))}`);
    carregar();
  } }, opcoes.map((o) => h("option", { value: chave(o), selected: o === atual }, `${o.loja} · ${o.lojaNome} — ${o.arquivo.replace(/\.[^.]+$/, "")}`)));

  ctx.acoes(btnEditar);

  let cameras = [], camPorId = {}, pinos = [], dvrs = {};

  async function carregar() {
    limpar(area, h("p", { class: "text-sm text-slate-500 p-4" }, "Carregando planta…"));
    limpar(painel, h("p", { class: "text-sm text-slate-500" }, "Clique num pino para ver a câmera."));
    const [cams, ps, ds] = await Promise.all([
      api.get(`cameras?loja=${encodeURIComponent(atual.loja)}`),
      api.get(`mapas/pinos?loja=${encodeURIComponent(atual.loja)}&arquivo=${encodeURIComponent(atual.arquivo)}`),
      api.get(`dvrs?loja=${encodeURIComponent(atual.loja)}`),
    ]);
    cameras = cams; pinos = ps;
    camPorId = Object.fromEntries(cams.map((c) => [c.id, c]));
    dvrs = Object.fromEntries(ds.map((d) => [d.id, d]));
    const img = h("img", { src: `api/v1/mapas/imagem?loja=${encodeURIComponent(atual.loja)}&arquivo=${encodeURIComponent(atual.arquivo)}`,
      class: "w-full h-auto block rounded border border-slate-200 bg-white", draggable: "false", alt: atual.arquivo });
    img.addEventListener("click", (ev) => editando && incluir(ev, img));
    limpar(area, img, pinos.map(desenharPino));
  }

  function desenharPino(p) {
    const c = camPorId[p.camera_id];
    const el = h("button", {
      class: `absolute -translate-x-1/2 -translate-y-1/2 h-6 min-w-6 px-1 rounded-full border-2 border-white shadow text-[10px] font-bold text-white ${corPino(c)}`,
      style: `left:${p.x_pct}%;top:${p.y_pct}%`, title: c ? `${c.nome} (canal ${c.canal})` : "câmera removida",
    }, c ? c.canal : "?");
    let arrastou = false;
    el.addEventListener("click", (ev) => { ev.stopPropagation(); if (!arrastou) mostrar(p); arrastou = false; });
    if (gerente) {
      el.addEventListener("pointerdown", (ev) => {
        if (!editando) return;
        ev.preventDefault();
        el.setPointerCapture(ev.pointerId);
        const caixa = area.getBoundingClientRect();
        const mover = (e) => {
          arrastou = true;
          p.x_pct = Math.min(100, Math.max(0, ((e.clientX - caixa.left) / caixa.width) * 100));
          p.y_pct = Math.min(100, Math.max(0, ((e.clientY - caixa.top) / caixa.height) * 100));
          el.style.left = `${p.x_pct}%`; el.style.top = `${p.y_pct}%`;
        };
        const soltar = async () => {
          el.removeEventListener("pointermove", mover);
          if (!arrastou) return;
          try { await api.patch(`mapas/pinos/${p.id}`, { x_pct: p.x_pct, y_pct: p.y_pct }); } catch (e) { aviso(e.message, "erro"); }
        };
        el.addEventListener("pointermove", mover);
        el.addEventListener("pointerup", soltar, { once: true });
      });
    }
    return el;
  }

  function incluir(ev, img) {
    const caixa = img.getBoundingClientRect();
    const x = ((ev.clientX - caixa.left) / caixa.width) * 100, y = ((ev.clientY - caixa.top) / caixa.height) * 100;
    const noMapa = new Set(pinos.map((p) => p.camera_id));
    const livres = cameras.filter((c) => c.ativa && !noMapa.has(c.id));
    if (!livres.length) return aviso("Todas as câmeras ativas desta loja já estão neste mapa.", "aviso");
    const sel = h("select", { name: "camera", class: "campo", required: true },
      livres.map((c) => h("option", { value: c.id }, `${dvrs[c.dvr_id]?.nome ?? ""} · ${c.canal} · ${c.nome}`)));
    dialogo("Incluir câmera no mapa", campo("Câmera", sel), {
      confirmar: "Incluir",
      aoConfirmar: async (f) => {
        const p = await api.post("mapas/pinos", { loja_codigo: atual.loja, arquivo_mapa: atual.arquivo,
          camera_id: Number(f.get("camera")), x_pct: x, y_pct: y });
        pinos.push(p);
        area.append(desenharPino(p));
      },
    });
  }

  function mostrar(p) {
    const c = camPorId[p.camera_id];
    if (!c) return limpar(painel, h("p", { class: "text-sm" }, "Câmera não existe mais."));
    const fotoVivo = h("div", { class: "aspect-video bg-slate-900 rounded flex items-center justify-center text-xs text-slate-400" },
      h("button", { class: "btn-sec text-xs", onclick: () => limpar(fotoVivo,
        h("img", { src: `api/v1/cameras/${c.id}/foto?t=${Date.now()}`, class: "w-full h-full object-contain rounded", alt: "ao vivo",
          onerror: (e) => e.target.replaceWith(h("span", {}, "DVR não entregou imagem agora")) })) }, "Ver foto ao vivo"),
      h("a", { href: `#/aovivo/${c.id}`, class: "btn-sec text-xs ml-2" }, "Vídeo ao vivo"));
    limpar(painel, cartao(c.nome,
      h("p", { class: "text-xs text-slate-500" }, `${dvrs[c.dvr_id]?.nome ?? "DVR"} · canal ${c.canal}`),
      h("div", { class: "flex gap-2 my-2" }, seloSimNao(c.sinal_video, "Sinal OK", "Sem sinal"), seloSimNao(c.gravando, "Gravando", "Sem gravação")),
      h("p", { class: "rotulo mt-2" }, "Foto de campo (enquadramento esperado)"),
      h("img", { src: `api/v1/cameras/${c.id}/foto-campo`, class: "w-full rounded border border-slate-200", alt: "foto de campo",
        onerror: (e) => e.target.replaceWith(h("p", { class: "text-xs text-slate-500" }, "Sem foto de campo.")) }),
      h("p", { class: "rotulo mt-3" }, "Agora"), fotoVivo,
      h("div", { class: "flex flex-wrap gap-2 mt-3" },
        h("a", { class: "btn-sec text-xs", href: `#/gravacoes?camera=${c.id}` }, "Gravações"),
        h("a", { class: "btn-sec text-xs", href: `#/dvrs/${c.dvr_id}` }, "DVR"),
        gerente ? h("button", { class: "btn-perigo text-xs", onclick: async () => {
          await api.del(`mapas/pinos/${p.id}`);
          pinos = pinos.filter((x) => x.id !== p.id);
          limpar(area, area.firstChild, pinos.map(desenharPino));
          limpar(painel, h("p", { class: "text-sm text-slate-500" }, "Pino removido."));
        } }, "Tirar do mapa") : null)));
  }

  const legenda = h("div", { class: "flex flex-wrap gap-3 text-xs text-slate-600" },
    [["bg-emerald-600", "OK"], ["bg-amber-500", "Sem gravação"], ["bg-red-600", "Sem sinal"], ["bg-slate-400", "Desativada"]]
      .map(([c, t]) => h("span", { class: "inline-flex items-center gap-1" }, h("span", { class: `inline-block h-3 w-3 rounded-full ${c}` }), t)));

  carregar();
  return h("div", { class: "space-y-3" },
    h("div", { class: "flex flex-wrap items-center gap-3" }, seletor, legenda),
    h("div", { class: "grid lg:grid-cols-[1fr_20rem] gap-4 items-start" }, h("div", { class: "cartao p-2 overflow-auto" }, area), painel));
}
