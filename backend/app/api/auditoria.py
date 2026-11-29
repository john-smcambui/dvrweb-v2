from fastapi import Request
from sqlalchemy.orm import Session

from app.core.acesso import Usuario
from app.models import Auditoria

# Chaves que nunca vão para a auditoria, mesmo que alguém as passe em `detalhes`.
_PROIBIDAS = {"senha", "monitor_senha", "live_senha", "monitor_senha_cripto", "live_senha_cripto", "password"}


def registrar(db: Session, request: Request, usuario: Usuario, acao: str, entidade: str,
              entidade_id: object = None, detalhes: dict | None = None) -> None:
    limpos = {k: v for k, v in (detalhes or {}).items() if k not in _PROIBIDAS} or None
    db.add(Auditoria(
        usuario=usuario.login, nivel=usuario.nivel, acao=acao, entidade=entidade,
        entidade_id=None if entidade_id is None else str(entidade_id),
        detalhes=limpos, ip=request.client.host if request.client else None,
    ))
