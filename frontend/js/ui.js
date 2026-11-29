// Utilitários de interface. Tudo que vem do servidor/DVR entra como TEXTO
// (textContent), nunca como HTML: nome de câmera vem do próprio DVR.

export function h(tag, attrs = {}, ...filhos) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
    else if (k === "dataset") Object.assign(el.dataset, v);
    else if (v === true) el.setAttribute(k, "");
    else el.setAttribute(k, v);
  }
  for (const f of filhos.flat(Infinity)) {
    if (f === null || f === undefined || f === false) continue;
    el.append(f instanceof Node ? f : document.createTextNode(String(f)));
  }
  return el;
}

export function limpar(el, ...filhos) {
  el.replaceChildren(...filhos.flat(Infinity).filter((f) => f !== null && f !== undefined && f !== false));
  return el;
}

export function aviso(texto, tipo = "ok") {
  const cores = { ok: "border-emerald-500", erro: "border-red-500", aviso: "border-amber-500" };
  const el = h("div", { class: `cartao border-l-4 ${cores[tipo] || cores.ok} px-3 py-2 text-sm shadow-lg`, role: "status" }, texto);
  document.getElementById("avisos").append(el);
  setTimeout(() => el.remove(), tipo === "erro" ? 8000 : 4000);
}

export function carregando(texto = "Carregando…") {
  return h("p", { class: "text-sm text-slate-500" }, texto);
}

export function vazio(texto) {
  return h("div", { class: "cartao p-6 text-center text-sm text-slate-500" }, texto);
}

export function cartao(titulo, ...conteudo) {
  return h("section", { class: "cartao" },
    titulo ? h("div", { class: "px-4 py-3 border-b border-slate-100 flex items-center gap-2" },
      typeof titulo === "string" ? h("h2", { class: "cartao-titulo" }, titulo) : titulo) : null,
    h("div", { class: "p-4" }, ...conteudo));
}

export function tabela(colunas, linhas, { vazioTexto = "Nada para mostrar." } = {}) {
  if (!linhas.length) return h("p", { class: "text-sm text-slate-500" }, vazioTexto);
  return h("div", { class: "overflow-x-auto" },
    h("table", { class: "tabela tabela-responsiva" },
      h("thead", {}, h("tr", {}, colunas.map((c) => h("th", { class: c.classe || "" }, c.titulo)))),
      h("tbody", {}, linhas.map((l) => h("tr", l.__attrs || {},
        colunas.map((c) => h("td", { "data-rotulo": c.titulo, class: c.classe || "" }, c.valor(l))))))));
}

// ---------- Formatação
export const fmt = {
  data(iso) {
    if (!iso) return "—";
    return new Date(iso).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" });
  },
  relativo(iso) {
    if (!iso) return "nunca";
    const s = Math.round((Date.now() - new Date(iso)) / 1000);
    if (s < 60) return "agora";
    if (s < 3600) return `há ${Math.round(s / 60)} min`;
    if (s < 86400) return `há ${Math.round(s / 3600)} h`;
    return `há ${Math.round(s / 86400)} d`;
  },
  gb(v) { return v == null ? "—" : v >= 1000 ? `${(v / 1024).toFixed(1)} TB` : `${Math.round(v)} GB`; },
  resolucao(l, a) { return l && a ? `${l}×${a}` : "—"; },
  kbps(v) { return v == null ? "—" : v >= 1000 ? `${(v / 1000).toFixed(1)} Mbps` : `${v} kbps`; },
};

const STATUS_DVR = {
  online: ["selo-ok", "Online"], offline: ["selo-erro", "Offline"],
  erro_autenticacao: ["selo-erro", "Senha recusada"], desconhecido: ["selo-neutro", "Aguardando coleta"],
};
export function seloDvr(status) {
  const [c, t] = STATUS_DVR[status] || ["selo-neutro", status];
  return h("span", { class: c }, t);
}

export function seloSimNao(valor, sim, nao, desconhecido = "—") {
  if (valor === true) return h("span", { class: "selo-ok" }, sim);
  if (valor === false) return h("span", { class: "selo-erro" }, nao);
  return h("span", { class: "selo-neutro" }, desconhecido);
}

export const TIPOS_INCIDENTE = {
  dvr_offline: "DVR offline", erro_autenticacao: "Senha recusada", hdd_falha: "Falha de HDD",
  hdd_temperatura: "HDD quente", gravacao_parada: "Sem gravação", camera_sem_sinal: "Câmera sem sinal",
  stream_caido_tela: "Caiu na tela de inibição",
};
export function seloSeveridade(s) {
  return h("span", { class: { critico: "selo-erro", aviso: "selo-aviso", info: "selo-neutro" }[s] || "selo-neutro" },
    { critico: "Crítico", aviso: "Aviso", info: "Info" }[s] || s);
}

// ---------- Diálogo (formulários)
export function dialogo(titulo, corpo, { confirmar = "Salvar", perigo = false, aoConfirmar } = {}) {
  const dlg = document.getElementById("dialogo");
  const erro = h("p", { class: "text-sm text-red-600 hidden" });
  const btnOk = h("button", { type: "submit", class: perigo ? "btn-perigo" : "btn-primario" }, confirmar);
  const form = h("form", { method: "dialog", class: "flex flex-col max-h-[85vh]" },
    h("div", { class: "px-4 py-3 border-b border-slate-200 flex items-center" },
      h("h2", { class: "cartao-titulo" }, titulo),
      h("button", { type: "button", class: "ml-auto text-slate-400 hover:text-slate-700", "aria-label": "Fechar", onclick: () => dlg.close() }, "✕")),
    h("div", { class: "p-4 space-y-3 overflow-y-auto" }, corpo, erro),
    h("div", { class: "px-4 py-3 border-t border-slate-200 flex justify-end gap-2" },
      h("button", { type: "button", class: "btn-sec", onclick: () => dlg.close() }, "Cancelar"), btnOk));
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    if (!aoConfirmar) return dlg.close();
    btnOk.disabled = true;
    erro.classList.add("hidden");
    try {
      await aoConfirmar(new FormData(form));
      dlg.close();
    } catch (e) {
      erro.textContent = e.message;
      erro.classList.remove("hidden");
    } finally {
      btnOk.disabled = false;
    }
  });
  limpar(dlg, form);
  dlg.showModal();
  return dlg;
}

export function campo(rotulo, entrada, ajuda) {
  return h("label", { class: "block" }, h("span", { class: "rotulo" }, rotulo), entrada,
    ajuda ? h("span", { class: "block text-xs text-slate-500 mt-1" }, ajuda) : null);
}
