"""Gravações: buscar, assistir, baixar o trecho inteiro e baixar um recorte exato.

HORÁRIOS: tudo aqui está no RELÓGIO DO DVR (sem fuso). Os DVRs Hikvision gravam com a
hora local e a marcam como "Z"; a busca manda a hora local do mesmo jeito e os
resultados voltam na hora local — é o que aparece na tela do próprio DVR.

Download e recorte ficam registrados na auditoria (imagem de câmera = dado pessoal).
O streaming e o corte reaproveitam o código de campo do v1 (`app.services.isapi`).
"""
from __future__ import annotations

import logging
import re
import unicodedata
from datetime import datetime, timedelta

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api import auditoria
from app.core.acesso import Usuario, usuario_atual
from app.db.sessao import get_db
from app.models import Camera
from app.services import isapi
from app.services.conexao import ConexaoDVR

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/gravacoes", tags=["Gravações"])

MAX_BUSCA = timedelta(days=7)
MAX_RECORTE = timedelta(hours=2)


class Trecho(BaseModel):
    camera_id: int
    inicio: datetime
    fim: datetime
    playback_uri: str
    tamanho_bytes: int | None = None


def _camera(db: Session, camera_id: int) -> Camera:
    cam = db.scalar(select(Camera).options(selectinload(Camera.dvr)).where(Camera.id == camera_id))
    if cam is None:
        raise HTTPException(404, "Câmera não encontrada.")
    return cam


def _sem_fuso(dt: datetime) -> datetime:
    return dt.replace(tzinfo=None)


def _validar_uri(cam: Camera, uri: str) -> None:
    """O link de reprodução vem do navegador: só aceita um que seja deste DVR e deste canal."""
    m = re.match(r"^rtsp://([^/:@]+)(?::\d+)?/Streaming/tracks/(\d+)/?\?", uri)
    if not m or m.group(1) != cam.dvr.ip or int(m.group(2)) // 100 != cam.canal:
        raise HTTPException(422, "Link de gravação não pertence a esta câmera.")


def _exigir_ffmpeg() -> None:
    if isapi.FFMPEG_BIN is None:
        raise HTTPException(500, "ffmpeg não está instalado no servidor.")


@router.get("/buscar", response_model=list[Trecho])
async def buscar(camera_id: int, inicio: datetime, fim: datetime,
                 db: Session = Depends(get_db), _: Usuario = Depends(usuario_atual)):
    inicio, fim = _sem_fuso(inicio), _sem_fuso(fim)
    if fim <= inicio:
        raise HTTPException(422, "O fim precisa ser depois do início.")
    if fim - inicio > MAX_BUSCA:
        raise HTTPException(422, "Busque no máximo 7 dias por vez.")
    cam = _camera(db, camera_id)
    try:
        achados = await isapi.search_recordings(ConexaoDVR.monitoramento(cam.dvr), cam.canal, inicio, fim)
    except httpx.HTTPError as exc:
        raise HTTPException(502, "O DVR não respondeu à busca.") from exc
    return [Trecho(camera_id=cam.id, inicio=m.start_time, fim=m.end_time, playback_uri=m.playback_uri,
                   tamanho_bytes=m.size_bytes) for m in achados]


async def _stream(cam: Camera, uri: str, request: Request):
    _exigir_ffmpeg()
    _validar_uri(cam, uri)
    conn = ConexaoDVR.monitoramento(cam.dvr)
    try:
        codec = await isapi.probe_playback_codec(conn, uri)
    except httpx.HTTPError as exc:
        raise HTTPException(502, "O DVR não entregou a gravação.") from exc
    return isapi.stream_video_pipe(conn, uri, codec, request)


@router.get("/assistir")
async def assistir(request: Request, camera_id: int, playback_uri: str = Query(...),
                   db: Session = Depends(get_db), _: Usuario = Depends(usuario_atual)):
    """Toca no navegador (<video>). O DVR entrega MPEG-PS proprietário, muitas vezes H.265;
    o servidor converte em MP4 fragmentado na hora, sem gravar em disco."""
    cam = _camera(db, camera_id)
    gerador = await _stream(cam, playback_uri, request)
    return StreamingResponse(gerador, media_type="video/mp4", headers={"Accept-Ranges": "none", "Cache-Control": "no-store"})


