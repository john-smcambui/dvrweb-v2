import { api } from "../api.js";
import { TIPOS_INCIDENTE, aviso, campo, dialogo, fmt, h, seloSeveridade, tabela, vazio } from "../ui.js";

const STATUS = { aberto: ["selo-erro", "Aberto"], reconhecido: ["selo-aviso", "Reconhecido"],
                 resolvido: ["selo-ok", "Resolvido"], verificado: ["selo-ok", "Verificado"] };

function acao(inc, tipo, ctx) {
  const obs = h("textarea", { name: "observacoes", class: "campo", rows: 3, maxlength: 2000 }, inc.observacoes || "");
  const textos = {
    reconhecer: ["Reconhecer incidente", "Reconhecer", "Marca que alguém já está cuidando. Ele continua aberto até ser resolvido."],
    resolver: ["Resolver incidente", "Resolver", inc.tipo === "dvr_offline" || inc.tipo === "erro_autenticacao"
      ? "O sistema vai testar o DVR agora: só fecha se ele responder." : "Fecha o incidente. Se o problema voltar, o coletor abre outro."],
  }[tipo];
  dialogo(textos[0], h("div", { class: "space-y-3" }, h("p", { class: "text-sm" }, inc.descricao),
    h("p", { class: "text-xs text-slate-500" }, textos[2]), campo("Observações (opcional)", obs)), {
    confirmar: textos[1],
    aoConfirmar: async (f) => {
      await api.post(`incidentes/${inc.id}/${tipo}`, { observacoes: f.get("observacoes").trim() || null });
      aviso(tipo === "resolver" ? "Incidente fechado." : "Incidente reconhecido.");
      window.dispatchEvent(new Event("dvrweb:mudou"));
      ctx.recarregar();
    },
  });
}

export async function render(ctx) {
  const status = ctx.consulta.get("status") ?? "abertos";
  const [lista, dvrs, cameras] = await Promise.all([
    api.get(`incidentes?limite=300${status ? `&status=${status}` : ""}`), api.get("dvrs"), api.get("cameras"),
  ]);
  const dvr = Object.fromEntries(dvrs.map((d) => [d.id, d]));
  const cam = Object.fromEntries(cameras.map((c) => [c.id, c]));
  const filtros = [["abertos", "Abertos"], ["resolvido", "Resolvidos"], ["verificado", "Verificados"], ["", "Todos"]];

  return h("div", { class: "space-y-4" },
    h("div", { class: "flex flex-wrap gap-2" }, filtros.map(([k, rot]) => h("a", {
      href: `#/incidentes?status=${k}`, class: k === status ? "btn-primario" : "btn-sec" }, rot))),
    lista.length ? h("div", { class: "cartao" }, tabela([
      { titulo: "", valor: (i) => seloSeveridade(i.severidade) },
      { titulo: "Status", valor: (i) => h("span", { class: STATUS[i.status]?.[0] }, STATUS[i.status]?.[1] || i.status) },
      { titulo: "Tipo", valor: (i) => TIPOS_INCIDENTE[i.tipo] || i.tipo },
      { titulo: "Onde", valor: (i) => h("a", { href: `#/dvrs/${i.dvr_id}`, class: "text-blue-600 hover:underline" },
        dvr[i.dvr_id]?.nome || `DVR ${i.dvr_id}`, i.camera_id ? ` · ${cam[i.camera_id]?.nome || "câmera"}` : "") },
      { titulo: "Descrição", valor: (i) => h("span", { class: "text-slate-600", title: i.observacoes || "" }, i.descricao) },
      { titulo: "Aberto", valor: (i) => h("span", { title: fmt.data(i.aberto_em) }, fmt.relativo(i.aberto_em)) },
      { titulo: "Quem", valor: (i) => i.resolvido_por || i.reconhecido_por || "—" },
      { titulo: "", valor: (i) => h("div", { class: "flex gap-1 justify-end" },
        i.status === "aberto" ? h("button", { class: "btn-sec px-2 py-1 text-xs", onclick: () => acao(i, "reconhecer", ctx) }, "Reconhecer") : null,
        ["aberto", "reconhecido"].includes(i.status) ? h("button", { class: "btn-sec px-2 py-1 text-xs", onclick: () => acao(i, "resolver", ctx) }, "Resolver") : null) },
    ], lista)) : vazio(status === "abertos" ? "Nenhum incidente aberto. Tudo certo." : "Nenhum incidente nesse filtro."));
}
