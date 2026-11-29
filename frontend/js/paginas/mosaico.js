// Editor de mosaico: grade 1x1/2x2, uma câmera por posição, com foto ao vivo
// de cada câmera para conferir o enquadramento antes de salvar.
import { api, lojas } from "../api.js";
import { aviso, campo, dialogo, fmt, h, limpar } from "../ui.js";

export async function render(ctx) {
  const novo = ctx.params[0] === "novo";
  const [mosaico, cameras, dvrs, listaLojas] = await Promise.all([
    novo ? Promise.resolve(null) : api.get(`mosaicos/${ctx.params[0]}`),
    api.get("cameras?so_ativas=true"), api.get("dvrs"), lojas(),
  ]);
  const gerente = ctx.sessao.gerente;
  ctx.titulo(novo ? "Novo mosaico" : mosaico.nome);

  const estado = {
    nome: mosaico?.nome || "", loja: mosaico?.loja_codigo || "", grade: mosaico?.grade || "2x2",
    qualidade: mosaico?.qualidade || "main",
    tiles: Object.fromEntries((mosaico?.tiles || []).map((t) => [t.posicao, t.camera_id])),
  };
  const dvrPorId = Object.fromEntries(dvrs.map((d) => [d.id, d]));
  const camPorId = Object.fromEntries(cameras.map((c) => [c.id, c]));

  const grade = h("div");
  const resumo = h("div", { class: "text-sm space-y-1" });

  function opcoesCameras(selecionada) {
    const visiveis = cameras.filter((c) => !estado.loja || dvrPorId[c.dvr_id]?.loja_codigo === estado.loja);
    const porDvr = {};
    for (const c of visiveis) (porDvr[c.dvr_id] ||= []).push(c);
    return [h("option", { value: "" }, "— vazio —"),
      Object.entries(porDvr).map(([dvrId, lista]) => h("optgroup", { label: dvrPorId[dvrId]?.nome || `DVR ${dvrId}` },
        lista.map((c) => h("option", { value: c.id, selected: c.id === selecionada }, `${c.canal} · ${c.nome}`))))];
  }

  function desenhar() {
    const slots = estado.grade === "1x1" ? 1 : 4;
    limpar(grade, h("div", { class: `grid ${slots === 1 ? "grid-cols-1 max-w-2xl" : "grid-cols-1 sm:grid-cols-2"} gap-3` },
      Array.from({ length: slots }, (_, pos) => {
        const camId = estado.tiles[pos];
        const c = camPorId[camId];
        return h("div", { class: "cartao overflow-hidden" },
          h("div", { class: "aspect-video bg-slate-900 flex items-center justify-center text-slate-500 text-sm relative" },
            c ? h("img", { src: `api/v1/cameras/${c.id}/foto?t=${Date.now()}`, alt: c.nome, class: "w-full h-full object-contain", loading: "lazy",
              onerror: (e) => { e.target.replaceWith(h("span", {}, "sem imagem agora")); } }) : `Posição ${pos + 1}`,
            c ? h("span", { class: "absolute bottom-1 left-1 bg-black/70 text-white text-xs px-1.5 py-0.5 rounded" }, c.nome) : null),
          h("div", { class: "p-2 space-y-1" },
            h("select", { class: "campo", disabled: !gerente, onchange: (e) => {
              estado.tiles[pos] = e.target.value ? Number(e.target.value) : undefined; desenhar(); } }, opcoesCameras(camId)),
            c ? h("p", { class: "text-xs text-slate-500 font-mono" },
              `${c[`${estado.qualidade}_codec`] || "?"} ${fmt.resolucao(c[`${estado.qualidade}_largura`], c[`${estado.qualidade}_altura`])} · ${fmt.kbps(c[`${estado.qualidade}_bitrate_kbps`])}`) : null));
      })));
    // Banda estimada local (o servidor recalcula ao salvar, com os limites de cada DVR).
    const kbps = Object.entries(estado.tiles).filter(([p, id]) => id && Number(p) < slots)
      .reduce((s, [, id]) => s + (camPorId[id]?.[`${estado.qualidade}_bitrate_kbps`] || (estado.qualidade === "main" ? 4096 : 512)), 0);
    limpar(resumo, h("p", {}, `Banda estimada por tela: `, h("strong", {}, fmt.kbps(kbps))),
      (mosaico?.alertas || []).map((a) => h("p", { class: "text-amber-700" }, a)));
  }

  const formulario = h("div", { class: "cartao p-4 grid sm:grid-cols-4 gap-3" },
    campo("Nome", h("input", { class: "campo", value: estado.nome, maxlength: 120, disabled: !gerente, oninput: (e) => { estado.nome = e.target.value; } })),
    campo("Loja", h("select", { class: "campo", disabled: !gerente, onchange: (e) => { estado.loja = e.target.value; desenhar(); } },
      h("option", { value: "" }, "Todas"), listaLojas.map((l) => h("option", { value: l.codigo, selected: l.codigo === estado.loja }, `${l.codigo} · ${l.nome}`)))),
    campo("Grade", h("select", { class: "campo", disabled: !gerente, onchange: (e) => { estado.grade = e.target.value; desenhar(); } },
      ["2x2", "1x1"].map((g) => h("option", { value: g, selected: g === estado.grade }, g === "2x2" ? "2×2 (4 câmeras)" : "1×1 (tela cheia)")))),
    campo("Qualidade", h("select", { class: "campo", disabled: !gerente, onchange: (e) => { estado.qualidade = e.target.value; desenhar(); } },
      h("option", { value: "main", selected: estado.qualidade === "main" }, "Main stream (máxima)"),
      h("option", { value: "sub", selected: estado.qualidade === "sub" }, "Sub stream (leve)"))));

  async function salvar() {
    const slots = estado.grade === "1x1" ? 1 : 4;
    const corpo = {
      nome: estado.nome.trim(), loja_codigo: estado.loja || null, grade: estado.grade, qualidade: estado.qualidade,
      tiles: Object.entries(estado.tiles).filter(([p, id]) => id && Number(p) < slots).map(([p, id]) => ({ posicao: Number(p), camera_id: id })),
    };
    if (!corpo.nome) return aviso("Dê um nome ao mosaico.", "aviso");
    try {
      const salvo = novo ? await api.post("mosaicos", corpo) : await api.put(`mosaicos/${mosaico.id}`, corpo);
      aviso(salvo.alertas.length ? `Salvo, com ${salvo.alertas.length} aviso(s).` : "Mosaico salvo.", salvo.alertas.length ? "aviso" : "ok");
      if (novo) location.hash = `#/mosaicos/${salvo.id}`; else ctx.recarregar();
    } catch (e) { aviso(e.message, "erro"); }
  }

  if (gerente) {
    ctx.acoes(
      !novo ? h("button", { class: "btn-perigo", onclick: () => dialogo("Excluir mosaico",
        h("p", { class: "text-sm" }, `Excluir '${mosaico.nome}'? Telas do TV'sWEB que usam este mosaico ficam sem câmeras.`),
        { confirmar: "Excluir", perigo: true, aoConfirmar: async () => { await api.del(`mosaicos/${mosaico.id}`); aviso("Mosaico excluído."); location.hash = "#/mosaicos"; } }) }, "Excluir") : null,
      h("button", { class: "btn-primario", onclick: salvar }, "Salvar"));
  }

  desenhar();
  return h("div", { class: "space-y-4" },
    h("a", { href: "#/mosaicos", class: "text-sm text-blue-600 hover:underline" }, "← Mosaicos"),
    formulario, grade, h("div", { class: "cartao px-4 py-3" }, resumo));
}
