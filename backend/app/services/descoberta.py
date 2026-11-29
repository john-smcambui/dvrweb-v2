"""Descoberta automática: dados do aparelho e câmeras (canais + configuração dos streams).

No v1 os canais eram cadastrados à mão e, na prática, ninguém cadastrou — o
monitoramento de gravação ficava desligado. Aqui o coletor lê tudo do próprio DVR:

- /ISAPI/System/deviceInfo           modelo, serial, firmware
- /ISAPI/System/Video/inputs/channels nome real e sinal de vídeo de cada canal
- /ISAPI/Streaming/channels          codec, resolução, fps e bitrate do main (x01) e sub (x02)
"""
from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpx

from app.services import isapi
from app.services.conexao import ConexaoDVR

logger = logging.getLogger(__name__)


@dataclass
class InfoAparelho:
    modelo: str | None = None
    serial: str | None = None
    firmware: str | None = None


@dataclass
class ConfigStream:
    codec: str | None = None
    largura: int | None = None
    altura: int | None = None
    fps: float | None = None
    bitrate_kbps: int | None = None


@dataclass
class CameraDescoberta:
    canal: int
    nome: str
    sinal_video: bool | None = None
    habilitada_no_dvr: bool | None = None   # videoInputEnabled
    main: ConfigStream = field(default_factory=ConfigStream)
    sub: ConfigStream = field(default_factory=ConfigStream)


def _int(valor) -> int | None:
    try:
        return int(str(valor).strip())
    except (TypeError, ValueError):
        return None


def re_sem_espaco(valor: str) -> str:
    return "".join(ch for ch in valor.lower() if ch.isalnum())


def _codec(valor: str | None) -> str | None:
    if not valor:
        return None
    v = valor.strip().upper().replace(".", "").replace("-", "")
    return {"H264": "H.264", "H265": "H.265", "HEVC": "H.265", "MJPEG": "MJPEG"}.get(v, valor.strip())


@dataclass
class Relogio:
    agora_local: "datetime | None" = None   # hora do DVR, sem fuso (é o que ele usa nas gravações)
    fuso_min: int | None = None
    desvio_s: int | None = None             # DVR menos servidor, em segundos


