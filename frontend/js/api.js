// Chamadas à API. Caminhos RELATIVOS: funciona igual em /dvr/ (gateway) e direto.
const BASE = new URL("api/v1/", document.baseURI);

export class ErroApi extends Error {
  constructor(status, mensagem) {
    super(mensagem);
    this.status = status;
  }
}

function mensagemDe(status, corpo) {
  const d = corpo && corpo.detail;
  if (typeof d === "string") return d;
  if (Array.isArray(d) && d.length) return d.map((e) => `${(e.loc || []).slice(1).join(".")}: ${e.msg}`).join("; ");
  if (status === 401) return "Sessão expirada. Entre de novo pelo hub.";
  if (status === 403) return "Seu nível de acesso não permite isso.";
  return `Erro ${status}`;
}

async function chamar(metodo, caminho, corpo) {
  const url = new URL(caminho.replace(/^\//, ""), BASE);
  const resp = await fetch(url, {
    method: metodo,
    credentials: "same-origin",
    headers: corpo ? { "Content-Type": "application/json" } : {},
    body: corpo ? JSON.stringify(corpo) : undefined,
  });
  if (resp.status === 204) return null;
  let dados = null;
  try { dados = await resp.json(); } catch { /* corpo vazio */ }
  if (!resp.ok) throw new ErroApi(resp.status, mensagemDe(resp.status, dados));
  return dados;
}

export const api = {
  get: (c) => chamar("GET", c),
  post: (c, b = {}) => chamar("POST", c, b),
  put: (c, b) => chamar("PUT", c, b),
  patch: (c, b) => chamar("PATCH", c, b),
  del: (c) => chamar("DELETE", c),
};

// Cache curto de listas pequenas que várias páginas usam.
let lojasCache = null;
export async function lojas() {
  if (!lojasCache) lojasCache = await api.get("lojas");
  return lojasCache;
}
export function nomeLoja(lista, codigo) {
  const l = lista.find((x) => x.codigo === codigo);
  return l ? `${l.codigo} · ${l.nome}` : codigo || "—";
}
