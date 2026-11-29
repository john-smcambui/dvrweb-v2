"""Rodada de coleta de um DVR: disponibilidade, aparelho, câmeras, HDDs e gravação.

Abre e fecha incidentes sozinho. O índice único parcial `uq_incidentes_um_aberto`
garante no banco que não existam dois incidentes abertos iguais.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.cripto import ErroCripto
from app.models import (
    DVR, HDD, INCIDENTE_ABERTOS, Camera, GravacaoVerificacao, HDDLeitura, Incidente, StreamEvento,
)
from app.services import descoberta, isapi
from app.services.conexao import ConexaoDVR

logger = logging.getLogger(__name__)


def _agora() -> datetime:
    return datetime.now(timezone.utc)


def abrir_incidente(db: Session, dvr: DVR, tipo: str, descricao: str, *,
                    camera: Camera | None = None, severidade: str = "aviso") -> None:
    existente = db.scalar(select(Incidente).where(
        Incidente.dvr_id == dvr.id,
        Incidente.camera_id == (camera.id if camera else None) if camera else Incidente.camera_id.is_(None),
        Incidente.tipo == tipo,
        Incidente.status.in_(INCIDENTE_ABERTOS),
    ))
    if existente is None:
        db.add(Incidente(dvr_id=dvr.id, camera_id=camera.id if camera else None, tipo=tipo,
                         descricao=descricao, severidade=severidade))


def fechar_incidentes(db: Session, dvr: DVR, tipo: str, *, camera: Camera | None = None,
                      por: str = "sistema") -> None:
    filtro = [Incidente.dvr_id == dvr.id, Incidente.tipo == tipo, Incidente.status.in_(INCIDENTE_ABERTOS)]
    if camera is not None:
        filtro.append(Incidente.camera_id == camera.id)
    for inc in db.scalars(select(Incidente).where(*filtro)):
        inc.status = "resolvido"
        inc.resolvido_em = _agora()
        inc.resolvido_por = por


def _aplicar_cameras(db: Session, dvr: DVR, achadas: list[descoberta.CameraDescoberta]) -> None:
    """Cria câmeras novas e atualiza as existentes. Nunca apaga: um canal que
    sumiu da leitura pode ser só falha momentânea (e tem histórico/mosaicos)."""
    atuais = {c.canal: c for c in dvr.cameras}
    agora = _agora()
    for a in achadas:
        cam = atuais.get(a.canal)
        if cam is None:
            # Canal desabilitado no próprio DVR já nasce desativado (não monitora, não alerta).
            cam = Camera(dvr_id=dvr.id, canal=a.canal, nome=a.nome, ativa=a.habilitada_no_dvr is not False)
            db.add(cam)
            dvr.cameras.append(cam)
        cam.nome = a.nome or cam.nome
        cam.sinal_video = a.sinal_video
        for prefixo, cfg in (("main", a.main), ("sub", a.sub)):
            setattr(cam, f"{prefixo}_codec", cfg.codec)
            setattr(cam, f"{prefixo}_largura", cfg.largura)
            setattr(cam, f"{prefixo}_altura", cfg.altura)
            setattr(cam, f"{prefixo}_fps", cfg.fps)
            setattr(cam, f"{prefixo}_bitrate_kbps", cfg.bitrate_kbps)
        cam.sincronizada_em = agora


async def coletar_dvr(db: Session, dvr: DVR) -> None:
    try:
        conn = ConexaoDVR.monitoramento(dvr)
    except ErroCripto as exc:
        logger.error("DVR %s: credencial ilegível: %s", dvr.nome, exc)
        dvr.status = "erro_autenticacao"
        abrir_incidente(db, dvr, "erro_autenticacao",
                        f"Credencial de monitoramento do DVR '{dvr.nome}' não pôde ser decifrada.",
                        severidade="critico")
        db.commit()
        return

    disp = await isapi.check_dvr_availability(conn)
    if disp == isapi.DvrAvailability.AUTH_ERROR:
        dvr.status = "erro_autenticacao"
        fechar_incidentes(db, dvr, "dvr_offline")
        abrir_incidente(db, dvr, "erro_autenticacao",
                        f"DVR '{dvr.nome}' recusou o usuário de monitoramento (401). Confira usuário/senha.",
                        severidade="critico")
        db.commit()
        return
    if disp == isapi.DvrAvailability.OFFLINE:
        dvr.status = "offline"
        fechar_incidentes(db, dvr, "erro_autenticacao")
        abrir_incidente(db, dvr, "dvr_offline",
                        f"DVR '{dvr.nome}' não respondeu após {isapi.AVAILABILITY_MAX_ATTEMPTS} tentativas.",
                        severidade="critico")
        db.commit()
        return

    dvr.status = "online"
    dvr.ultimo_contato_em = _agora()
    fechar_incidentes(db, dvr, "dvr_offline")
    fechar_incidentes(db, dvr, "erro_autenticacao")

    rel = await descoberta.relogio(conn)
    dvr.fuso_min, dvr.relogio_desvio_s = rel.fuso_min, rel.desvio_s
    # "Agora" no relógio do DVR (naive), referência das buscas de gravação.
    agora_dvr = rel.agora_local or (
        datetime.utcnow() + timedelta(minutes=dvr.fuso_min or 0))
    janela = timedelta(minutes=settings.RECORDING_CHECK_WINDOW_MINUTES)

    info = await descoberta.info_aparelho(conn)
    dvr.modelo = info.modelo or dvr.modelo
    dvr.serial = info.serial or dvr.serial
    dvr.firmware = info.firmware or dvr.firmware

    achadas = await descoberta.cameras(conn)
    if achadas:
        _aplicar_cameras(db, dvr, achadas)
        db.flush()

    # HDDs: estado atual + histórico
    atuais = {h.indice: h for h in dvr.hdds}
    falha = quente = False
    for r in await isapi.check_hdd_health(conn):
        h = atuais.get(r.hdd_index) or HDD(dvr_id=dvr.id, indice=r.hdd_index)
        if h.id is None:
            db.add(h)
        h.capacidade_gb, h.livre_gb, h.temperatura_c = r.capacity_gb, r.free_space_gb, r.temperature_c
        h.smart_status, h.setores_ruins, h.health_score = r.smart_status, r.bad_sectors_count, r.health_score
        h.atualizado_em = _agora()
        db.add(HDDLeitura(dvr_id=dvr.id, indice=r.hdd_index, capacidade_gb=r.capacity_gb,
                          livre_gb=r.free_space_gb, temperatura_c=r.temperature_c,
                          smart_status=r.smart_status, setores_ruins=r.bad_sectors_count,
                          health_score=r.health_score))
        falha |= r.health_score < 50
        quente |= r.temperature_c is not None and r.temperature_c > settings.HDD_TEMP_CRITICAL_C
    if falha:
        abrir_incidente(db, dvr, "hdd_falha", f"HDD com saúde crítica no DVR '{dvr.nome}'.", severidade="critico")
    else:
        fechar_incidentes(db, dvr, "hdd_falha")
    if quente:
        abrir_incidente(db, dvr, "hdd_temperatura", f"HDD acima de {settings.HDD_TEMP_CRITICAL_C:.0f} °C no DVR '{dvr.nome}'.")
    else:
        fechar_incidentes(db, dvr, "hdd_temperatura")

    # Câmeras ativas: sinal de vídeo e gravação, uma a uma
    for cam in [c for c in dvr.cameras if c.ativa]:
        if cam.sinal_video is False:
            abrir_incidente(db, dvr, "camera_sem_sinal", f"Câmera '{cam.nome}' (canal {cam.canal}) sem sinal de vídeo.", camera=cam)
        else:
            fechar_incidentes(db, dvr, "camera_sem_sinal", camera=cam)
        gravando = bool(await isapi.search_recordings(conn, cam.canal, agora_dvr - janela, agora_dvr))
        cam.gravando = gravando
        db.add(GravacaoVerificacao(camera_id=cam.id, gravando=gravando))
        if gravando or cam.sinal_video is False:
            fechar_incidentes(db, dvr, "gravacao_parada", camera=cam)
        else:
            abrir_incidente(db, dvr, "gravacao_parada",
                            f"Câmera '{cam.nome}' (canal {cam.canal}) sem gravação na última "
                            f"{settings.RECORDING_CHECK_WINDOW_MINUTES} min.", camera=cam, severidade="critico")

    db.commit()


def limpar_historico(db: Session) -> None:
    agora = _agora()
    db.execute(delete(HDDLeitura).where(HDDLeitura.lido_em < agora - timedelta(days=settings.RETENCAO_HDD_DIAS)))
    db.execute(delete(GravacaoVerificacao).where(
        GravacaoVerificacao.verificado_em < agora - timedelta(days=settings.RETENCAO_GRAVACAO_DIAS)))
    db.execute(delete(StreamEvento).where(
        StreamEvento.ocorrido_em < agora - timedelta(days=settings.RETENCAO_STREAM_EVENTOS_DIAS)))
    db.commit()


async def coletar_todos(sessao_factory) -> None:
    with sessao_factory() as db:
        ids = list(db.scalars(select(DVR.id).where(DVR.ativo.is_(True)).order_by(DVR.id)))

    async def um(dvr_id: int) -> None:
        with sessao_factory() as db:
            dvr = db.get(DVR, dvr_id)
            if dvr is None:
                return
            try:
                await coletar_dvr(db, dvr)
            except Exception:  # noqa: BLE001 — um DVR com problema não derruba a rodada
                db.rollback()
                logger.exception("DVR %s: falha inesperada na coleta", dvr.nome)

    # Até 4 DVRs em paralelo.
    sem = asyncio.Semaphore(4)

    async def limitado(i: int) -> None:
        async with sem:
            await um(i)

    await asyncio.gather(*(limitado(i) for i in ids))
