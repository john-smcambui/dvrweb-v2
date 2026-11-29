import { api, lojas, nomeLoja } from "../api.js";
import { TIPOS_INCIDENTE, cartao, fmt, h, seloDvr, seloSeveridade, tabela } from "../ui.js";

function numero(rotulo, valor, destaque) {
  const cor = destaque === "erro" ? "text-red-600" : destaque === "aviso" ? "text-amber-600" : destaque === "ok" ? "text-emerald-600" : "text-slate-900";
  return h("div", { class: "cartao p-4" },
    h("p", { class: "text-xs font-medium text-slate-500 uppercase" }, rotulo),
    h("p", { class: `text-2xl font-bold mt-1 ${cor}` }, valor));
}

export async function render(ctx) {
  const [resumo, dvrs, incidentes, listaLojas] = await Promise.all([
    api.get("resumo"), api.get("dvrs"), api.get("incidentes?status=abertos&limite=10"), lojas(),
  ]);
  const problemas = resumo.dvrs.total - (resumo.dvrs.online || 0);
  const nomeDvr = Object.fromEntries(dvrs.map((d) => [d.id, d.nome]));

  ctx.acoes(h("button", { class: "btn-sec", onclick: ctx.recarregar }, "Atualizar"));

  // Agrupa por loja para a visão "como está cada loja".
  const porLoja = {};
  for (const d of dvrs.filter((x) => x.ativo)) (porLoja[d.loja_codigo] ||= []).push(d);

  return h("div", { class: "space-y-4" },
    h("div", { class: "grid grid-cols-2 lg:grid-cols-4 gap-3" },
      numero("DVRs com problema", `${problemas} / ${resumo.dvrs.total}`, problemas ? "erro" : null),
      numero("Câmeras ativas", resumo.cameras.ativas),
      numero("Câmeras sem gravação", resumo.cameras.sem_gravacao, resumo.cameras.sem_gravacao ? "erro" : null),
      numero("Incidentes abertos", resumo.incidentes_abertos.total,
        resumo.incidentes_abertos.critico ? "erro" : resumo.incidentes_abertos.total ? "aviso" : null)),

    h("div", { class: "grid lg:grid-cols-2 gap-4" },
      cartao("Lojas",
        Object.keys(porLoja).length ? h("div", { class: "divide-y divide-slate-100" },
          Object.entries(porLoja).sort().map(([loja, lista]) => h("div", { class: "py-2" },
            h("p", { class: "text-xs font-medium text-slate-500 mb-1" }, nomeLoja(listaLojas, loja)),
            lista.map((d) => h("a", { href: `#/dvrs/${d.id}`, class: "flex items-center gap-2 py-1 hover:text-blue-600" },
              seloDvr(d.status), h("span", { class: "font-medium" }, d.nome),
              h("span", { class: "ml-auto text-xs text-slate-500" }, `${d.total_cameras} câm · ${fmt.relativo(d.ultimo_contato_em)}`))))))
          : h("p", { class: "text-sm text-slate-500" }, "Nenhum DVR ativo cadastrado.")),

      cartao(h("div", { class: "flex items-center w-full" }, h("h2", { class: "cartao-titulo" }, "Incidentes abertos"),
          h("a", { href: "#/incidentes", class: "ml-auto text-xs text-blue-600 hover:underline" }, "ver todos")),
        tabela([
          { titulo: "", valor: (i) => seloSeveridade(i.severidade) },
          { titulo: "Tipo", valor: (i) => TIPOS_INCIDENTE[i.tipo] || i.tipo },
          { titulo: "DVR", valor: (i) => nomeDvr[i.dvr_id] || i.dvr_id },
          { titulo: "Desde", valor: (i) => fmt.relativo(i.aberto_em) },
        ], incidentes, { vazioTexto: "Nenhum incidente aberto." }))));
}
