import { api, lojas, nomeLoja } from "../api.js";
import { h, vazio } from "../ui.js";

export async function render(ctx) {
  const [mosaicos, cameras, listaLojas] = await Promise.all([api.get("mosaicos"), api.get("cameras"), lojas()]);
  const cam = Object.fromEntries(cameras.map((c) => [c.id, c]));
  if (ctx.sessao.gerente) ctx.acoes(h("a", { href: "#/mosaicos/novo", class: "btn-primario" }, "+ Novo mosaico"));

  return h("div", { class: "space-y-4" },
    h("p", { class: "text-sm text-slate-500" },
      "Cada mosaico é um layout de até 4 câmeras. Qual tela de inibição mostra qual mosaico é escolhido no TV'sWEB (aba Quiosques)."),
    mosaicos.length ? h("div", { class: "grid sm:grid-cols-2 xl:grid-cols-3 gap-4" }, mosaicos.map((m) => {
      const slots = m.grade === "1x1" ? 1 : 4;
      const porPos = Object.fromEntries(m.tiles.map((t) => [t.posicao, cam[t.camera_id]]));
      return h("a", { href: `#/mosaicos/${m.id}`, class: "cartao block hover:border-blue-600" },
        h("div", { class: `grid ${slots === 1 ? "grid-cols-1" : "grid-cols-2"} gap-px bg-slate-200 aspect-video` },
          Array.from({ length: slots }, (_, i) => h("div", { class: "bg-slate-900 text-slate-300 text-xs flex items-center justify-center p-1 text-center" },
            porPos[i]?.nome || "vazio"))),
        h("div", { class: "p-3" },
          h("div", { class: "flex items-center gap-2" }, h("p", { class: "font-medium" }, m.nome),
            h("span", { class: "ml-auto selo-neutro" }, `${m.grade} · ${m.qualidade}`)),
          h("p", { class: "text-xs text-slate-500 mt-1" },
            `${nomeLoja(listaLojas, m.loja_codigo)} · ~${m.banda_estimada_mbps ?? 0} Mbps por tela · versão ${m.versao}`),
          m.alertas.length ? h("p", { class: "text-xs text-amber-700 mt-1" }, `${m.alertas.length} aviso(s)`) : null));
    })) : vazio("Nenhum mosaico ainda."));
}
