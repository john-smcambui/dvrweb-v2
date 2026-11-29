"""Mapas das lojas com a posição de cada câmera, e fotos de campo das câmeras."""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api import auditoria
from app.core.acesso import Usuario, exigir_gerente, usuario_atual
from app.db.sessao import get_db
from app.models import DVR, Camera, CameraFoto, Loja, MapaPino
from app.services import mapas

router = APIRouter(tags=["Mapas"])
FOTO_MAX_BYTES = 5 * 1024 * 1024
FOTO_TIPOS = {"image/jpeg", "image/png", "image/webp"}


class PinoEntrada(BaseModel):
    loja_codigo: str
    arquivo_mapa: str = Field(max_length=255)
    camera_id: int
    x_pct: float = Field(ge=0, le=100)
    y_pct: float = Field(ge=0, le=100)
    rotulo: str | None = Field(default=None, max_length=120)


class PinoMover(BaseModel):
    x_pct: float = Field(ge=0, le=100)
    y_pct: float = Field(ge=0, le=100)
    rotulo: str | None = Field(default=None, max_length=120)


class PinoSaida(BaseModel):
    id: int
    loja_codigo: str
    arquivo_mapa: str
    camera_id: int
    x_pct: float
    y_pct: float
    rotulo: str | None
    model_config = {"from_attributes": True}


def _loja(db: Session, codigo: str) -> Loja:
    loja = db.get(Loja, codigo)
    if loja is None:
        raise HTTPException(404, "Loja não encontrada.")
    return loja


@router.get("/mapas")
def listar(db: Session = Depends(get_db), _: Usuario = Depends(usuario_atual)):
    """Lojas que têm plantas na pasta de campo."""
    saida = []
    for loja in db.scalars(select(Loja).where(Loja.ativa.is_(True)).order_by(Loja.codigo)):
        lista = mapas.mapas_da_loja(loja)
        if lista:
            saida.append({"loja_codigo": loja.codigo, "loja_nome": loja.nome, "mapas": lista})
    return saida


@router.get("/mapas/imagem")
def imagem(loja: str, arquivo: str, db: Session = Depends(get_db), _: Usuario = Depends(usuario_atual)):
    caminho = mapas.caminho_mapa(_loja(db, loja), arquivo)
    if caminho is None:
        raise HTTPException(404, "Mapa não encontrado.")
    return FileResponse(caminho, headers={"Cache-Control": "private, max-age=3600"})


@router.get("/mapas/pinos", response_model=list[PinoSaida])
def pinos(loja: str, arquivo: str, db: Session = Depends(get_db), _: Usuario = Depends(usuario_atual)):
    return db.scalars(select(MapaPino).where(MapaPino.loja_codigo == loja, MapaPino.arquivo_mapa == arquivo)
                      .order_by(MapaPino.id)).all()


@router.post("/mapas/pinos", response_model=PinoSaida, status_code=201)
def criar_pino(dados: PinoEntrada, request: Request, db: Session = Depends(get_db), u: Usuario = Depends(exigir_gerente)):
    loja = _loja(db, dados.loja_codigo)
    if mapas.caminho_mapa(loja, dados.arquivo_mapa) is None:
        raise HTTPException(422, "Mapa não encontrado nessa loja.")
    if db.get(Camera, dados.camera_id) is None:
        raise HTTPException(422, "Câmera inexistente.")
    pino = MapaPino(**dados.model_dump())
    db.add(pino)
    db.flush()
    auditoria.registrar(db, request, u, "criar", "mapa_pino", pino.id, dados.model_dump())
    db.commit()
    return pino


@router.patch("/mapas/pinos/{ident}", response_model=PinoSaida)
def mover_pino(ident: int, dados: PinoMover, request: Request, db: Session = Depends(get_db), u: Usuario = Depends(exigir_gerente)):
    pino = db.get(MapaPino, ident) or _nao_achou()
    pino.x_pct, pino.y_pct = dados.x_pct, dados.y_pct
    if "rotulo" in dados.model_fields_set:
        pino.rotulo = dados.rotulo
    auditoria.registrar(db, request, u, "editar", "mapa_pino", pino.id, dados.model_dump())
    db.commit()
    return pino


@router.delete("/mapas/pinos/{ident}", status_code=204)
def excluir_pino(ident: int, request: Request, db: Session = Depends(get_db), u: Usuario = Depends(exigir_gerente)):
    pino = db.get(MapaPino, ident) or _nao_achou()
    auditoria.registrar(db, request, u, "excluir", "mapa_pino", pino.id, {"camera_id": pino.camera_id})
    db.delete(pino)
    db.commit()
    return Response(status_code=204)


def _nao_achou():
    raise HTTPException(404, "Pino não encontrado.")


# ---------------------------------------------------------------- fotos de campo
def _camera(db: Session, ident: int) -> Camera:
    cam = db.scalar(select(Camera).options(selectinload(Camera.dvr).selectinload(DVR.loja)).where(Camera.id == ident))
    if cam is None:
        raise HTTPException(404, "Câmera não encontrada.")
    return cam


@router.get("/cameras/{ident}/foto-campo")
def foto_campo(ident: int, db: Session = Depends(get_db), _: Usuario = Depends(usuario_atual)):
    """Foto enviada pelo painel, se houver; senão a foto de campo da pasta. 404 se nenhuma."""
    enviada = db.get(CameraFoto, ident)
    if enviada:
        return Response(enviada.dados, media_type=enviada.content_type,
                        headers={"X-Origem-Foto": "enviada", "Cache-Control": "private, max-age=300"})
    caminho = mapas.foto_de_campo(_camera(db, ident))
    if caminho is None:
        raise HTTPException(404, "Sem foto de campo para esta câmera.")
    return FileResponse(caminho, headers={"X-Origem-Foto": "pasta", "Cache-Control": "private, max-age=3600"})


@router.post("/cameras/{ident}/foto-campo", status_code=204)
async def enviar_foto(ident: int, request: Request, arquivo: UploadFile = File(...),
                      db: Session = Depends(get_db), u: Usuario = Depends(exigir_gerente)):
    cam = _camera(db, ident)
    if arquivo.content_type not in FOTO_TIPOS:
        raise HTTPException(422, "Envie JPG, PNG ou WEBP.")
    dados = await arquivo.read(FOTO_MAX_BYTES + 1)
    if len(dados) > FOTO_MAX_BYTES:
        raise HTTPException(413, "Foto maior que 5 MB.")
    foto = db.get(CameraFoto, cam.id) or CameraFoto(camera_id=cam.id)
    foto.content_type, foto.dados = arquivo.content_type, dados
    db.add(foto)
    auditoria.registrar(db, request, u, "enviar_foto", "camera", cam.id, {"bytes": len(dados)})
    db.commit()
    return Response(status_code=204)


@router.delete("/cameras/{ident}/foto-campo", status_code=204)
def apagar_foto(ident: int, request: Request, db: Session = Depends(get_db), u: Usuario = Depends(exigir_gerente)):
    foto = db.get(CameraFoto, ident)
    if foto:
        db.delete(foto)
        auditoria.registrar(db, request, u, "apagar_foto", "camera", ident)
        db.commit()
    return Response(status_code=204)
