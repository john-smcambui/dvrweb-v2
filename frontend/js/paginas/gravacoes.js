// Gravações: escolher câmera e período (no relógio do DVR), ver os trechos numa
// linha do tempo, assistir no navegador, baixar o trecho inteiro ou um recorte exato.
import { api, lojas } from "../api.js";
import { aviso, campo, cartao, fmt, h, limpar } from "../ui.js";

const dois = (n) => String(n).padStart(2, "0");
// "Agora" no relógio do DVR, a partir do fuso que o coletor leu.
function agoraNoDvr(dvr) {
  const d = new Date(Date.now() + ((dvr?.fuso_min ?? -new Date().getTimezoneOffset()) * 60000));
  return d.toISOString().slice(0, 16); // AAAA-MM-DDTHH:MM (sem fuso)
}
function menos(local, minutos) {
  const d = new Date(local + ":00Z");
  return new Date(d - minutos * 60000).toISOString().slice(0, 16);
}
const hora = (iso) => iso.slice(11, 19);
const dataBr = (iso) => `${iso.slice(8, 10)}/${iso.slice(5, 7)} ${iso.slice(11, 16)}`;
const mb = (b) => (b ? `${(b / 1048576).toFixed(0)} MB` : "");

export async function render(ctx) {
  const [cameras, dvrs, listaLojas] = await Promise.all([api.get("cameras"), api.get("dvrs"), lojas()]);
  const dvrPorId = Object.fromEntries(dvrs.map((d) => [d.id, d]));
  const inicial = Number(ctx.consulta.get("camera")) || null;

  const estado = { loja: inicial ? dvrPorId[cameras.find((c) => c.id === inicial)?.dvr_id]?.loja_codigo || "" : "", camera: inicial };
  const selCamera = h("select", { class: "campo", required: true });
  const entInicio = h("input", { type: "datetime-local", class: "campo", step: 60 });
  const entFim = h("input", { type: "datetime-local", class: "campo", step: 60 });
  const resultado = h("div", { class: "space-y-4" });

  function preencherCameras() {
    const visiveis = cameras.filter((c) => !estado.loja || dvrPorId[c.dvr_id]?.loja_codigo === estado.loja);
    const porDvr = {};
    for (const c of visiveis) (porDvr[c.dvr_id] ||= []).push(c);
    limpar(selCamera, h("option", { value: "" }, "Escolha a câmera"),
      Object.entries(porDvr).map(([id, lista]) => h("optgroup", { label: dvrPorId[id]?.nome || `DVR ${id}` },
        lista.map((c) => h("option", { value: c.id, selected: c.id === estado.camera }, `${c.canal} · ${c.nome}`)))));
  }
  function periodoPadrao() {
    const cam = cameras.find((c) => c.id === Number(selCamera.value));
    const agora = agoraNoDvr(cam && dvrPorId[cam.dvr_id]);
    entFim.value = agora;
    entInicio.value = menos(agora, 60);
  }

  async function buscar(ev) {
    ev?.preventDefault();
    const camId = Number(selCamera.value);
    if (!camId) return aviso("Escolha a câmera.", "aviso");
    estado.camera = camId;
    history.replaceState(null, "", `#/gravacoes?camera=${camId}`);
    limpar(resultado, h("p", { class: "text-sm text-slate-500" }, "Buscando no DVR…"));
    try {
      const trechos = await api.get(`gravacoes/buscar?camera_id=${camId}&inicio=${entInicio.value}&fim=${entFim.value}`);
      mostrar(camId, trechos);
    } catch (e) {
      limpar(resultado, h("div", { class: "cartao p-4 text-sm text-red-700" }, e.message));
    }
  }

  function mostrar(camId, trechos) {
    const cam = cameras.find((c) => c.id === camId);
    if (!trechos.length) {
      limpar(resultado, h("div", { class: "cartao p-4 text-sm" }, "Nenhuma gravação nesse período. ",
        cam && cam.sinal_video === false ? "Essa câmera está sem sinal de vídeo." : ""));
      return;
    }
    const ini = new Date(entInicio.value + ":00Z"), fim = new Date(entFim.value + ":00Z");
    const total = fim - ini;
    const pos = (iso) => Math.max(0, Math.min(100, ((new Date(iso.slice(0, 19) + "Z") - ini) / total) * 100));
    const player = h("div");

    function assistir(t) {
      const url = `api/v1/gravacoes/assistir?camera_id=${camId}&playback_uri=${encodeURIComponent(t.playback_uri)}`;
      limpar(player, cartao(`Assistindo ${dataBr(t.inicio)} → ${hora(t.fim)}`,
        h("video", { src: url, controls: true, autoplay: true, class: "w-full max-h-[70vh] bg-black rounded",
          onerror: () => aviso("O navegador não conseguiu tocar esse trecho. Tente baixar.", "erro") }),
        h("p", { class: "text-xs text-slate-500 mt-2" }, "O vídeo é convertido na hora pelo servidor; trechos longos podem demorar alguns segundos para começar.")));
      player.scrollIntoView({ behavior: "smooth" });
    }

    limpar(resultado,
      cartao(`${trechos.length} trecho(s) de ${cam?.nome ?? "câmera"} · horário do DVR`,
        h("div", { class: "relative h-6 bg-slate-100 rounded overflow-hidden mb-1", title: "Linha do tempo do período buscado" },
          trechos.map((t) => h("div", { class: "absolute inset-y-0 bg-emerald-500/70 hover:bg-emerald-600 cursor-pointer",
            style: `left:${pos(t.inicio)}%;width:${Math.max(0.5, pos(t.fim) - pos(t.inicio))}%`, title: `${dataBr(t.inicio)} → ${hora(t.fim)}`,
            onclick: () => assistir(t) }))),
        h("div", { class: "flex justify-between text-xs text-slate-500 mb-3" }, h("span", {}, dataBr(entInicio.value)), h("span", {}, dataBr(entFim.value))),
        h("div", { class: "divide-y divide-slate-100" }, trechos.map((t) => h("div", { class: "flex flex-wrap items-center gap-2 py-2 text-sm" },
          h("span", { class: "font-mono" }, `${dataBr(t.inicio)} → ${hora(t.fim)}`),
          h("span", { class: "text-xs text-slate-500" }, mb(t.tamanho_bytes)),
          h("span", { class: "ml-auto flex gap-1" },
            h("button", { class: "btn-sec px-2 py-1 text-xs", onclick: () => assistir(t) }, "Assistir"),
            h("a", { class: "btn-sec px-2 py-1 text-xs", href: `api/v1/gravacoes/baixar?camera_id=${camId}&playback_uri=${encodeURIComponent(t.playback_uri)}` }, "Baixar trecho inteiro")))))),
      recorte(camId), player);
  }

  function recorte(camId) {
    const ri = h("input", { type: "datetime-local", class: "campo", step: 1, value: entInicio.value });
    const rf = h("input", { type: "datetime-local", class: "campo", step: 1, value: entFim.value });
    const btn = h("button", { class: "btn-primario", onclick: async () => {
      btn.disabled = true;
      limpar(btn, "Gerando recorte…");
      try {
        const url = `api/v1/gravacoes/recortar?camera_id=${camId}&inicio=${ri.value}&fim=${rf.value}`;
        const resp = await fetch(url, { credentials: "same-origin" });
        if (!resp.ok) throw new Error((await resp.json().catch(() => ({}))).detail || `Erro ${resp.status}`);
        const nome = (resp.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/)?.[1] || "recorte.mp4";
        const a = h("a", { href: URL.createObjectURL(await resp.blob()), download: nome });
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 60000);
        aviso("Recorte baixado.");
      } catch (e) {
        aviso(e.message, "erro");
      } finally {
        btn.disabled = false;
        limpar(btn, "Baixar recorte");
      }
    } }, "Baixar recorte");
    return cartao("Recorte exato",
      h("div", { class: "grid sm:grid-cols-[1fr_1fr_auto] gap-3 items-end" }, campo("De", ri), campo("Até", rf), btn),
      h("p", { class: "text-xs text-slate-500 mt-2" }, "Até 2 horas. O servidor junta e corta os trechos no segundo exato; o download começa quando o arquivo estiver pronto."));
  }

  preencherCameras();
  selCamera.addEventListener("change", periodoPadrao);
  periodoPadrao();

  const form = h("form", { class: "cartao p-4 grid sm:grid-cols-[1fr_2fr_1fr_1fr_auto] gap-3 items-end", onsubmit: buscar },
    campo("Loja", h("select", { class: "campo", onchange: (e) => { estado.loja = e.target.value; preencherCameras(); } },
      h("option", { value: "" }, "Todas"), listaLojas.map((l) => h("option", { value: l.codigo, selected: l.codigo === estado.loja }, `${l.codigo} · ${l.nome}`)))),
    campo("Câmera", selCamera), campo("De (hora do DVR)", entInicio), campo("Até", entFim),
    h("button", { type: "submit", class: "btn-primario" }, "Buscar"));

  if (inicial) setTimeout(buscar, 0);
  return h("div", { class: "space-y-4" }, form, resultado);
}
