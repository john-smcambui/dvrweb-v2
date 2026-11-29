import { api, lojas, nomeLoja } from "../api.js";
import { aviso, fmt, h, seloDvr, tabela, vazio } from "../ui.js";
import { formularioDvr } from "./form_dvr.js";

export async function render(ctx) {
  const filtroLoja = ctx.consulta.get("loja") || "";
  const [dvrs, listaLojas] = await Promise.all([api.get(filtroLoja ? `dvrs?loja=${encodeURIComponent(filtroLoja)}` : "dvrs"), lojas()]);

  if (ctx.sessao.gerente) {
    ctx.acoes(h("button", {
      class: "btn-primario",
      onclick: () => formularioDvr(null, listaLojas, async (novo) => {
        aviso(`DVR '${novo.nome}' cadastrado. Buscando câmeras…`);
        location.hash = `#/dvrs/${novo.id}`;
      }),
    }, "+ Novo DVR"));
  }

  const seletor = h("select", { class: "campo w-auto", onchange: (e) => {
    location.hash = e.target.value ? `#/dvrs?loja=${encodeURIComponent(e.target.value)}` : "#/dvrs";
  } }, h("option", { value: "" }, "Todas as lojas"),
  listaLojas.map((l) => h("option", { value: l.codigo, selected: l.codigo === filtroLoja }, `${l.codigo} · ${l.nome}`)));

  const semLive = dvrs.filter((d) => d.ativo && !d.tem_usuario_live).length;

  return h("div", { class: "space-y-4" },
    h("div", { class: "flex flex-wrap items-center gap-3" }, seletor,
      h("span", { class: "text-sm text-slate-500" }, `${dvrs.length} DVR(s)`)),
    semLive ? h("div", { class: "cartao border-l-4 border-amber-500 px-4 py-2 text-sm" },
      `${semLive} DVR(s) sem usuário só de visualização: as telas de inibição usam o usuário de monitoramento neles. `,
      "Crie no DVR um usuário com permissão só de \"visualização ao vivo\" e cadastre na edição do DVR.") : null,
    dvrs.length ? h("div", { class: "cartao" }, tabela([
      { titulo: "Status", valor: (d) => d.ativo ? seloDvr(d.status) : h("span", { class: "selo-neutro" }, "Desativado") },
      { titulo: "DVR", valor: (d) => h("a", { href: `#/dvrs/${d.id}`, class: "font-medium text-blue-600 hover:underline" }, d.nome) },
      { titulo: "Loja", valor: (d) => nomeLoja(listaLojas, d.loja_codigo) },
      { titulo: "Endereço", valor: (d) => h("span", { class: "font-mono text-xs" }, `${d.ip}:${d.porta_http}`) },
      { titulo: "Modelo", valor: (d) => d.modelo || "—" },
      { titulo: "Câmeras", valor: (d) => d.total_cameras },
      { titulo: "Usuário ao vivo", valor: (d) => d.tem_usuario_live ? h("span", { class: "selo-ok" }, "Sim") : h("span", { class: "selo-aviso" }, "Não") },
      { titulo: "Último contato", valor: (d) => fmt.relativo(d.ultimo_contato_em) },
    ], dvrs)) : vazio("Nenhum DVR cadastrado nessa loja."));
}
