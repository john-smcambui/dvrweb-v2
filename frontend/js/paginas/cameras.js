import { api, lojas, nomeLoja } from "../api.js";
import { fmt, h, seloSimNao, tabela, vazio } from "../ui.js";
import { bitrateBaixo } from "./dvr.js";

export async function render(ctx) {
  const loja = ctx.consulta.get("loja") || "";
  const problema = ctx.consulta.get("filtro") || "";
  const [cameras, dvrs, listaLojas] = await Promise.all([
    api.get(loja ? `cameras?loja=${encodeURIComponent(loja)}` : "cameras"), api.get("dvrs"), lojas(),
  ]);
  const dvrPorId = Object.fromEntries(dvrs.map((d) => [d.id, d]));

  const filtros = {
    "": ["Todas", () => true],
    sem_gravacao: ["Sem gravação", (c) => c.ativa && c.gravando === false],
    sem_sinal: ["Sem sinal", (c) => c.ativa && c.sinal_video === false],
    bitrate: ["Bitrate baixo", (c) => c.ativa && bitrateBaixo(c)],
    h265: ["H.265", (c) => c.main_codec === "H.265"],
    inativas: ["Desativadas", (c) => !c.ativa],
  };
  const lista = cameras.filter(filtros[problema]?.[1] || filtros[""][1]);
  const ir = (l, f) => { const q = new URLSearchParams({ ...(l && { loja: l }), ...(f && { filtro: f }) }); location.hash = `#/cameras${q.size ? `?${q}` : ""}`; };

  return h("div", { class: "space-y-4" },
    h("div", { class: "flex flex-wrap items-center gap-2" },
      h("select", { class: "campo w-auto", onchange: (e) => ir(e.target.value, problema) },
        h("option", { value: "" }, "Todas as lojas"),
        listaLojas.map((l) => h("option", { value: l.codigo, selected: l.codigo === loja }, `${l.codigo} · ${l.nome}`))),
      Object.entries(filtros).map(([k, [rot, fn]]) => h("button", {
        class: k === problema ? "btn-primario" : "btn-sec", onclick: () => ir(loja, k),
      }, `${rot} (${cameras.filter(fn).length})`))),
    lista.length ? h("div", { class: "cartao" }, tabela([
      { titulo: "Câmera", valor: (c) => h("span", { class: c.ativa ? "font-medium" : "text-slate-400" }, c.nome) },
      { titulo: "DVR", valor: (c) => h("a", { href: `#/dvrs/${c.dvr_id}`, class: "text-blue-600 hover:underline" }, `${dvrPorId[c.dvr_id]?.nome ?? c.dvr_id} · canal ${c.canal}`) },
      { titulo: "Loja", valor: (c) => nomeLoja(listaLojas, dvrPorId[c.dvr_id]?.loja_codigo) },
      { titulo: "Sinal", valor: (c) => seloSimNao(c.sinal_video, "OK", "Sem sinal") },
      { titulo: "Gravando", valor: (c) => seloSimNao(c.gravando, "Sim", "Não") },
      { titulo: "Main", valor: (c) => h("span", { class: `font-mono text-xs ${bitrateBaixo(c) ? "text-amber-700" : ""}` },
        c.main_codec ? `${c.main_codec} ${fmt.resolucao(c.main_largura, c.main_altura)} ${fmt.kbps(c.main_bitrate_kbps)}` : "—") },
      { titulo: "Atualizada", valor: (c) => fmt.relativo(c.sincronizada_em) },
      { titulo: "", valor: (c) => c.ativa ? h("a", { href: `#/aovivo/${c.id}`, class: "text-blue-600 hover:underline whitespace-nowrap" }, "Ao vivo") : "" },
    ], lista)) : vazio("Nenhuma câmera nesse filtro."));
}