@router.get("/ao-vivo")
async def ao_vivo(request: Request, camera_id: int, principal: bool = False,
                  db: Session = Depends(get_db), _: Usuario = Depends(usuario_atual)):
    """Câmera AO VIVO no navegador (<video>), como no v1: o ffmpeg lê o RTSP do DVR e entrega MP4
    fragmentado na hora, sem disco. Sub-stream por padrão. O probe roda antes do StreamingResponse
    para um canal fora do ar virar 502 de verdade, e não um vídeo preso em "carregando"."""
    _exigir_ffmpeg()
    cam = _camera(db, camera_id)
    conn = ConexaoDVR.ao_vivo(cam.dvr)     # perfil só de visualização, quando cadastrado
    try:
        codec = await isapi.probe_live_codec(conn, cam.canal, not principal)
    except RuntimeError as exc:
        logger.warning("ao vivo: câmera %s não respondeu: %s", cam.id, exc)
        raise HTTPException(502, "A câmera não respondeu ao vivo.") from exc
    return StreamingResponse(isapi.stream_live_pipe(conn, cam.canal, not principal, codec, request),
                             media_type="video/mp4", headers={"Accept-Ranges": "none", "Cache-Control": "no-store"})


@router.get("/baixar")
async def baixar(request: Request, camera_id: int, playback_uri: str = Query(...),
                 db: Session = Depends(get_db), u: Usuario = Depends(usuario_atual)):
    cam = _camera(db, camera_id)
    gerador = await _stream(cam, playback_uri, request)
    auditoria.registrar(db, request, u, "baixar_gravacao", "camera", cam.id,
                        {"dvr": cam.dvr.nome, "canal": cam.canal, "trecho": playback_uri.split("?", 1)[-1][:120]})
    db.commit()
    nome = f"{_arquivo(cam)}_{datetime.now():%Y%m%d_%H%M%S}.mp4"
    return StreamingResponse(gerador, media_type="video/mp4",
                             headers={"Content-Disposition": f'attachment; filename="{nome}"'})


@router.get("/recortar")
async def recortar(request: Request, camera_id: int, inicio: datetime, fim: datetime,
                   db: Session = Depends(get_db), u: Usuario = Depends(usuario_atual)):
    """Recorte exato [inicio, fim] num MP4 só. Processa tudo antes de responder, para
    um erro virar mensagem clara e não um download preso em 0 bytes."""
    _exigir_ffmpeg()
    inicio, fim = _sem_fuso(inicio), _sem_fuso(fim)
    if fim <= inicio:
        raise HTTPException(422, "O fim precisa ser depois do início.")
    if fim - inicio > MAX_RECORTE:
        raise HTTPException(422, "Recorte de no máximo 2 horas. Para trechos maiores, baixe o segmento inteiro.")
    cam = _camera(db, camera_id)
    conn = ConexaoDVR.monitoramento(cam.dvr)
    try:
        achados = await isapi.search_recordings(conn, cam.canal, inicio, fim)
        if not achados:
            raise HTTPException(404, "Nenhuma gravação nesse intervalo.")
        caminho, pasta = await isapi.prepare_exact_cut(conn, achados, inicio, fim)
    except RuntimeError as exc:
        logger.error("DVR %s: falha no recorte: %s", cam.dvr.nome, exc)
        raise HTTPException(502, "Não foi possível gerar o recorte.") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(502, "O DVR não respondeu.") from exc
    auditoria.registrar(db, request, u, "recortar_gravacao", "camera", cam.id,
                        {"dvr": cam.dvr.nome, "canal": cam.canal, "inicio": inicio.isoformat(), "fim": fim.isoformat()})
    db.commit()
    nome = f"{_arquivo(cam)}_{inicio:%Y%m%d_%H%M%S}-{fim:%H%M%S}.mp4"
    return StreamingResponse(isapi.stream_local_file(caminho, pasta), media_type="video/mp4",
                             headers={"Content-Disposition": f'attachment; filename="{nome}"'})


def _arquivo(cam: Camera) -> str:
    base = unicodedata.normalize("NFKD", f"{cam.dvr.nome}_{cam.nome}").encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("_")[:80] or f"camera{cam.id}"
