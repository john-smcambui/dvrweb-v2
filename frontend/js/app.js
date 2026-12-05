// Roteador por hash (#/dvrs/2) e carregamento das páginas sob demanda.
import { api } from "./api.js";
import { aviso, h, limpar } from "./ui.js";

const ROTAS = [
  [/^\/?$/, "painel", "Dashboard", "Monitoramento e gerenciamento de saúde de DVRs"],
  [/^\/dvrs\/?$/, "dvrs", "Lojas e DVRs", "Inventário de DVRs por loja"],
  [/^\/dvrs\/(\d+)$/, "dvr", "DVR", "Aparelho, discos e câmeras"],
  [/^\/cameras\/?$/, "cameras", "Câmeras", "Todas as câmeras, com sinal, gravação e configuração dos streams"],
  [/^\/aovivo(?:\/(\d+))?\/?$/, "aovivo", "Ao vivo", "Câmeras ao vivo no navegador"],
  [/^\/mosaicos\/?$/, "mosaicos", "Mosaicos", "Layouts das telas de inibição (escolhidos no TV'sWEB)"],
  [/^\/mosaicos\/(novo|\d+)$/, "mosaico", "Mosaico", "Até 4 câmeras por tela"],
  [/^\/gravacoes\/?$/, "gravacoes", "Gravações", "Buscar, assistir e baixar gravações (horário do DVR)"],
  [/^\/mapas\/?$/, "mapas", "Câmeras Em Loja", "Planta da loja com a posição de cada câmera"],
  [/^\/incidentes\/?$/, "incidentes", "Incidentes", "Problemas detectados nos DVRs, câmeras e telas"],
];

const conteudo = document.getElementById("conteudo");
const titulo = document.getElementById("titulo");
const acoesTopo = document.getElementById("acoes-topo");
let sessao = { login: "?", nivel: "?", gerente: false };
let geracao = 0; // descarta renderizações antigas se o usuário trocar de página no meio

function menuMobile(abrir) {
  document.getElementById("menu").classList.toggle("-translate-x-full", !abrir);
  document.getElementById("fundo-menu").classList.toggle("hidden", !abrir);
}

// Menu recolhido (só ícones) no computador, como no v1. A escolha fica guardada no navegador.
const CHAVE_RECOLHIDO = "dvrweb_menu_recolhido";
const ehCelular = () => window.matchMedia("(max-width: 639px)").matches;

function aplicarRecolhido(recolhido) {
  const menu = document.getElementById("menu");
  menu.classList.toggle("sm:w-[260px]", !recolhido);
  menu.classList.toggle("sm:w-[70px]", recolhido);
  document.querySelectorAll("#menu .nav-label").forEach((el) => el.classList.toggle("sm:hidden", recolhido));
  document.querySelectorAll("#menu .nav-item").forEach((el) => el.classList.toggle("sm:justify-center", recolhido));
  document.getElementById("menu-cabecalho").classList.toggle("sm:justify-center", recolhido);
  const btn = document.getElementById("btn-recolher");
  btn.title = btn.ariaLabel = recolhido ? "Expandir menu" : "Minimizar menu";
}

function iniciarMenu() {
  let recolhido = false;
  try { recolhido = localStorage.getItem(CHAVE_RECOLHIDO) === "1"; } catch { /* navegador sem storage */ }
  aplicarRecolhido(recolhido);
  document.getElementById("btn-recolher").addEventListener("click", () => {
    if (ehCelular()) return menuMobile(false);   // no celular o mesmo botão fecha a gaveta
    recolhido = !recolhido;
    aplicarRecolhido(recolhido);
    try { localStorage.setItem(CHAVE_RECOLHIDO, recolhido ? "1" : "0"); } catch { /* ignora */ }
  });
  // Atrás do gateway (/dvr/, /dvr2/) o Sair volta para a tela de aplicações do hub.
  if (location.pathname.replace(/\/[^/]*$/, "")) document.getElementById("btn-sair").classList.remove("hidden");
}

async function navegar() {
  const caminho = location.hash.replace(/^#/, "").split("?")[0] || "/";
  const consulta = new URLSearchParams(location.hash.split("?")[1] || "");
  const achada = ROTAS.find(([re]) => re.test(caminho)) || ROTAS[0];
  const [re, modulo, nome, sub] = achada;
  const params = caminho.match(re).slice(1);
  const minha = ++geracao;

  menuMobile(false);
  const raiz = modulo === "dvr" ? "dvrs" : modulo === "mosaico" ? "mosaicos" : modulo;
  document.querySelectorAll("#nav [data-rota]").forEach((a) => a.classList.toggle("ativo", a.dataset.rota === raiz));
  titulo.textContent = nome;
  document.getElementById("subtitulo").textContent = sub || "";
  document.title = `${nome} · DVRweb`;
  limpar(acoesTopo);
  limpar(conteudo, h("p", { class: "text-sm text-slate-500" }, "Carregando…"));

  const ctx = {
    params, consulta, sessao,
    vivo: () => minha === geracao,
    titulo: (t) => { titulo.textContent = t; document.title = `${t} · DVRweb`; },
    acoes: (...els) => limpar(acoesTopo, ...els),
    recarregar: () => navegar(),
  };
  try {
    const pagina = await import(`./paginas/${modulo}.js`);
    const el = await pagina.render(ctx);
    if (ctx.vivo()) limpar(conteudo, el);
    contarIncidentes();
  } catch (e) {
    console.error(e);
    if (ctx.vivo()) limpar(conteudo, h("div", { class: "cartao p-4 text-sm text-red-700" }, `Não foi possível carregar: ${e.message}`));
  }
}

async function contarIncidentes() {
  try {
    const r = await api.get("resumo");
    const n = r.incidentes_abertos.total;
    limpar(document.getElementById("nav-incidentes"), n ? h("span", { class: "text-[11px] font-semibold px-1.5 py-0.5 rounded-full bg-red-500 text-white" }, n) : null);
  } catch { /* silencioso: o menu não deve gritar por erro de rede */ }
}

async function iniciar() {
  iniciarMenu();
  document.getElementById("btn-menu").addEventListener("click", () => menuMobile(true));
  document.getElementById("fundo-menu").addEventListener("click", () => menuMobile(false));
  try {
    sessao = await api.get("eu");
  } catch (e) {
    limpar(conteudo, h("div", { class: "cartao p-4 text-sm text-red-700" }, e.message));
    return;
  }
  limpar(document.getElementById("sessao"), `${sessao.login} · `, h("span", { class: "capitalize" }, sessao.nivel));
  aplicarRecolhido(document.getElementById("menu").classList.contains("sm:w-[70px]"));
  window.addEventListener("hashchange", navegar);
  await navegar();
  contarIncidentes();
  setInterval(contarIncidentes, 60000);
}

window.addEventListener("dvrweb:mudou", contarIncidentes);
window.addEventListener("unhandledrejection", (e) => aviso(e.reason?.message || "Erro inesperado", "erro"));
iniciar();
