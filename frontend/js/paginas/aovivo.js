// Câmeras ao vivo no navegador, como a aba "Ao Vivo" do v1: o servidor lê o RTSP do DVR e
// entrega MP4 fragmentado na hora (sem disco). Sub-stream por padrão para não pesar na rede da loja.
import { api, lojas } from "../api.js";
import { campo, h, limpar } from "../ui.js";

const GRADES = { 1: "grid-cols-1 max-w-4xl", 4: "grid-cols-1 sm:grid-cols-2", 9: "grid-cols-2 lg:grid-cols-3" };

export async function render(ctx) {
  const [cameras, dvrs, listaLojas] = await Promise.all([api.get("cameras?so_ativas=true"), api.get("dvrs"), lojas()]);
  const dvrPorId = Object.fromEntries(dvrs.map((d) => [d.id, d]));
  const camPorId = Object.fromEntries(cameras.map((c) => [c.id, c]));
  const inicial = camPorId[Number(ctx.params[0])];   // #/aovivo/12 abre só essa câmera
  const estado = { loja: inicial ? dvrPorId[inicial.dvr_id]?.loja_codigo || "" : "", grade: inicial ? 1 : 4,
                   principal: false, tiles: inicial ? [inicial.id] : [] };
  const grade = h("div");

  // tirar o src encerra a conexão, e o servidor mata o ffmpeg daquela câmera
  const parar = (onde) => onde.querySelectorAll("video").forEach((v) => { v.removeAttribute("src"); v.load(); });
  addEventListener("hashchange", () => parar(grade), { once: true });

  function opcoes(selecionada) {
    const visiveis = cameras.filter((c) => !estado.loja || dvrPorId[c.dvr_id]?.loja_codigo === estado.loja);
    const porDvr = {};
    for (const c of visiveis) (porDvr[c.dvr_id] ||= []).push(c);
    return [h("option", { value: "" }, "— escolha a câmera —"),
      Object.entries(porDvr).map(([dvrId, lista]) => h("optgroup", { label: dvrPorId[dvrId]?.nome || `DVR ${dvrId}` },
        lista.map((c) => h("option", { value: c.id, selected: c.id === selecionada }, `${c.canal} · ${c.nome}`))))];
  }

  function tile(pos) {
    const c = camPorId[estado.tiles[pos]];
    const el = h("div", { class: "cartao overflow-hidden" },
      h("div", { class: "aspect-video bg-slate-900 flex items-center justify-center text-slate-400 text-sm relative" },
        c ? h("video", { src: `api/v1/gravacoes/ao-vivo?camera_id=${c.id}&principal=${estado.principal}`, autoplay: true, muted: true,
          playsinline: true, class: "w-full h-full object-contain",
          onerror: (e) => e.target.replaceWith(h("span", {}, "A câmera não respondeu agora.")) }) : `Posição ${pos + 1}`,
        c ? h("span", { class: "absolute bottom-1 left-1 bg-black/70 text-white text-xs px-1.5 py-0.5 rounded" }, c.nome) : null),
      h("div", { class: "p-2" }, h("select", { class: "campo", "aria-label": `Câmera da posição ${pos + 1}`, onchange: (e) => {
        estado.tiles[pos] = e.target.value ? Number(e.target.value) : undefined;
        parar(el); el.replaceWith(tile(pos));     // só essa posição reconecta
      } }, opcoes(c?.id))));
    return el;
  }

  function desenhar() {
    parar(grade);
    limpar(grade, h("div", { class: `grid gap-3 ${GRADES[estado.grade]}` }, Array.from({ length: estado.grade }, (_, i) => tile(i))));
  }

  const filtros = h("div", { class: "cartao p-4 grid sm:grid-cols-3 gap-3" },
    campo("Loja", h("select", { class: "campo", onchange: (e) => { estado.loja = e.target.value; desenhar(); } },
      h("option", { value: "" }, "Todas"), listaLojas.map((l) => h("option", { value: l.codigo, selected: l.codigo === estado.loja }, `${l.codigo} · ${l.nome}`)))),
    campo("Grade", h("select", { class: "campo", onchange: (e) => { estado.grade = Number(e.target.value); desenhar(); } },
      [[1, "1 câmera"], [4, "4 câmeras (2×2)"], [9, "9 câmeras (3×3)"]].map(([n, r]) => h("option", { value: n, selected: n === estado.grade }, r)))),
    campo("Qualidade", h("select", { class: "campo", onchange: (e) => { estado.principal = e.target.value === "main"; desenhar(); } },
      h("option", { value: "sub" }, "Sub stream (leve)"), h("option", { value: "main" }, "Main stream (máxima)")),
      "A main stream pesa na rede da loja: use para uma câmera só."));

  desenhar();
  return h("div", { class: "space-y-4" }, filtros, grade,
    h("p", { class: "text-xs text-slate-500" }, "O vídeo é convertido na hora pelo servidor; cada câmera leva alguns segundos para começar."));
}
