import { api, lojas, nomeLoja } from "../api.js";
import { aviso, campo, cartao, dialogo, fmt, h, limpar, seloDvr, seloSimNao, tabela } from "../ui.js";
import { formularioDvr } from "./form_dvr.js";

// Main stream com bitrate muito baixo para a resolução: imagem ruim na tela de inibição.
export function bitrateBaixo(c) {
  if (!c.main_bitrate_kbps || !c.main_largura || !c.main_altura) return false;
  const megapixels = (c.main_largura * c.main_altura) / 1e6;
  return c.main_bitrate_kbps < megapixels * 1000;   // menos de ~1 Mbps por megapixel
}

function info(rotulo, valor) {
  return h("div", {}, h("p", { class: "rotulo" }, rotulo), h("p", { class: "text-sm" }, valor ?? "—"));
}

function linhaStream(c, p) {
  const cod = c[`${p}_codec`];
  if (!cod) return h("span", { class: "text-slate-400" }, "—");
  return h("span", { class: "font-mono text-xs whitespace-nowrap" },
    `${cod} · ${fmt.resolucao(c[`${p}_largura`], c[`${p}_altura`])} · ${c[`${p}_fps`] ?? "?"} fps · ${fmt.kbps(c[`${p}_bitrate_kbps`])}`);
}

function renomear(cam, ctx) {
  const ent = h("input", { name: "nome", class: "campo", value: cam.nome, maxlength: 120, required: true });
  dialogo(`Renomear canal ${cam.canal}`, h("div", {}, campo("Nome", ent),
    h("p", { class: "text-xs text-slate-500 mt-2" }, "O nome também é atualizado pelo coletor a partir do DVR. Para ficar definitivo, renomeie no próprio DVR.")), {
    aoConfirmar: async (f) => { await api.patch(`cameras/${cam.id}`, { nome: f.get("nome").trim() }); aviso("Nome salvo."); ctx.recarregar(); },
  });
}

