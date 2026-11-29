"""Credenciais de um DVR prontas para uso, só em memória.

O cliente ISAPI (herdado do v1, `app.services.isapi`) espera um objeto com
`nome`, `ip_address`, `porta`, `usuario`, `senha`. No v2 o modelo ORM guarda a
senha cifrada e em DOIS perfis; este adaptador decifra o perfil pedido na hora e
não é persistido em lugar nenhum.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.core.cripto import decifrar
from app.models import DVR as DVRModel


@dataclass(frozen=True)
class ConexaoDVR:
    id: int
    nome: str
    ip_address: str
    porta: int
    porta_rtsp: int
    usuario: str
    senha: str = field(repr=False)

    @classmethod
    def monitoramento(cls, dvr: DVRModel) -> "ConexaoDVR":
        return cls(dvr.id, dvr.nome, dvr.ip, dvr.porta_http, dvr.porta_rtsp,
                   dvr.monitor_usuario, decifrar(dvr.monitor_senha_cripto))

    @classmethod
    def ao_vivo(cls, dvr: DVRModel) -> "ConexaoDVR":
        """Perfil só de visualização. Sem ele cadastrado, cai para o de monitoramento
        (compatível com o v1) — a tela de DVRs avisa quando isso acontece."""
        if dvr.live_usuario and dvr.live_senha_cripto:
            return cls(dvr.id, dvr.nome, dvr.ip, dvr.porta_http, dvr.porta_rtsp,
                       dvr.live_usuario, decifrar(dvr.live_senha_cripto))
        return cls.monitoramento(dvr)
