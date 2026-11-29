"""API interna (TV'sWEB e players das telas de inibição). Nunca passa pelo gateway.

Compatível com o v1 nos caminhos que o TV'sWEB já usa (/internal/v1/dvrs, .../rtsp),
com uma mudança importante: a URL RTSP agora usa o usuário SÓ DE VISUALIZAÇÃO do
DVR (quando cadastrado), não o de monitoramento.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.mosaicos import avaliar
from app.api.schemas import StreamEventoEntrada
from app.core.acesso import exigir_interno
from app.db.sessao import get_db
from app.models import DVR, Camera, Mosaico, StreamEvento
from app.services import coletor, isapi
from app.services.conexao import ConexaoDVR

router = APIRouter(prefix="/internal/v1", include_in_schema=False, dependencies=[Depends(exigir_interno)])


@router.get("/dvrs")
def listar_dvrs(db: Session = Depends(get_db)):
    """Catálogo sem segredos (mesmo formato do v1, com o id da câmera)."""
    dvrs = db.scalars(select(DVR).options(selectinload(DVR.cameras)).order_by(DVR.loja_codigo, DVR.nome))
    return [{
        "id": d.id, "nome": d.nome, "loja": d.loja_codigo, "ip": d.ip, "ativo": d.ativo,
        "canais": [{"numero": c.canal, "nome": c.nome, "camera_id": c.id} for c in d.cameras if c.ativa],
    } for d in dvrs]


def _dvr(db: Session, dvr_id: int) -> DVR:
    dvr = db.get(DVR, dvr_id)
    if dvr is None:
        raise HTTPException(404, "DVR não encontrado")
    return dvr


@router.get("/dvrs/{dvr_id}/canais-ao-vivo")
def canais_ao_vivo(dvr_id: int, db: Session = Depends(get_db)):
    """No v1 consultava o DVR na hora; no v2 a lista já está no banco (coletor)."""
    dvr = _dvr(db, dvr_id)
    return [{"channel_number": c.canal, "name": c.nome} for c in dvr.cameras if c.ativa]


@router.get("/dvrs/{dvr_id}/rtsp")
def rtsp(dvr_id: int, canal: int = Query(ge=1), qualidade: str = Query(pattern="^(main|sub)$"),
         db: Session = Depends(get_db)):
    dvr = _dvr(db, dvr_id)
    conn = ConexaoDVR.ao_vivo(dvr)
    return {"url": isapi._rtsp_url(conn, canal, substream=qualidade == "sub"), "dvr_nome": dvr.nome,
            "usuario_somente_visualizacao": bool(dvr.live_usuario)}


@router.get("/mosaicos")
def mosaicos(db: Session = Depends(get_db)):
    """Lista para o editor do TV'sWEB escolher qual mosaico cada tela mostra."""
    return [{"id": m.id, "nome": m.nome, "loja": m.loja_codigo, "grade": m.grade, "versao": m.versao}
            for m in db.scalars(select(Mosaico).order_by(Mosaico.nome))]


@router.get("/mosaicos/{ident}")
def mosaico_para_player(ident: int, db: Session = Depends(get_db)):
    """O que o player precisa para montar a tela: grade, versão e a URL de cada posição."""
    m = db.scalar(select(Mosaico).options(selectinload(Mosaico.tiles)).where(Mosaico.id == ident))
    if m is None:
        raise HTTPException(404, "Mosaico não encontrado")
    avaliado = avaliar(db, m)
    tiles = []
    for t in m.tiles:
        cam = db.scalar(select(Camera).options(selectinload(Camera.dvr)).where(Camera.id == t.camera_id))
        try:
            url = isapi._rtsp_url(ConexaoDVR.ao_vivo(cam.dvr), cam.canal, substream=m.qualidade == "sub")
            erro = None
        except Exception as exc:  # noqa: BLE001 — credencial ilegível: tile mostra erro, os outros seguem
            url, erro = None, str(exc)
        tiles.append({"posicao": t.posicao, "camera_id": cam.id, "camera_nome": cam.nome,
                      "dvr_nome": cam.dvr.nome, "canal": cam.canal, "rtsp": url, "erro": erro})
    return {"id": m.id, "nome": m.nome, "grade": m.grade, "qualidade": m.qualidade, "versao": m.versao,
            "tiles": tiles, "alertas": avaliado.alertas}


@router.post("/stream-eventos", status_code=202)
def stream_evento(ev: StreamEventoEntrada, db: Session = Depends(get_db)):
    """O player avisa que uma câmera caiu ou voltou. 'caiu' abre incidente; 'no_ar'/'reconectou' fecha."""
    cam = db.scalar(select(Camera).options(selectinload(Camera.dvr)).where(Camera.id == ev.camera_id))
    if cam is None:
        raise HTTPException(404, "Câmera não encontrada")
    db.add(StreamEvento(**ev.model_dump()))
    if ev.evento in ("caiu", "erro_autenticacao", "imagem_congelada"):
        coletor.abrir_incidente(db, cam.dvr, "stream_caido_tela",
                                f"Tela '{ev.origem}': câmera '{cam.nome}' {ev.evento.replace('_', ' ')}"
                                + (f" ({ev.detalhe})" if ev.detalhe else ""), camera=cam)
    else:
        coletor.fechar_incidentes(db, cam.dvr, "stream_caido_tela", camera=cam)
    db.commit()
    return {"ok": True}