async def relogio(conn: ConexaoDVR) -> Relogio:
    """Lê /ISAPI/System/time. Os DVRs gravam com a hora local marcada como "Z"
    (confirmado no DVR 74: localTime -03:00, gravações em hora local com Z);
    por isso a busca de gravação precisa usar a hora LOCAL do próprio DVR."""
    try:
        resp = await isapi._isapi_request(conn, "GET", "/ISAPI/System/time")
        resp.raise_for_status()
        bruto = isapi._xml_to_dict(isapi._parse_isapi_xml(resp)).get("localTime") or ""
        dt = datetime.fromisoformat(bruto.strip().replace("Z", "+00:00"))
    except (httpx.HTTPError, ET.ParseError, ValueError) as exc:
        logger.warning("DVR %s: relógio indisponível: %s", conn.nome, exc)
        return Relogio()
    if dt.tzinfo is None:
        return Relogio(agora_local=dt)
    fuso = int(dt.utcoffset().total_seconds() // 60)
    desvio = int((dt - datetime.now(timezone.utc)).total_seconds())
    return Relogio(agora_local=dt.replace(tzinfo=None), fuso_min=fuso, desvio_s=desvio)


async def info_aparelho(conn: ConexaoDVR) -> InfoAparelho:
    try:
        resp = await isapi._isapi_request(conn, "GET", "/ISAPI/System/deviceInfo")
        resp.raise_for_status()
        dados = isapi._xml_to_dict(isapi._parse_isapi_xml(resp))
    except (httpx.HTTPError, ET.ParseError) as exc:
        logger.warning("DVR %s: deviceInfo indisponível: %s", conn.nome, exc)
        return InfoAparelho()
    return InfoAparelho(
        modelo=(dados.get("model") or "").strip() or None,
        serial=(dados.get("serialNumber") or "").strip() or None,
        firmware=" ".join(x for x in [dados.get("firmwareVersion"), dados.get("firmwareReleasedDate")] if x) or None,
    )


def _ler_stream(el: ET.Element) -> tuple[int | None, ConfigStream]:
    dados = isapi._xml_to_dict(el)
    ident = _int(dados.get("id"))
    video = dados.get("Video") if isinstance(dados.get("Video"), dict) else {}
    fps_raw = _int(video.get("maxFrameRate"))
    # A Hikvision manda fps x100 (2500 = 25 fps).
    fps = fps_raw / 100 if fps_raw and fps_raw > 100 else (float(fps_raw) if fps_raw else None)
    modo = (video.get("videoQualityControlType") or "").upper()
    bitrate = _int(video.get("vbrUpperCap")) if modo == "VBR" else _int(video.get("constantBitRate"))
    bitrate = bitrate or _int(video.get("constantBitRate")) or _int(video.get("vbrUpperCap"))
    return ident, ConfigStream(
        codec=_codec(video.get("videoCodecType")),
        largura=_int(video.get("videoResolutionWidth")),
        altura=_int(video.get("videoResolutionHeight")),
        fps=fps,
        bitrate_kbps=bitrate,
    )


async def cameras(conn: ConexaoDVR) -> list[CameraDescoberta]:
    """Lista de câmeras do DVR. Lista vazia = não foi possível ler (não apaga nada)."""
    por_canal: dict[int, CameraDescoberta] = {}

    # Entradas de vídeo: nome, se o canal está habilitado e o sinal.
    # Leitura própria (não a do v1): o DVR 74 responde <resDesc>NO VIDEO</resDesc>, com
    # espaço, e o v1 só reconhecia "novideo" — câmera sem imagem aparecia como "sinal OK".
    try:
        resp = await isapi._isapi_request(conn, "GET", "/ISAPI/System/Video/inputs/channels")
        resp.raise_for_status()
        for el in isapi._find_elements_by_tag(isapi._parse_isapi_xml(resp), "videoinputchannel"):
            dados = isapi._xml_to_dict(el)
            canal = _int(dados.get("id") or dados.get("inputPort"))
            if not canal:
                continue
            habilitada = str(dados.get("videoInputEnabled", "true")).strip().lower() != "false"
            estado = re_sem_espaco(dados.get("videoInputStatus") or dados.get("resDesc") or "")
            sem_sinal = estado in {"novideo", "videosignallost", "videoloss", "abnormal", "nosignal"}
            por_canal[canal] = CameraDescoberta(
                canal=canal, nome=(dados.get("name") or f"Canal {canal}").strip(),
                sinal_video=None if not estado else not sem_sinal, habilitada_no_dvr=habilitada,
            )
    except (httpx.HTTPError, ET.ParseError) as exc:
        logger.warning("DVR %s: entradas de vídeo indisponíveis: %s", conn.nome, exc)

    try:
        resp = await isapi._isapi_request(conn, "GET", "/ISAPI/Streaming/channels")
        resp.raise_for_status()
        raiz = isapi._parse_isapi_xml(resp)
        for el in isapi._find_elements_by_tag(raiz, "streamingchannel"):
            ident, cfg = _ler_stream(el)
            if not ident or ident < 100:
                continue
            canal, faixa = divmod(ident, 100)
            cam = por_canal.setdefault(canal, CameraDescoberta(canal=canal, nome=f"Canal {canal}"))
            if faixa == 1:
                cam.main = cfg
            elif faixa == 2:
                cam.sub = cfg
    except (httpx.HTTPError, ET.ParseError) as exc:
        logger.warning("DVR %s: configuração dos streams indisponível: %s", conn.nome, exc)

    return [por_canal[c] for c in sorted(por_canal)]
