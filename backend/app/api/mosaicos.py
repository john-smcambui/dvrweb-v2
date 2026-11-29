"""Mosaicos (layouts de até 4 câmeras). Qual tela mostra qual mosaico fica no TV'sWEB."""
from __future__ import annotations

from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.api import auditoria
from app.api.schemas import MosaicoEntrada, MosaicoSaida
from app.core.acesso import Usuario, exigir_gerente, usuario_atual
from app.db.sessao import get_db
from app.models import Camera, Loja, Mosaico, MosaicoTile

router = APIRouter(prefix="/mosaicos", tags=["Mosaicos"])

# Bitrate presumido quando o DVR não informa (kbps).
_PRESUMIDO = {"main": 4096, "sub": 512}


def avaliar(db: Session, mosaico: Mosaico) -> MosaicoSaida:
    """Estima a banda que UMA tela puxa de cada DVR e avisa se passar do limite."""
    saida = MosaicoSaida.model_validate(mosaico)
    por_dvr: dict[int, float] = defaultdict(float)
    alertas: list[str] = []
    cams = {c.id: c for c in db.scalars(
        select(Camera).options(selectinload(Camera.dvr)).where(Camera.id.in_([t.camera_id for t in mosaico.tiles]))
    )}
    for t in mosaico.tiles:
        cam = cams.get(t.camera_id)
        if cam is None:
            continue
        kbps = getattr(cam, f"{mosaico.qualidade}_bitrate_kbps") or _PRESUMIDO[mosaico.qualidade]
        por_dvr[cam.dvr_id] += kbps / 1000
        codec = getattr(cam, f"{mosaico.qualidade}_codec")
        if not cam.ativa:
            alertas.append(f"'{cam.nome}' está desativada.")
        if codec == "H.265":
            alertas.append(f"'{cam.nome}' está em H.265: toca no player nativo, mas não no navegador.")
    for dvr_id, mbps in por_dvr.items():
        dvr = next(c.dvr for c in cams.values() if c.dvr_id == dvr_id)
        if dvr.banda_saida_max_mbps and mbps > dvr.banda_saida_max_mbps:
            alertas.append(f"Uma tela puxa ~{mbps:.0f} Mbps do DVR '{dvr.nome}', acima do limite de {dvr.banda_saida_max_mbps} Mbps.")
        if not dvr.live_usuario:
            alertas.append(f"DVR '{dvr.nome}' sem usuário só de visualização: o player usará o de monitoramento.")
    saida.banda_estimada_mbps = round(sum(por_dvr.values()), 1) if por_dvr else None
    saida.alertas = alertas
    return saida


def _validar(db: Session, dados: MosaicoEntrada) -> None:
    limite = 1 if dados.grade == "1x1" else 4
    posicoes = [t.posicao for t in dados.tiles]
    if len(posicoes) != len(set(posicoes)):
        raise HTTPException(422, "Duas câmeras na mesma posição.")
    if any(p >= limite for p in posicoes):
        raise HTTPException(422, f"Grade {dados.grade} aceita no máximo {limite} câmera(s).")
    ids = {t.camera_id for t in dados.tiles}
    if ids and len(db.scalars(select(Camera.id).where(Camera.id.in_(ids))).all()) != len(ids):
        raise HTTPException(422, "Câmera inexistente no mosaico.")
    if dados.loja_codigo and not db.get(Loja, dados.loja_codigo):
        raise HTTPException(422, "Loja inexistente.")


def _carregar(db: Session, ident: int) -> Mosaico:
    m = db.scalar(select(Mosaico).options(selectinload(Mosaico.tiles)).where(Mosaico.id == ident))
    if m is None:
        raise HTTPException(404, "Mosaico não encontrado.")
    return m


@router.get("", response_model=list[MosaicoSaida])
def listar(loja: str | None = None, db: Session = Depends(get_db), _: Usuario = Depends(usuario_atual)):
    q = select(Mosaico).options(selectinload(Mosaico.tiles)).order_by(Mosaico.nome)
    if loja:
        q = q.where(Mosaico.loja_codigo == loja)
    return [avaliar(db, m) for m in db.scalars(q)]


@router.get("/{ident}", response_model=MosaicoSaida)
def ver(ident: int, db: Session = Depends(get_db), _: Usuario = Depends(usuario_atual)):
    return avaliar(db, _carregar(db, ident))


@router.post("", response_model=MosaicoSaida, status_code=201)
def criar(dados: MosaicoEntrada, request: Request, db: Session = Depends(get_db), u: Usuario = Depends(exigir_gerente)):
    _validar(db, dados)
    m = Mosaico(nome=dados.nome, loja_codigo=dados.loja_codigo, grade=dados.grade,
                qualidade=dados.qualidade, criado_por=u.login,
                tiles=[MosaicoTile(posicao=t.posicao, camera_id=t.camera_id) for t in dados.tiles])
    db.add(m)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Já existe mosaico com esse nome.") from None
    auditoria.registrar(db, request, u, "criar", "mosaico", m.id, dados.model_dump())
    db.commit()
    return avaliar(db, _carregar(db, m.id))


@router.put("/{ident}", response_model=MosaicoSaida)
def editar(ident: int, dados: MosaicoEntrada, request: Request, db: Session = Depends(get_db),
           u: Usuario = Depends(exigir_gerente)):
    _validar(db, dados)
    m = _carregar(db, ident)
    m.nome, m.loja_codigo, m.grade, m.qualidade = dados.nome, dados.loja_codigo, dados.grade, dados.qualidade
    m.tiles.clear()
    db.flush()
    m.tiles.extend(MosaicoTile(posicao=t.posicao, camera_id=t.camera_id) for t in dados.tiles)
    m.versao += 1
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Já existe mosaico com esse nome.") from None
    auditoria.registrar(db, request, u, "editar", "mosaico", m.id, dados.model_dump())
    db.commit()
    return avaliar(db, _carregar(db, m.id))


@router.delete("/{ident}", status_code=204)
def excluir(ident: int, request: Request, db: Session = Depends(get_db), u: Usuario = Depends(exigir_gerente)):
    m = _carregar(db, ident)
    auditoria.registrar(db, request, u, "excluir", "mosaico", m.id, {"nome": m.nome})
    db.delete(m)
    db.commit()
    return Response(status_code=204)