export async function render(ctx) {
  const id = ctx.params[0];
  const [dvr, cameras, listaLojas] = await Promise.all([api.get(`dvrs/${id}`), api.get(`cameras?dvr_id=${id}`), lojas()]);
  ctx.titulo(dvr.nome);
  const gerente = ctx.sessao.gerente;

  const btnColetar = h("button", { class: "btn-sec", onclick: async () => {
    btnColetar.disabled = true;
    limpar(btnColetar, "Coletando…");
    try {
      await api.post(`dvrs/${id}/coletar`);
      aviso("Coleta concluída.");
      window.dispatchEvent(new Event("dvrweb:mudou"));
      ctx.recarregar();
    } catch (e) {
      aviso(e.message, "erro");
      btnColetar.disabled = false;
      limpar(btnColetar, "Coletar agora");
    }
  } }, "Coletar agora");

  ctx.acoes(btnColetar,
    gerente ? h("button", { class: "btn-sec", onclick: () => formularioDvr(dvr, listaLojas, () => { aviso("DVR atualizado."); ctx.recarregar(); }) }, "Editar") : null,
    gerente ? h("button", { class: "btn-perigo", onclick: () => dialogo("Excluir DVR",
      h("p", { class: "text-sm" }, `Excluir '${dvr.nome}' apaga também as câmeras, o histórico de HDD, os incidentes e as posições em mosaicos e mapas. Não dá para desfazer.`),
      { confirmar: "Excluir", perigo: true, aoConfirmar: async () => { await api.del(`dvrs/${id}`); aviso("DVR excluído."); location.hash = "#/dvrs"; } }) }, "Excluir") : null);

  const desvio = dvr.relogio_desvio_s;
  const ativas = cameras.filter((c) => c.ativa);
  const baixas = ativas.filter(bitrateBaixo);

  const avisos = [
    !dvr.tem_usuario_live ? "Sem usuário só de visualização: as telas de inibição vão usar o usuário de monitoramento." : null,
    desvio != null && Math.abs(desvio) > 120 ? `Relógio do DVR está ${Math.abs(Math.round(desvio / 60))} min ${desvio > 0 ? "adiantado" : "atrasado"}: as gravações ficam com hora errada.` : null,
    baixas.length ? `${baixas.length} câmera(s) com main stream em bitrate muito baixo para a resolução (imagem ruim no mosaico): ${baixas.map((c) => c.canal).join(", ")}. Ajuste no DVR.` : null,
    ativas.length && ativas.some((c) => c.main_codec === "H.265") ? "Há câmeras em H.265: tocam no player das telas, mas não no navegador." : null,
  ].filter(Boolean);

  return h("div", { class: "space-y-4" },
    h("a", { href: "#/dvrs", class: "text-sm text-blue-600 hover:underline" }, "← Lojas e DVRs"),
    cartao(null, h("div", { class: "grid grid-cols-2 md:grid-cols-4 gap-4" },
      info("Status", dvr.ativo ? seloDvr(dvr.status) : h("span", { class: "selo-neutro" }, "Desativado")),
      info("Loja", nomeLoja(listaLojas, dvr.loja_codigo)),
      info("Endereço", h("span", { class: "font-mono" }, `${dvr.ip}:${dvr.porta_http} · RTSP ${dvr.porta_rtsp}`)),
      info("Último contato", `${fmt.data(dvr.ultimo_contato_em)} (${fmt.relativo(dvr.ultimo_contato_em)})`),
      info("Modelo", dvr.modelo), info("Firmware", dvr.firmware),
      info("Usuário de monitoramento", dvr.monitor_usuario),
      info("Usuário ao vivo", dvr.live_usuario || h("span", { class: "selo-aviso" }, "não cadastrado")),
    )),
    avisos.length ? h("div", { class: "cartao border-l-4 border-amber-500 px-4 py-2 text-sm space-y-1" }, avisos.map((a) => h("p", {}, a))) : null,

    cartao("Discos",
      dvr.hdds.length ? h("div", { class: "grid sm:grid-cols-2 lg:grid-cols-4 gap-3" }, dvr.hdds.map((d) => h("div", { class: "border border-slate-200 rounded p-3" },
        h("div", { class: "flex items-center" }, h("p", { class: "font-medium" }, `HDD ${d.indice}`),
          h("span", { class: `ml-auto ${d.health_score >= 80 ? "selo-ok" : d.health_score >= 50 ? "selo-aviso" : "selo-erro"}` }, `saúde ${d.health_score}`)),
        h("p", { class: "text-sm text-slate-600 mt-1" }, `${fmt.gb(d.capacidade_gb)} · SMART ${d.smart_status || "—"}`),
        h("p", { class: "text-sm text-slate-600" }, `${d.temperatura_c != null ? `${d.temperatura_c} °C` : "temperatura não informada"} · ${d.setores_ruins} setor(es) ruim(ns)`))))
        : h("p", { class: "text-sm text-slate-500" }, "Nenhuma leitura de disco ainda.")),

    cartao(h("div", { class: "flex items-center w-full" }, h("h2", { class: "cartao-titulo" }, `Câmeras (${cameras.length})`),
        h("span", { class: "ml-auto text-xs text-slate-500" }, "Descobertas automaticamente pelo coletor")),
      tabela([
        { titulo: "Canal", valor: (c) => c.canal, classe: "w-12" },
        { titulo: "Nome", valor: (c) => h("span", { class: c.ativa ? "font-medium" : "text-slate-400 line-through" }, c.nome) },
        { titulo: "Sinal", valor: (c) => seloSimNao(c.sinal_video, "OK", "Sem sinal") },
        { titulo: "Gravando", valor: (c) => c.ativa ? seloSimNao(c.gravando, "Sim", "Não") : h("span", { class: "selo-neutro" }, "ignorada") },
        { titulo: "Main", valor: (c) => h("span", { class: bitrateBaixo(c) ? "text-amber-700" : "" }, linhaStream(c, "main")) },
        { titulo: "Sub", valor: (c) => linhaStream(c, "sub") },
        ...(gerente ? [{ titulo: "", valor: (c) => h("div", { class: "flex gap-1 justify-end" },
          h("a", { class: "btn-sec px-2 py-1 text-xs", href: `#/gravacoes?camera=${c.id}` }, "Gravações"),
          h("button", { class: "btn-sec px-2 py-1 text-xs", onclick: () => renomear(c, ctx) }, "Renomear"),
          h("button", { class: "btn-sec px-2 py-1 text-xs", title: c.ativa ? "Parar de monitorar e esconder dos mosaicos" : "Voltar a monitorar",
            onclick: async () => { await api.patch(`cameras/${c.id}`, { ativa: !c.ativa }); ctx.recarregar(); } }, c.ativa ? "Desativar" : "Ativar")) }] : []),
      ], cameras, { vazioTexto: "Nenhuma câmera descoberta ainda. Use \"Coletar agora\"." })));
}
