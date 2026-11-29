from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api import auditoria
from app.api.schemas import IncidenteAcao, IncidenteSaida
from app.core.acesso import Usuario, usuario_atual
from app.db.sessao import get_db
from app.models import DVR, INCIDENTE_ABERTOS, Incidente
from app.services import isapi
from app.services.conexao import ConexaoDVR

router = APIRouter(prefix="/incidentes", tags=["Incidentes"])


@router.get("", response_model=list[IncidenteSaida])
def listar(status: str | None = Query(None, description="aberto, reconhecido, resolvido, verificado ou 'abertos'"),
           dvr_id: int | None = None, loja: str | None = None, limite: int = Query(200, le=1000),
           db: Session = Depends(get_db), _: Usuario = Depends(usuario_atual)):
    q = select(Incidente).join(DVR).order_by(Incidente.aberto_em.desc()).limit(limite)
    if status == "abertos":
        q = q.where(Incidente.status.in_(INCIDENTE_ABERTOS))
    elif status:
        q = q.where(Incidente.status == status)
    if dvr_id:
        q = q.where(Incidente.dvr_id == dvr_id)
    if loja:
        q = q.where(DVR.loja_codigo == loja)
    return db.scalars(q).all()


def _pegar(db: Session, ident: int) -> Incidente:
    inc = db.get(Incidente, ident)
    if inc is None:
        raise HTTPException(404, "Incidente não encontrado.")
    return inc


@router.post("/{ident}/reconhecer", response_model=IncidenteSaida)
def reconhecer(ident: int, dados: IncidenteAcao, request: Request, db: Session = Depends(get_db),
               u: Usuario = Depends(usuario_atual)):
    inc = _pegar(db, ident)
    if inc.status != "aberto":
        raise HTTPException(409, "Só incidente aberto pode ser reconhecido.")
    inc.status, inc.reconhecido_em, inc.reconhecido_por = "reconhecido", datetime.now(timezone.utc), u.login
    if dados.observacoes:
        inc.observacoes = dados.observacoes
    auditoria.registrar(db, request, u, "reconhecer", "incidente", inc.id)
    db.commit()
    return inc


@router.post("/{ident}/resolver", response_model=IncidenteSaida)
async def resolver(ident: int, dados: IncidenteAcao, request: Request, db: Session = Depends(get_db),
                   u: Usuario = Depends(usuario_atual)):
    """Usuário diz que resolveu. Para problemas de DVR o sistema confere na hora:
    se o DVR responde, vira "verificado"; se não, continua aberto."""
    inc = _pegar(db, ident)
    if inc.status not in INCIDENTE_ABERTOS:
        raise HTTPException(409, "Incidente já está fechado.")
    agora = datetime.now(timezone.utc)
    if inc.tipo in ("dvr_offline", "erro_autenticacao"):
        disp = await isapi.check_dvr_availability(ConexaoDVR.monitoramento(inc.dvr))
        if disp != isapi.DvrAvailability.ONLINE:
            raise HTTPException(409, "O DVR continua sem responder corretamente; o incidente segue aberto.")
        inc.status = "verificado"
    else:
        inc.status = "resolvido"
    inc.resolvido_em, inc.resolvido_por = agora, u.login
    if dados.observacoes:
        inc.observacoes = dados.observacoes
    auditoria.registrar(db, request, u, "resolver", "incidente", inc.id, {"status": inc.status})
    db.commit()
    return inc
