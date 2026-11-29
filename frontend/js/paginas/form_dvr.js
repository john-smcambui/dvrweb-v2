// Formulário de criar/editar DVR. Senhas nunca vêm do servidor: na edição,
// campo de senha vazio = manter a atual.
import { api } from "../api.js";
import { campo, dialogo, h } from "../ui.js";

export function formularioDvr(dvr, listaLojas, aoSalvar) {
  const editando = !!dvr;
  const v = (k, padrao = "") => (dvr && dvr[k] != null ? dvr[k] : padrao);
  const ent = (nome, attrs = {}) => h("input", { name: nome, class: "campo", ...attrs });

  const corpo = h("div", { class: "space-y-3" },
    h("div", { class: "grid grid-cols-2 gap-3" },
      campo("Nome", ent("nome", { required: true, maxlength: 120, value: v("nome") })),
      campo("Loja", h("select", { name: "loja_codigo", class: "campo", required: true },
        listaLojas.map((l) => h("option", { value: l.codigo, selected: l.codigo === v("loja_codigo") }, `${l.codigo} · ${l.nome}`))))),
    campo("Localização", ent("localizacao", { maxlength: 200, value: v("localizacao"), placeholder: "Ex.: rack da sala de TI" })),
    h("div", { class: "grid grid-cols-3 gap-3" },
      campo("IP", ent("ip", { required: true, value: v("ip"), placeholder: "192.168.0.10", class: "campo font-mono" })),
      campo("Porta HTTP", ent("porta_http", { type: "number", min: 1, max: 65535, value: v("porta_http", 80) })),
      campo("Porta RTSP", ent("porta_rtsp", { type: "number", min: 1, max: 65535, value: v("porta_rtsp", 554) }))),

    h("fieldset", { class: "border border-slate-200 rounded p-3 space-y-3" },
      h("legend", { class: "px-1 cartao-titulo" }, "Usuário de monitoramento"),
      h("p", { class: "text-xs text-slate-500" }, "Usado para saúde, HDD e gravações. Não precisa ser o admin do DVR."),
      h("div", { class: "grid grid-cols-2 gap-3" },
        campo("Usuário", ent("monitor_usuario", { required: true, maxlength: 80, value: v("monitor_usuario"), autocomplete: "off" })),
        campo("Senha", ent("monitor_senha", { type: "password", required: !editando, autocomplete: "new-password",
          placeholder: editando ? "deixe vazio para manter" : "" })))),

    h("fieldset", { class: "border border-slate-200 rounded p-3 space-y-3" },
      h("legend", { class: "px-1 cartao-titulo" }, "Usuário só de visualização ao vivo"),
      h("p", { class: "text-xs text-slate-500" }, "Vai para os players das telas de inibição. No DVR, dê a ele só permissão de visualização ao vivo."),
      h("div", { class: "grid grid-cols-2 gap-3" },
        campo("Usuário", ent("live_usuario", { maxlength: 80, value: v("live_usuario"), autocomplete: "off" })),
        campo("Senha", ent("live_senha", { type: "password", autocomplete: "new-password",
          placeholder: editando && dvr.tem_usuario_live ? "deixe vazio para manter" : "" }))),
      editando && dvr.tem_usuario_live ? h("label", { class: "flex items-center gap-2 text-sm" },
        h("input", { type: "checkbox", name: "remover_live" }), "Remover o usuário de visualização") : null),

    h("div", { class: "grid grid-cols-2 gap-3" },
      campo("Banda máxima de saída (Mbps)", ent("banda_saida_max_mbps", { type: "number", min: 1, value: v("banda_saida_max_mbps") }),
        "Opcional. Veja no manual do modelo; usado para avisar se um mosaico passar do limite."),
      h("label", { class: "flex items-center gap-2 text-sm mt-6" },
        h("input", { type: "checkbox", name: "ativo", checked: v("ativo", true) }), "DVR ativo (monitorar)")));

  dialogo(editando ? `Editar ${dvr.nome}` : "Novo DVR", corpo, {
    aoConfirmar: async (f) => {
      const num = (k) => (f.get(k) ? Number(f.get(k)) : null);
      const dados = {
        nome: f.get("nome").trim(), loja_codigo: f.get("loja_codigo"), localizacao: f.get("localizacao").trim() || null,
        ip: f.get("ip").trim(), porta_http: num("porta_http") || 80, porta_rtsp: num("porta_rtsp") || 554,
        banda_saida_max_mbps: num("banda_saida_max_mbps"), ativo: f.get("ativo") === "on",
        monitor_usuario: f.get("monitor_usuario").trim(),
      };
      const ms = f.get("monitor_senha"), lu = f.get("live_usuario").trim(), ls = f.get("live_senha");
      if (ms) dados.monitor_senha = ms;
      if (editando) {
        if (f.get("remover_live") === "on") dados.remover_live = true;
        else if (lu !== (dvr.live_usuario || "") || ls) { dados.live_usuario = lu || null; if (ls) dados.live_senha = ls; }
      } else if (lu || ls) {
        if (!lu || !ls) throw new Error("Usuário e senha de visualização vão juntos.");
        dados.live_usuario = lu; dados.live_senha = ls;
      }
      const salvo = editando ? await api.patch(`dvrs/${dvr.id}`, dados) : await api.post("dvrs", dados);
      await aoSalvar(salvo);
    },
  });
}
