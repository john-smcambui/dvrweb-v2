"""
Cliente de integração com a ISAPI (Intelligent Security API) da Hikvision.

Este módulo concentra:
- Verificação de disponibilidade (online/offline) do DVR.
- Verificação de saúde de HDDs (SMART, temperatura, setores defeituosos).
- Cálculo do Health Score (0-100).
- Verificação/busca de gravações por canal.
- Proxy de streaming de download de vídeos gravados.

Observação importante: os caminhos exatos da ISAPI podem variar entre
modelos e versões de firmware de DVR/NVR Hikvision. Os endpoints abaixo
seguem a documentação pública da ISAPI (v1/v2) mais comum para as linhas
DVR (Turbo HD) e NVR. Ajuste os paths conforme o firmware do equipamento.
"""
from __future__ import annotations

import asyncio
import codecs
import contextlib
import enum
import logging
import os
import re
import shutil
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import AsyncIterator, Optional
from urllib.parse import parse_qs, quote, urlparse
from xml.sax.saxutils import escape

import httpx
from fastapi import Request

from app.core.config import settings
from app.services.conexao import ConexaoDVR as DVR  # v2: adaptador sem segredo em ORM

logger = logging.getLogger(__name__)


def _utf8_with_latin1_fallback(error: UnicodeDecodeError) -> tuple[str, int]:
    """Decodifica só o(s) byte(s) que falharam como UTF-8, usando Latin-1.

    Alguns firmwares Hikvision misturam encoding no mesmo XML: parte dos
    nomes de câmera é UTF-8 válido, parte foi digitada localmente no DVR
    em Latin-1/Windows-1252 (observado em campo: "Câmara1" chega como um
    único byte 0xE2 inválido em UTF-8, mas outros nomes no mesmo documento
    já vêm em UTF-8 correto). Um fallback "tudo ou nada" (decodificar o
    corpo inteiro como Latin-1 assim que qualquer byte falha) corrompe os
    nomes que já estavam corretos; aqui só o(s) byte(s) problemático(s)
    são reinterpretados, preservando o resto do texto UTF-8 válido.
    """
    bad_bytes = error.object[error.start : error.end]
    return bad_bytes.decode("latin-1"), error.end


codecs.register_error("isapi_latin1_fallback", _utf8_with_latin1_fallback)

_XMLNS_ATTR_RE = re.compile(r'\s+xmlns(:\w+)?="[^"]*"')
_XML_DECL_RE = re.compile(r'^\s*<\?xml[^>]*\?>')


def _strip_namespaces(xml_text: str) -> str:
    """Remove declarações `xmlns` do XML antes do parse.

    Firmwares Hikvision costumam declarar um namespace default
    (`xmlns="http://www.hikvision.com/ver20/XMLSchema"`), o que faz o
    ElementTree qualificar toda tag como `{namespace}tag`. Removendo a
    declaração do texto antes de `ET.fromstring`, as tags voltam a ficar
    "soltas" (`tag`), evitando que comparações diretas (`el.tag == "hdd"`)
    falhem silenciosamente por causa do namespace.
    """
    return _XMLNS_ATTR_RE.sub("", xml_text)


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _xml_to_dict(element: ET.Element) -> dict:
    """Converte um elemento XML (com namespace Hikvision) em dict simples."""
    result: dict = {}
    for child in element:
        tag = _strip_ns(child.tag)
        if list(child):
            result[tag] = _xml_to_dict(child)
        else:
            result[tag] = (child.text or "").strip()
    return result


def _decode_isapi_body(raw: bytes) -> str:
    """Decodifica o corpo da resposta ISAPI tolerando encoding mal declarado
    e misturado (ver `_utf8_with_latin1_fallback`)."""
    text = raw.decode("utf-8", errors="isapi_latin1_fallback")
    # Um `str` já decodificado com uma declaração <?xml ... encoding="..."?>
    # ainda no texto faz o ElementTree recusar o parse ("Unicode strings
    # with encoding declaration are not supported"); removemos a declaração
    # já que a decodificação acima a torna redundante.
    return _XML_DECL_RE.sub("", text, count=1)


def _parse_isapi_xml(response: httpx.Response) -> ET.Element:
    text = _decode_isapi_body(response.content)
    return ET.fromstring(_strip_namespaces(text))


def _find_elements_by_tag(root: ET.Element, tag_name: str) -> list[ET.Element]:
    """Busca elementos por nome de tag, ignorando caixa e namespace.

    Alguns firmwares usam casing diferente do documentado (`HDD` vs `hdd`),
    o que faz comparações exatas (`el.tag == "HDD"`) não encontrarem nada e
    o dado correspondente nunca ser persistido — daí métricas aparecendo
    como "—" no dashboard mesmo com o DVR respondendo normalmente.
    """
    target = tag_name.lower()
    if _strip_ns(root.tag).lower() == target:
        return [root]
    direct = [el for el in root if _strip_ns(el.tag).lower() == target]
    if direct:
        return direct
    return [el for el in root.iter() if _strip_ns(el.tag).lower() == target]


def _base_url(dvr: DVR, port: Optional[int] = None) -> str:
    port = port if port is not None else dvr.porta
    scheme = "https" if port == 443 else "http"
    return f"{scheme}://{dvr.ip_address}:{port}"


_STANDARD_WEB_PORTS = [80, 8000, 8080, 443]


def _candidate_ports(dvr: DVR) -> list[int]:
    """Portas HTTP a tentar para chamadas ISAPI, na ordem de tentativa.

    - A porta 8000 é a porta SDK binária do iVMS/Hik-Connect (não fala
      HTTP/ISAPI): se o DVR estiver cadastrado nela, pulamos direto para
      as portas web candidatas em vez de gastar uma tentativa nela.
    - Para qualquer outra porta cadastrada, tentamos primeiro a porta
      informada; se a chamada falhar ao conectar OU responder HTTP
      403/404 (serviço alcançado, mas não é a ISAPI — sinal de porta
      errada), caímos automaticamente para as portas web padrão
      Hikvision como alternativa (ver `_isapi_request`).
    """
    if dvr.porta == 8000:
        return [p for p in _STANDARD_WEB_PORTS if p != 8000]
    return [dvr.porta] + [p for p in _STANDARD_WEB_PORTS if p != dvr.porta]


def _iso(dt: datetime) -> str:
    """Formata `dt` como ISO 8601 UTC (`YYYY-MM-DDTHH:MM:SSZ`).

    Converte para UTC antes de formatar quando `dt` tem tzinfo (evita
    anexar "Z" ao horário local de um datetime não-UTC); datetimes naive
    são tratados como já estando em UTC (ex.: `datetime.utcnow()`).
    """
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _to_naive_utc(dt: datetime) -> datetime:
    """Normaliza `dt` para naive UTC, para poder comparar/subtrair com os
    horários vindos de `_parse_isapi_datetime` (sempre naive, ver acima)."""
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _parse_isapi_datetime(value: str) -> Optional[datetime]:
    value = (value or "").strip()
    if not value:
        return None
    try:
        if value.endswith("Z"):
            return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
        return datetime.fromisoformat(value)
    except ValueError:
        return None


async def _isapi_request(
    dvr: DVR,
    method: str,
    path: str,
    *,
    content: Optional[str] = None,
    headers: Optional[dict] = None,
) -> httpx.Response:
    """Executa uma chamada ISAPI com resolução automática de porta e auth.

    - Tenta cada porta candidata (ver `_candidate_ports`) em sequência,
      avançando para a próxima em caso de falha de conexão OU de resposta
      HTTP 403/404 (a porta está aberta mas não fala ISAPI — indício de
      porta errada). Qualquer outro status (200, 401 já tratado, 5xx etc.)
      é considerado "achou o serviço certo" e é devolvido como está.
    - Em cada porta, tenta primeiro `httpx.DigestAuth`; se o DVR responder
      401, refaz a mesma chamada com `httpx.BasicAuth` antes de desistir
      dessa porta.
    """
    last_exc: Optional[Exception] = None
    candidates = _candidate_ports(dvr)

    async with httpx.AsyncClient(timeout=settings.ISAPI_TIMEOUT_SECONDS, verify=False) as client:
        for index, port in enumerate(candidates):
            url = f"{_base_url(dvr, port)}{path}"
            logger.debug("DVR %s: %s %s (Digest auth)", dvr.nome, method, url)
            try:
                response = await client.request(
                    method, url, content=content, headers=headers,
                    auth=httpx.DigestAuth(dvr.usuario, dvr.senha),
                )
                if response.status_code == 401:
                    logger.info(
                        "DVR %s: Digest auth recusado (401) em %s, tentando Basic auth", dvr.nome, url
                    )
                    response = await client.request(
                        method, url, content=content, headers=headers,
                        auth=httpx.BasicAuth(dvr.usuario, dvr.senha),
                    )
                    if response.status_code == 401:
                        logger.warning(
                            "DVR %s: 401 Unauthorized em %s com Digest e Basic — "
                            "usuário/senha cadastrados provavelmente estão incorretos.",
                            dvr.nome, url,
                        )
            except httpx.ConnectTimeout as exc:
                last_exc = exc
                logger.debug(
                    "DVR %s: timeout ao CONECTAR na porta %s (limite %ss): %s",
                    dvr.nome, port, settings.ISAPI_TIMEOUT_SECONDS, exc,
                )
                if port != dvr.porta:
                    logger.warning(
                        "DVR %s: timeout ao conectar na porta %s, tentando próxima porta candidata",
                        dvr.nome, port,
                    )
                continue
            except httpx.ConnectError as exc:
                last_exc = exc
                logger.debug(
                    "DVR %s: conexão recusada/erro de rede na porta %s: %s", dvr.nome, port, exc
                )
                if port != dvr.porta:
                    logger.warning(
                        "DVR %s: conexão recusada na porta %s, tentando próxima porta candidata",
                        dvr.nome, port,
                    )
                continue
            except httpx.ReadTimeout as exc:
                last_exc = exc
                logger.warning(
                    "DVR %s: conectou na porta %s mas o DVR não respondeu a tempo "
                    "(timeout de leitura, limite %ss) — dispositivo pode estar sobrecarregado: %s",
                    dvr.nome, port, settings.ISAPI_TIMEOUT_SECONDS, exc,
                )
                continue

            is_last_candidate = index == len(candidates) - 1
            if response.status_code in (403, 404) and not is_last_candidate:
                logger.info(
                    "DVR %s: porta %s respondeu HTTP %s em %s (serviço não é a ISAPI), "
                    "tentando próxima porta candidata",
                    dvr.nome, port, response.status_code, path,
                )
                continue

            if port != dvr.porta:
                logger.info(
                    "DVR %s: ISAPI respondendo na porta %s (cadastrada: %s)", dvr.nome, port, dvr.porta
                )
            return response

    assert last_exc is not None
    logger.warning(
        "DVR %s (%s): nenhuma porta candidata respondeu (%s). Ative LOG_LEVEL=DEBUG "
        "para ver a tentativa porta a porta.",
        dvr.nome, dvr.ip_address, type(last_exc).__name__,
    )
    raise last_exc


# ---------------------------------------------------------------------------
# Health score
# ---------------------------------------------------------------------------


def calculate_health_score(
    smart_status: Optional[str], temp: Optional[float], bad_sectors: int
) -> int:
    """Calcula o Health Score (0-100) de um HDD a partir dos dados SMART.

    - Base = 100.
    - SMART != "ok"/"normal" -> -50 (status degradado/desconhecido) a -100
      (falha confirmada).
    - Temp > HDD_TEMP_WARNING_C (default 45) -> -15 pontos.
    - Temp > HDD_TEMP_CRITICAL_C (default 55) -> -35 pontos (substitui a
      penalidade de warning, não acumula com ela).
    - Bad sectors -> -5 pontos por setor defeituoso.
    - Resultado sempre limitado ao intervalo [0, 100].
    """
    score = 100

    if smart_status:
        normalized = smart_status.strip().lower()
        if normalized in {"ok", "normal", "healthy", "good"}:
            pass
        elif normalized in {"bad", "failed", "failure", "abnormal", "error"}:
            score -= 100
        else:
            score -= 50

    if temp is not None:
        if temp > settings.HDD_TEMP_CRITICAL_C:
            score -= 35
        elif temp > settings.HDD_TEMP_WARNING_C:
            score -= 15

    if bad_sectors:
        score -= min(bad_sectors * 5, 100)

    return max(0, min(100, score))


# ---------------------------------------------------------------------------
# Disponibilidade
# ---------------------------------------------------------------------------


class DvrAvailability(str, enum.Enum):
    ONLINE = "online"
    OFFLINE = "offline"
    AUTH_ERROR = "auth_error"


AVAILABILITY_MAX_ATTEMPTS = 3
AVAILABILITY_RETRY_DELAY_SECONDS = 1.0


async def check_dvr_availability(dvr: DVR) -> DvrAvailability:
    """Verifica disponibilidade do DVR via ISAPI (endpoint deviceInfo).

    Faz até `AVAILABILITY_MAX_ATTEMPTS` tentativas, mas SÓ para falhas de
    conexão (timeout, rede) — uma blip passageira de rede não deve virar
    incidente de "offline" sozinha. Um 401 (credenciais erradas em Digest
    e Basic) é um sinal definitivo — o dispositivo respondeu, então não há
    razão para retry — e é reportado como `AUTH_ERROR`, distinto de
    `OFFLINE`, para não confundir "sem rede" com "senha errada" no
    incidente aberto depois.

    Detalhes porta a porta (timeout, conexão recusada) são logados dentro
    de `_isapi_request`; ative `LOG_LEVEL=DEBUG` para vê-los.
    """
    last_exc: Optional[Exception] = None

    for attempt in range(1, AVAILABILITY_MAX_ATTEMPTS + 1):
        try:
            response = await _isapi_request(dvr, "GET", "/ISAPI/System/deviceInfo")
        except httpx.HTTPError as exc:
            last_exc = exc
            logger.warning(
                "DVR %s (%s): tentativa %d/%d falhou (%s): %s",
                dvr.nome, dvr.ip_address, attempt, AVAILABILITY_MAX_ATTEMPTS, type(exc).__name__, exc,
            )
            if attempt < AVAILABILITY_MAX_ATTEMPTS:
                await asyncio.sleep(AVAILABILITY_RETRY_DELAY_SECONDS)
            continue

        if response.status_code == 401:
            logger.warning(
                "DVR %s (%s): 401 Unauthorized (Digest e Basic) — credenciais incorretas.",
                dvr.nome, dvr.ip_address,
            )
            return DvrAvailability.AUTH_ERROR

        if response.status_code == 200:
            return DvrAvailability.ONLINE

        logger.warning(
            "DVR %s (%s): tentativa %d/%d — HTTP %s inesperado em deviceInfo",
            dvr.nome, dvr.ip_address, attempt, AVAILABILITY_MAX_ATTEMPTS, response.status_code,
        )
        if attempt < AVAILABILITY_MAX_ATTEMPTS:
            await asyncio.sleep(AVAILABILITY_RETRY_DELAY_SECONDS)

    logger.warning(
        "DVR %s (%s): offline após %d tentativas (%s)",
        dvr.nome, dvr.ip_address, AVAILABILITY_MAX_ATTEMPTS,
        type(last_exc).__name__ if last_exc else "resposta inesperada",
    )
    return DvrAvailability.OFFLINE


async def check_dvr_online(dvr: DVR) -> bool:
    """Atalho booleano sobre `check_dvr_availability` (usado pelo dashboard,
    que só precisa saber "confiável para ler dados" — AUTH_ERROR conta
    como não-online porque não conseguimos ler nada do DVR de qualquer
    forma)."""
    return await check_dvr_availability(dvr) == DvrAvailability.ONLINE


# ---------------------------------------------------------------------------
# Saúde de HDDs
# ---------------------------------------------------------------------------


@dataclass
class HDDHealthReading:
    hdd_index: int
    capacity_gb: Optional[float]
    free_space_gb: Optional[float]
    temperature_c: Optional[float]
    smart_status: Optional[str]
    bad_sectors_count: int
    health_score: int


_HDD_PATHS = [
    # Confirmado por teste direto contra DVRs reais em campo: firmwares
    # Turbo HD respondem aqui, e /ISAPI/System/Hardware/HDD dá 404 neles.
    "/ISAPI/ContentMgmt/Storage/hdd",
    # Path documentado publicamente para outras linhas DVR/NVR — mantido
    # como fallback para não perder compatibilidade com esses modelos.
    "/ISAPI/System/Hardware/HDD",
]


async def check_hdd_health(dvr: DVR) -> list[HDDHealthReading]:
    """Consulta o endpoint de HDD do DVR (ver `_HDD_PATHS`) e retorna leituras de saúde por HDD."""
    readings: list[HDDHealthReading] = []

    root: Optional[ET.Element] = None
    last_exc: Optional[Exception] = None
    for path in _HDD_PATHS:
        try:
            response = await _isapi_request(dvr, "GET", path)
            response.raise_for_status()
            root = _parse_isapi_xml(response)
            break
        except (httpx.HTTPError, ET.ParseError) as exc:
            last_exc = exc
            logger.debug("DVR %s: %s falhou (%s), tentando próximo path de HDD", dvr.nome, path, exc)
            continue

    if root is None:
        logger.error("Falha ao consultar HDDs do DVR %s (nenhum path conhecido respondeu): %s", dvr.nome, last_exc)
        return readings

    hdd_elements = _find_elements_by_tag(root, "hdd")

    for index, hdd_el in enumerate(hdd_elements, start=1):
        data = _xml_to_dict(hdd_el)

        try:
            capacity_gb = float(data["capacity"]) / 1024 if data.get("capacity") else None
        except (TypeError, ValueError):
            capacity_gb = None
        try:
            free_space_gb = float(data["freeSpace"]) / 1024 if data.get("freeSpace") else None
        except (TypeError, ValueError):
            free_space_gb = None

        temp_raw = data.get("temperature") or data.get("hddTemperature")
        try:
            temperature_c = float(temp_raw) if temp_raw else None
        except (TypeError, ValueError):
            temperature_c = None

        smart_status = data.get("status") or data.get("smartStatus") or data.get("hddStatus")

        try:
            bad_sectors_count = int(
                data.get("badSectors")
                or data.get("badSector")
                or data.get("badBlocks")
                or data.get("badBlock")
                or 0
            )
        except (TypeError, ValueError):
            bad_sectors_count = 0

        try:
            hdd_index = int(data.get("id", index))
        except (TypeError, ValueError):
            hdd_index = index

        health_score = calculate_health_score(smart_status, temperature_c, bad_sectors_count)

        readings.append(
            HDDHealthReading(
                hdd_index=hdd_index,
                capacity_gb=capacity_gb,
                free_space_gb=free_space_gb,
                temperature_c=temperature_c,
                smart_status=smart_status,
                bad_sectors_count=bad_sectors_count,
                health_score=health_score,
            )
        )

    return readings


def _format_uptime(total_seconds: int) -> str:
    """Formata segundos de uptime como "{dias} dias, HH:MM" (ex.: "5 dias, 03:20")."""
    days, remainder = divmod(max(total_seconds, 0), 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, _ = divmod(remainder, 60)
    return f"{days} dias, {hours:02d}:{minutes:02d}"


@dataclass
class DeviceStatus:
    uptime: Optional[str]
    cpu_temperature_c: Optional[float]


async def get_device_status(dvr: DVR) -> DeviceStatus:
    """Consulta /ISAPI/System/status: uptime formatado e temperatura da CPU.

    Nem todo firmware expõe `<cpuTemperature>` aqui — confirmado em campo:
    DVRs Turbo HD reais só retornam `<CPUList>`/`<MemoryList>` (utilização,
    sem temperatura). Quando ausente, o chamador (dashboard.py) usa a
    média dos sensores de HDD como fallback.
    """
    empty = DeviceStatus(uptime=None, cpu_temperature_c=None)
    try:
        response = await _isapi_request(dvr, "GET", "/ISAPI/System/status")
        response.raise_for_status()
        root = _parse_isapi_xml(response)
    except (httpx.HTTPError, ET.ParseError) as exc:
        logger.error("Falha ao consultar status do DVR %s: %s", dvr.nome, exc)
        return empty

    data = _xml_to_dict(root)

    uptime_raw = data.get("deviceUpTime")
    try:
        uptime_seconds = int(uptime_raw) if uptime_raw else None
    except (TypeError, ValueError):
        uptime_seconds = None
    uptime = _format_uptime(uptime_seconds) if uptime_seconds is not None else None

    cpu_temp_raw = data.get("cpuTemperature")
    if not cpu_temp_raw:
        cpu_list = data.get("CPUList")
        cpu_entry = cpu_list.get("CPU") if isinstance(cpu_list, dict) else None
        if isinstance(cpu_entry, dict):
            cpu_temp_raw = cpu_entry.get("cpuTemperature")
    try:
        cpu_temperature_c = float(cpu_temp_raw) if cpu_temp_raw else None
    except (TypeError, ValueError):
        cpu_temperature_c = None

    return DeviceStatus(uptime=uptime, cpu_temperature_c=cpu_temperature_c)


# ---------------------------------------------------------------------------
# Canais de vídeo (nomes reais das câmeras)
# ---------------------------------------------------------------------------


@dataclass
class VideoInputChannel:
    channel_number: int
    name: str
    video_ok: bool


async def list_video_input_channels(dvr: DVR) -> list[VideoInputChannel]:
    """Consulta /ISAPI/System/Video/inputs/channels e retorna canais com nome real.

    Usado pelo seletor dinâmico de canais na busca de gravações, para
    exibir "Canal X - Nome da Câmera" em vez de pedir o número manualmente.
    """
    channels: list[VideoInputChannel] = []

    try:
        response = await _isapi_request(dvr, "GET", "/ISAPI/System/Video/inputs/channels")
        response.raise_for_status()
        root = _parse_isapi_xml(response)
    except (httpx.HTTPError, ET.ParseError) as exc:
        logger.error("Falha ao consultar canais de vídeo do DVR %s: %s", dvr.nome, exc)
        return channels

    for channel_el in _find_elements_by_tag(root, "videoinputchannel"):
        data = _xml_to_dict(channel_el)

        try:
            channel_number = int(data.get("id") or data.get("inputPort") or 0)
        except (TypeError, ValueError):
            continue
        if not channel_number:
            continue

        name = data.get("name") or f"Canal {channel_number}"
        video_status = (data.get("videoInputStatus") or data.get("resDesc") or "").strip().lower()
        video_ok = video_status not in {"novideo", "no_video", "videosignallost", "abnormal"}

        channels.append(
            VideoInputChannel(channel_number=channel_number, name=name, video_ok=video_ok)
        )

    channels.sort(key=lambda c: c.channel_number)
    return channels


# ---------------------------------------------------------------------------
# Gravações
# ---------------------------------------------------------------------------


@dataclass
class RecordingMatch:
    channel_number: int
    start_time: datetime
    end_time: datetime
    playback_uri: str
    size_bytes: Optional[int] = None


async def search_recordings(
    dvr: DVR, channel_number: int, start: datetime, end: datetime
) -> list[RecordingMatch]:
    """Busca trechos gravados via POST /ISAPI/ContentMgmt/search (CMSearchDescription).

    `trackID` segue o padrão Hikvision `(canal * 100) + 1` (canal 1 = 101,
    canal 7 = 701, ...). `searchID` precisa ser um UUID — confirmado contra
    DVR real: um ID arbitrário (ex.: "701-1754649091") faz o dispositivo
    responder HTTP 400 "Invalid XML Content"/`badXmlContent` e a busca
    parece simplesmente "não encontrar nada", quando na verdade o request
    inteiro estava sendo rejeitado antes de qualquer busca acontecer.
    """
    track_id = channel_number * 100 + 1
    search_id = str(uuid.uuid4())
    body = f"""<?xml version="1.0" encoding="UTF-8"?>
<CMSearchDescription>
  <searchID>{search_id}</searchID>
  <trackList>
    <trackID>{track_id}</trackID>
  </trackList>
  <timeSpanList>
    <timeSpan>
      <startTime>{_iso(start)}</startTime>
      <endTime>{_iso(end)}</endTime>
    </timeSpan>
  </timeSpanList>
  <maxResults>40</maxResults>
  <searchResultPostion>0</searchResultPostion>
  <metadataList>
    <metadataDescriptor>//recordType.meta.std-cgi.com</metadataDescriptor>
  </metadataList>
</CMSearchDescription>"""

    logger.debug("DVR %s: payload de busca (canal %s):\n%s", dvr.nome, channel_number, body)

    matches: list[RecordingMatch] = []
    try:
        response = await _isapi_request(
            dvr, "POST", "/ISAPI/ContentMgmt/search",
            content=body, headers={"Content-Type": "application/xml"},
        )
        response_text = _decode_isapi_body(response.content)
        # print() literal (não logging) para aparecer sempre no `docker
        # compose logs`, independente de LOG_LEVEL — pedido explicitamente
        # para debug imediato da busca de gravações.
        print(
            f"[DEBUG busca gravações] DVR={dvr.nome} canal={channel_number} "
            f"HTTP={response.status_code}\n{response_text}",
            flush=True,
        )
        logger.debug(
            "DVR %s: resposta da busca (canal %s, HTTP %s):\n%s",
            dvr.nome, channel_number, response.status_code, response_text,
        )
        if response.status_code >= 400:
            logger.error(
                "DVR %s: busca de gravações (canal %s) rejeitada com HTTP %s: %s",
                dvr.nome, channel_number, response.status_code, response_text[:300],
            )
        response.raise_for_status()
        root = _parse_isapi_xml(response)
    except (httpx.HTTPError, ET.ParseError) as exc:
        logger.error(
            "Falha ao buscar gravações do DVR %s canal %s: %s", dvr.nome, channel_number, exc
        )
        return matches

    for match_item in _find_elements_by_tag(root, "searchmatchitem"):
        data = _xml_to_dict(match_item)
        time_span = data.get("timeSpan", {})
        media_segment = data.get("mediaSegmentDescriptor", {})

        start_time = _parse_isapi_datetime(time_span.get("startTime", ""))
        end_time = _parse_isapi_datetime(time_span.get("endTime", ""))
        if start_time is None or end_time is None:
            continue

        playback_uri = media_segment.get("playbackURI", "")
        if not playback_uri:
            continue

        size_raw = media_segment.get("contentSize") or data.get("size")
        if not size_raw:
            # Alguns firmwares (confirmado em campo) não trazem <contentSize>
            # nem <size> — o tamanho vem só como query param na própria
            # playbackURI (ex.: "...&size=1063059716").
            size_raw = parse_qs(urlparse(playback_uri).query).get("size", [None])[0]
        try:
            size_bytes = int(size_raw) if size_raw else None
        except ValueError:
            size_bytes = None

        matches.append(
            RecordingMatch(
                channel_number=channel_number,
                start_time=start_time,
                end_time=end_time,
                playback_uri=playback_uri,
                size_bytes=size_bytes,
            )
        )

    logger.info(
        "DVR %s: busca de gravações (canal %s, %s a %s) encontrou %d segmento(s)",
        dvr.nome, channel_number, _iso(start), _iso(end), len(matches),
    )
    return matches


async def check_recordings(dvr: DVR, channel_number: int) -> bool:
    """Verifica se existe gravação no canal na janela recente (default últimos 60 min)."""
    end_time = datetime.utcnow()
    start_time = end_time - timedelta(minutes=settings.RECORDING_CHECK_WINDOW_MINUTES)

    results = await search_recordings(dvr, channel_number, start_time, end_time)
    return len(results) > 0


async def stream_download_video(dvr: DVR, playback_uri: str) -> AsyncIterator[bytes]:
    """Faz o proxy streaming (`client.stream`, o equivalente async ao
    `stream=True` do `requests`) de um trecho gravado do DVR (download via
    ISAPI). Aplica a mesma resolução de porta candidata e fallback
    Digest -> Basic auth de `_isapi_request`, adaptada para o modo de
    streaming (mantém o `async with client.stream(...)` aberto durante
    toda a iteração, sem baixar o arquivo inteiro na memória antes).

    Robustez contra o DVR embarcado (frequentemente instável em conexões
    longas): qualquer erro HTTP (ex.: HTTP 400/403/500 — playbackURI
    expirado/inválido) ou timeout de leitura numa combinação porta/auth
    cai para a próxima candidata em vez de deixar a exceção "vazar" sem
    tratamento no meio do generator. Isso importa especialmente aqui
    porque o ASGI já envia o status 200 e os headers da resposta antes do
    primeiro chunk (`StreamingResponse` do Starlette) — uma exceção não
    tratada depois disso não vira um HTTP de erro, ela só derruba a
    conexão de forma abrupta, e o `<video>` do navegador reporta isso como
    erro de rede/decodificação (sintoma reportado: reprodução interrompida
    "conexão com o DVR"). Ao capturar mais cenários de falha aqui, o
    fallback de porta/autenticação já existente consegue de fato recuperar
    desses casos antes de qualquer byte ser entregue ao navegador.
    """
    path = "/ISAPI/ContentMgmt/download"
    body = f"""<?xml version="1.0" encoding="UTF-8"?>
<downloadRequest>
  <playbackURI>{escape(playback_uri)}</playbackURI>
</downloadRequest>"""

    timeout = httpx.Timeout(settings.ISAPI_TIMEOUT_SECONDS, read=None)
    last_exc: Optional[Exception] = None
    last_unauthorized: Optional[httpx.Response] = None
    last_status_error: Optional[httpx.HTTPStatusError] = None

    for port in _candidate_ports(dvr):
        url = f"{_base_url(dvr, port)}{path}"
        try:
            async with httpx.AsyncClient(timeout=timeout, verify=False) as client:
                for auth in (
                    httpx.DigestAuth(dvr.usuario, dvr.senha),
                    httpx.BasicAuth(dvr.usuario, dvr.senha),
                ):
                    async with client.stream(
                        "POST", url, content=body, auth=auth, headers={"Content-Type": "application/xml"}
                    ) as response:
                        if response.status_code == 401:
                            last_unauthorized = response
                            continue
                        try:
                            response.raise_for_status()
                        except httpx.HTTPStatusError as exc:
                            last_status_error = exc
                            logger.warning(
                                "DVR %s: porta %s respondeu HTTP %s ao pedir download (playbackURI pode "
                                "estar expirado/inválido) — tentando próxima combinação porta/autenticação",
                                dvr.nome, port, response.status_code,
                            )
                            continue
                        if port != dvr.porta:
                            logger.info(
                                "DVR %s: download servido pela porta %s (cadastrada: %s)",
                                dvr.nome, port, dvr.porta,
                            )
                        try:
                            async for chunk in response.aiter_bytes(chunk_size=64 * 1024):
                                yield chunk
                        except (httpx.ReadError, httpx.RemoteProtocolError, httpx.StreamError) as exc:
                            # Já começamos a entregar bytes pro navegador (o
                            # 200 e os headers já foram enviados) — não dá
                            # mais pra cair para outra porta/auth nesse
                            # ponto, então só loga com clareza em vez de
                            # deixar um traceback cru derrubar a conexão.
                            logger.error(
                                "DVR %s: conexão caiu no meio do streaming (porta %s): %s — o navegador vai "
                                "ver o vídeo cortado; não há como retomar sem reiniciar a reprodução.",
                                dvr.nome, port, exc,
                            )
                        return
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout) as exc:
            last_exc = exc
            if port != dvr.porta:
                logger.warning(
                    "DVR %s: falha ao conectar/receber resposta na porta %s (%s) para download, "
                    "tentando próxima porta",
                    dvr.nome, port, exc,
                )
            continue

    if last_unauthorized is not None:
        last_unauthorized.raise_for_status()
    if last_status_error is not None:
        raise last_status_error
    if last_exc:
        raise last_exc
    raise httpx.ConnectError(f"Não foi possível conectar ao DVR {dvr.nome} em nenhuma porta candidata")


# ---------------------------------------------------------------------------
# Recorte exato de trecho (ffmpeg)
# ---------------------------------------------------------------------------
#
# `prepare_exact_cut` roda o pipeline inteiro (download de cada segmento do
# DVR + corte via ffmpeg + concatenação) e só RETORNA quando o arquivo final
# já está pronto em disco — de propósito, ela não é um generator/streaming.
#
# Motivo: o ASGI (Starlette/Uvicorn) manda o status HTTP e os headers da
# resposta assim que um `StreamingResponse` começa a ser iterada, ANTES do
# primeiro chunk do body_iterator. Se essa preparação (que pode levar
# minutos — download de vários MB/GB do DVR + reencode) fosse feita dentro
# do próprio generator que alimenta o `StreamingResponse` (como era antes),
# o navegador já teria recebido um 200 OK e ficaria com o download "preso"
# em 0 bytes por todo esse tempo; e se algo desse errado no meio (DVR caiu,
# ffmpeg não achou o binário, corte inválido), a exceção não vira mais um
# HTTP de erro pro cliente — só derruba a conexão sem explicação nenhuma
# (o comportamento "engole o erro" relatado).
#
# Preparando tudo ANTES de construir o `StreamingResponse`, uma falha aqui é
# só uma exception normal numa função async comum: o endpoint (recordings.py)
# captura e devolve um HTTPException de verdade (502/500) com o motivo. Só
# depois que o arquivo final existe é que abrimos o StreamingResponse — que
# aí sim entrega o primeiro byte quase instantaneamente (leitura de arquivo
# local), sem risco de "0 bytes" indefinido.

FFMPEG_BIN = shutil.which("ffmpeg")
FFPROBE_BIN = shutil.which("ffprobe")


async def _download_to_file(
    dvr: DVR, playback_uri: str, dest_path: str, *, timeout_seconds: float
) -> int:
    """Baixa um segmento de gravação (download ISAPI) para um arquivo local.

    Necessário porque o ffmpeg precisa de acesso aleatório (seek) ao
    arquivo para cortar com precisão — não dá para cortar direto do fluxo
    contínuo que `stream_download_video` entrega.

    `stream_download_video` não tem timeout de leitura entre chunks (de
    propósito — não queremos cortar um streaming ao vivo só porque o DVR
    demorou um pouco). Aqui é diferente: estamos materializando um arquivo
    e o usuário está esperando uma resposta, então limitamos o tempo total
    (`timeout_seconds`, proporcional à duração pedida) para falhar de forma
    clara em vez de ficar pendurado indefinidamente se o DVR travar no meio
    do envio.
    """
    written = 0
    started = time.monotonic()

    async def _do_download() -> None:
        nonlocal written
        with open(dest_path, "wb") as f:
            async for chunk in stream_download_video(dvr, playback_uri):
                f.write(chunk)
                written += len(chunk)

    try:
        await asyncio.wait_for(_do_download(), timeout=timeout_seconds)
    except asyncio.TimeoutError as exc:
        raise RuntimeError(
            f"download do segmento travou (sem concluir após {timeout_seconds:.0f}s; "
            f"{written} bytes recebidos até então)"
        ) from exc

    elapsed = time.monotonic() - started
    logger.info(
        "DVR %s: segmento baixado (%d bytes em %.1fs) -> %s", dvr.nome, written, elapsed, dest_path
    )
    if written == 0:
        raise RuntimeError("DVR retornou um segmento vazio (0 bytes) para este playbackURI")
    return written


async def _run_ffmpeg(args: list[str], *, timeout_seconds: float, label: str) -> None:
    """Roda o ffmpeg como subprocesso assíncrono (`asyncio.create_subprocess_exec`,
    não bloqueia o event loop) com timeout e log detalhado do comando e do
    stderr em caso de falha — exatamente o rastreio pedido para depurar
    onde o ffmpeg está falhando."""
    logger.info("ffmpeg (%s): %s %s", label, FFMPEG_BIN, " ".join(args))
    started = time.monotonic()
    proc = await asyncio.create_subprocess_exec(
        FFMPEG_BIN, *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_seconds)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise RuntimeError(
            f"ffmpeg ({label}) não terminou em {timeout_seconds:.0f}s e foi encerrado à força"
        )

    elapsed = time.monotonic() - started
    if proc.returncode != 0:
        stderr_tail = stderr.decode(errors="ignore")[-2000:]
        logger.error(
            "ffmpeg (%s) falhou (código %s, %.1fs):\n%s", label, proc.returncode, elapsed, stderr_tail
        )
        raise RuntimeError(f"ffmpeg ({label}) falhou (código {proc.returncode}): {stderr_tail[-500:]}")
    logger.info("ffmpeg (%s) concluído em %.1fs", label, elapsed)


async def prepare_exact_cut(
    dvr: DVR, matches: list[RecordingMatch], start: datetime, end: datetime
) -> tuple[str, str]:
    """Gera um único MP4 que corresponde exatamente ao intervalo [start, end]
    pedido pelo usuário no recorte de trecho, e retorna `(final_path,
    workdir)` — o chamador é responsável por servir `final_path` e por
    limpar `workdir` depois (ver `stream_local_file`).

    O DVR só entrega gravações em segmentos inteiros (um `playbackURI` por
    segmento, via `search_recordings`), cujos limites raramente coincidem
    com o intervalo exato pedido pelo usuário — servir esses segmentos
    inteiros direto (como o fluxo antigo fazia, chamando `/download` uma
    vez por segmento) produz um resultado mais longo que o solicitado (e,
    se o corte cai no meio de um segmento só, um arquivo cujo início/fim
    não bate com o pedido).

    Aqui: baixa cada segmento que intersecta [start, end] para um arquivo
    temporário local, corta cada um exatamente na interseção com ffmpeg e
    concatena os pedaços num único arquivo final.

    `-ss` (offset) ANTES de `-i`, combinado com re-encode (em vez de
    `-c copy`), faz o ffmpeg buscar rápido até o keyframe anterior e então
    decodificar quadro a quadro até o offset exato — corte no frame exato,
    não só no keyframe mais próximo (que é o que `-c copy` faria).

    Levanta `RuntimeError` (com mensagem já formatada pra virar o `detail`
    de um HTTPException) em qualquer etapa que falhar — ffmpeg ausente do
    container, download travado/vazio, ou o próprio ffmpeg retornando erro.
    """
    if FFMPEG_BIN is None:
        raise RuntimeError(
            "ffmpeg não está instalado/disponível no PATH do container da API — rebuild a imagem "
            "Docker (docker compose up --build) para que a instalação do backend/Dockerfile tenha efeito."
        )

    start = _to_naive_utc(start)
    end = _to_naive_utc(end)
    ordered = sorted(matches, key=lambda m: m.start_time)
    logger.info(
        "DVR %s: iniciando corte exato %s a %s (%d segmento(s) candidato(s) da busca)",
        dvr.nome, _iso(start), _iso(end), len(ordered),
    )

    workdir = tempfile.mkdtemp(prefix="dvrcut_")
    try:
        trimmed_paths: list[str] = []
        for index, match in enumerate(ordered):
            seg_start = max(start, match.start_time)
            seg_end = min(end, match.end_time)
            duration = (seg_end - seg_start).total_seconds()
            if duration <= 0:
                continue

            logger.info(
                "DVR %s: segmento %d/%d — gravação %s a %s, interseção com o corte %s a %s (%.1fs)",
                dvr.nome, index + 1, len(ordered), match.start_time, match.end_time,
                seg_start, seg_end, duration,
            )

            raw_path = os.path.join(workdir, f"raw{index}.mp4")
            # Timeout generoso e proporcional ao tamanho do trecho pedido —
            # um segmento de alguns minutos não deveria levar mais que
            # alguns minutos pra baixar mesmo num DVR lento; além disso é
            # sinal de algo travado de verdade.
            download_timeout = max(90.0, duration * 5)
            await _download_to_file(dvr, match.playback_uri, raw_path, timeout_seconds=download_timeout)

            offset = max(0.0, (seg_start - match.start_time).total_seconds())
            out_path = os.path.join(workdir, f"cut{index}.mp4")
            try:
                await _run_ffmpeg(
                    [
                        "-y",
                        "-ss", f"{offset:.3f}",
                        "-i", raw_path,
                        "-t", f"{duration:.3f}",
                        "-c:v", "libx264",
                        "-preset", "veryfast",
                        "-c:a", "aac",
                        "-movflags", "+faststart",
                        out_path,
                    ],
                    timeout_seconds=max(90.0, duration * 6),
                    label=f"corte segmento {index + 1}/{len(ordered)}",
                )
            finally:
                os.remove(raw_path)
            trimmed_paths.append(out_path)

        if not trimmed_paths:
            raise RuntimeError(
                "a busca encontrou gravação(ões) nesse canal, mas nenhuma com sobreposição real ao "
                "intervalo exato pedido"
            )

        if len(trimmed_paths) == 1:
            final_path = trimmed_paths[0]
        else:
            concat_list_path = os.path.join(workdir, "concat.txt")
            with open(concat_list_path, "w") as f:
                for p in trimmed_paths:
                    f.write(f"file '{p}'\n")
            final_path = os.path.join(workdir, "final.mp4")
            await _run_ffmpeg(
                [
                    "-y", "-f", "concat", "-safe", "0", "-i", concat_list_path,
                    "-c", "copy", "-movflags", "+faststart", final_path,
                ],
                timeout_seconds=90.0,
                label="concatenação final",
            )

        final_size = os.path.getsize(final_path)
        logger.info("DVR %s: corte exato pronto (%d bytes) -> %s", dvr.nome, final_size, final_path)
        return final_path, workdir
    except Exception:
        shutil.rmtree(workdir, ignore_errors=True)
        raise


async def stream_local_file(path: str, workdir: str) -> AsyncIterator[bytes]:
    """Serve em streaming um arquivo já pronto em disco (gerado por
    `prepare_exact_cut`) e limpa o diretório temporário ao final —
    sucesso, erro no meio da leitura ou desconexão do cliente."""
    try:
        with open(path, "rb") as f:
            while True:
                chunk = f.read(64 * 1024)
                if not chunk:
                    break
                yield chunk
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Streaming 100% via pipe (zero disco) pra playback e download completo
# ---------------------------------------------------------------------------
#
# Achado testando contra um DVR real da frota (ver changelog): o que o
# `/ISAPI/ContentMgmt/download` entrega NÃO é MP4/ISO-BMFF — os primeiros
# bytes são um cabeçalho proprietário Hikvision (`IMKH`) seguido de um
# `pack_start_code` (`0x000001BA`) de MPEG-PS (Program Stream), formato
# desenhado pra ser lido sequencialmente (é o que DVD/broadcast sempre
# usaram) — diferente de MP4/ISO-BMFF, não depende de "achar" uma tabela
# de amostras (moov) em nenhum ponto fixo do arquivo. Testado diretamente
# (`cat segmento.mp4 | ffmpeg -i pipe:0 ...`): o ffmpeg demuxa esse
# formato perfeitamente bem a partir de um pipe não-seekável. Isso muda a
# arquitetura: dá pra alimentar o ffmpeg em tempo real com os bytes do
# DVR (via `stream_download_video`, que já resolve autenticação
# Digest/Basic, o corpo XML do POST e o fallback de porta — nada disso o
# `ffmpeg -i` sozinho conseguiria fazer contra essa ISAPI) SEM nunca
# gravar o segmento inteiro em disco.
#
# Continua havendo dois problemas de compatibilidade de codec — que não
# têm nada a ver com o container e não desaparecem só por streamar direto:
# 1. Vídeo: testado em campo — apesar de "H.264 quase universal" ser a
#    suposição mais comum sobre Hikvision, canais reais da frota gravam em
#    H.265/HEVC, que não tem decodificador nativo em `<video>` no Chrome,
#    Firefox nem Edge (só Safari/macOS). Varia por modelo/canal, então
#    detectamos o codec de verdade (via uma AMOSTRA pequena, não o
#    segmento inteiro — ver `_probe_codec_from_dvr`) e só copiamos direto
#    quando já é H.264.
# 2. Áudio: G.711 (comum em CFTV) não tem decodificador nativo em
#    navegador nenhum dentro de MP4 — sempre convertido pra AAC.
#
# Único movflags possível aqui é o fragmentado (`frag_keyframe+empty_moov`):
# `+faststart` tradicional exige VOLTAR e reescrever o início do arquivo de
# SAÍDA depois de escrever tudo — precisa de saída seekável (um arquivo),
# que não temos mais (é um pipe pro navegador). Fragmentado não tem esse
# problema (escreve fragmentos "moof+mdat" auto-contidos em sequência) e é
# igualmente compatível com qualquer player/`<video>` moderno.

_WEB_PIPE_MOVFLAGS = "frag_keyframe+empty_moov+default_base_moof"

# Teto de tempo de vida de UM processo de streaming, não importa o motivo
# (rede lenta, gravação de horas, cliente que sumiu sem fechar a conexão
# de forma limpa). Existe porque, em teste ao vivo contra a frota real,
# encontramos um `ffmpeg` órfão rodando havia mais de 10 minutos sem
# ninguém do lado do Python mais segurando uma referência a ele — a
# limpeza via encerramento do generator (`GeneratorExit`/cancelamento) é a
# defesa principal e já é suficiente na maioria dos casos, mas depender só
# dela não é seguro o bastante: uma conexão que fica "pendurada" sem um
# FIN/RST chegar ao servidor (cliente dormiu, NAT/firewall no meio
# derrubou silenciosamente) não necessariamente aciona esse caminho de
# limpeza. Este watchdog garante que, aconteça o que acontecer, o processo
# morre sozinho depois de `_MAX_STREAM_SECONDS`.
_MAX_STREAM_SECONDS = 1800.0

# Quantos bytes baixar só pra detectar o codec (não precisa do segmento
# inteiro — os primeiros pacotes já bastam pro ffprobe reconhecer o
# stream). Fica bem abaixo de qualquer segmento real, então o footprint em
# disco/memória dessa etapa é desprezível mesmo pra gravações de 900MB+.
_CODEC_PROBE_BYTES = 2_000_000


async def _feed_ffmpeg_stdin(dvr: DVR, playback_uri: str, stdin: asyncio.StreamWriter) -> None:
    """Alimenta o stdin do ffmpeg com os bytes do DVR em tempo real, sem
    escrever nada em disco. Roda como task separada, concorrente com quem
    lê o stdout/stderr do mesmo processo — necessário pra não travar: os
    pipes de um subprocess têm buffer de SO limitado (tipicamente 64KB),
    então escrever tudo de uma vez antes de começar a ler a saída
    causaria deadlock assim que esse buffer enchesse."""
    try:
        async for chunk in stream_download_video(dvr, playback_uri):
            stdin.write(chunk)
            await stdin.drain()
    except (BrokenPipeError, ConnectionResetError):
        # ffmpeg já tinha o que precisava e fechou o stdin antes de
        # consumir tudo (comum quando só uma amostra é pedida, ou quando o
        # processo é encerrado pelo watchdog/desconexão) — não é erro.
        pass
    except httpx.HTTPError as exc:
        logger.warning("DVR %s: download interrompido ao alimentar o ffmpeg: %s", dvr.nome, exc)
    finally:
        if not stdin.is_closing():
            try:
                stdin.close()
            except Exception:
                pass


async def probe_playback_codec(dvr: DVR, playback_uri: str) -> Optional[str]:
    """Detecta o codec de vídeo (`h264`, `hevc`, etc.) lendo só os
    primeiros `_CODEC_PROBE_BYTES` do stream do DVR — mantidos em memória
    (alguns MB, sem gravar nada em disco), nunca o segmento inteiro.
    Retorna `None` se o ffprobe não estiver disponível ou não conseguir
    determinar; nesse caso o chamador deve assumir o pior caso e
    recodificar, em vez de arriscar servir um codec incompatível com
    `-c:v copy`.

    Chamada pelo endpoint ANTES de abrir o `StreamingResponse` — de
    propósito uma função "reta" (sem generator/task em segundo plano por
    baixo), então uma falha de comunicação com o DVR aqui propaga como
    `httpx.HTTPError` normal, que o endpoint converte num HTTP 502 de
    verdade. Isso cobre a causa mais comum de falha (DVR indisponível)
    antes de qualquer byte ser enviado ao navegador; ver `stream_video_pipe`
    para o motivo de por que o mesmo não é possível pro download completo
    (que despeja o segmento inteiro, não cabe manter em memória).

    O DVR não suporta retomar de onde parou (sem Range) — por isso o
    download é reiniciado do zero em `stream_video_pipe` logo depois dessa
    amostra, em vez de reaproveitar essa conexão truncada.
    """
    if FFPROBE_BIN is None:
        return None

    sample = bytearray()
    async for chunk in stream_download_video(dvr, playback_uri):
        sample.extend(chunk)
        if len(sample) >= _CODEC_PROBE_BYTES:
            break
    if not sample:
        return None

    proc = await asyncio.create_subprocess_exec(
        FFPROBE_BIN,
        "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=codec_name",
        "-of", "csv=p=0",
        "-i", "pipe:0",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(input=bytes(sample)), timeout=20.0)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return None

    if proc.returncode != 0:
        return None
    return stdout.decode(errors="ignore").strip() or None


async def stream_video_pipe(
    dvr: DVR, playback_uri: str, source_codec: Optional[str], request: Optional[Request] = None
) -> AsyncIterator[bytes]:
    """Streaming 100% via pipe (zero footprint em disco), usado tanto pelo
    player ao vivo quanto pelo download completo — hoje o resultado é o
    mesmo MP4 fragmentado nos dois casos (ver nota grande acima sobre por
    que `+faststart` tradicional não é possível aqui); a diferença entre
    "reproduzir" e "baixar" fica só no header `Content-Disposition`, que o
    endpoint (não esta função) decide.

    `source_codec` já vem pronto (detectado pelo chamador via
    `probe_playback_codec` ANTES de abrir o `StreamingResponse` — ver nota
    lá pro motivo) — esta função só baixa o segmento completo do zero (o
    DVR não suporta Range, então não dá pra continuar de onde a amostra
    do probe parou) e alimenta o ffmpeg via stdin em paralelo a ler o
    stdout: cada chunk processado já sai pro chamador, sem esperar o
    processo inteiro terminar nem escrever o segmento completo em disco.

    Proteção de recursos, em camadas (a primeira já era suficiente na
    prática, mas a segunda existe porque encontramos um processo órfão
    testando contra hardware real — ver `_MAX_STREAM_SECONDS`):
    - Encerramento do generator (desconexão detectada pelo Starlette) já
      mata o processo no `finally`.
    - `request.is_disconnected()` checado ativamente a cada iteração,
      quando o chamador passa a `Request` do FastAPI.
    - Watchdog de tempo total (`_MAX_STREAM_SECONDS`): mata o processo de
      qualquer forma depois desse teto, não importa o motivo.
    """
    if FFMPEG_BIN is None:
        raise RuntimeError(
            "ffmpeg não está instalado/disponível no PATH do container da API — rebuild a imagem "
            "Docker (docker compose up --build) para que a instalação do backend/Dockerfile tenha efeito."
        )

    video_codec_args = (
        ["-c:v", "copy"] if source_codec == "h264"
        else ["-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency"]
    )
    logger.info(
        "DVR %s: codec de vídeo de origem = %s -> %s (streaming via pipe, zero disco)",
        dvr.nome, source_codec or "desconhecido",
        "cópia direta" if source_codec == "h264" else "recodificando para H.264",
    )

    args = [
        "-y", "-i", "pipe:0",
        *video_codec_args, "-c:a", "aac",
        "-movflags", _WEB_PIPE_MOVFLAGS,
        "-f", "mp4", "pipe:1",
    ]
    logger.info("ffmpeg (pipe) DVR %s: %s %s", dvr.nome, FFMPEG_BIN, " ".join(args))

    proc = await asyncio.create_subprocess_exec(
        FFMPEG_BIN, *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    feeder_task = asyncio.create_task(_feed_ffmpeg_stdin(dvr, playback_uri, proc.stdin))

    async def _drain_stderr() -> bytes:
        return await proc.stderr.read()

    stderr_task = asyncio.create_task(_drain_stderr())

    started = time.monotonic()
    stop_reason: Optional[str] = None
    try:
        while True:
            if time.monotonic() - started > _MAX_STREAM_SECONDS:
                stop_reason = f"watchdog de {_MAX_STREAM_SECONDS:.0f}s atingido"
                break
            if request is not None and await request.is_disconnected():
                stop_reason = "cliente desconectou (is_disconnected)"
                break
            try:
                chunk = await asyncio.wait_for(proc.stdout.read(64 * 1024), timeout=10.0)
            except asyncio.TimeoutError:
                # Só um jeito de não ficar preso indefinidamente num
                # read() parado — volta pro topo do loop pra reavaliar o
                # watchdog e a desconexão mesmo sem novos bytes do ffmpeg.
                if proc.returncode is not None:
                    break
                continue
            if not chunk:
                break
            yield chunk

        if stop_reason:
            logger.info("DVR %s: streaming via pipe encerrado (%s)", dvr.nome, stop_reason)
        elif proc.returncode not in (0, None):
            stderr_data = await stderr_task
            logger.error(
                "DVR %s: ffmpeg (pipe) terminou com código %s:\n%s",
                dvr.nome, proc.returncode, stderr_data.decode(errors="ignore")[-2000:],
            )
    finally:
        if proc.returncode is None:
            proc.kill()
        await proc.wait()
        feeder_task.cancel()
        stderr_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await feeder_task
        with contextlib.suppress(asyncio.CancelledError):
            await stderr_task


# ---------------------------------------------------------------------------
# Transmissão ao vivo (grade de mosaico) — RTSP direto, sem download ISAPI
# ---------------------------------------------------------------------------
#
# Diferente de playback/download (que passam pelo endpoint HTTP proprietário
# `/ISAPI/ContentMgmt/download`, sem suporte nativo do ffmpeg — daí a ponte
# `_feed_ffmpeg_stdin` acima), o vídeo AO VIVO do DVR é servido via RTSP
# padrão (`rtsp://.../Streaming/Channels/<trackID>`), que o ffmpeg já sabe
# consumir sozinho (incluindo autenticação). Isso simplifica bastante o
# pipeline: sem stdin feeder, o ffmpeg conecta direto no DVR e só passamos
# adiante o que sai do stdout — zero disco, do mesmo jeito, só que com um
# processo a menos por stream.
#
# `trackID` segue a mesma convenção já usada por `search_recordings`
# (`canal * 100 + 1`), com `+ 2` para o sub-stream (`_rtsp_track_id`) — é
# esse sub-stream, de resolução/bitrate bem menores, que a grade de
# mosaico ao vivo usa por padrão: com várias câmeras simultâneas na tela
# (principalmente no modo 4x4), decodificar/transportar o stream principal
# de cada uma saturaria banda e CPU rapidamente.

RTSP_MAIN_STREAM_SUFFIX = 1
RTSP_SUB_STREAM_SUFFIX = 2


def _rtsp_track_id(channel_number: int, substream: bool) -> int:
    return channel_number * 100 + (RTSP_SUB_STREAM_SUFFIX if substream else RTSP_MAIN_STREAM_SUFFIX)


def _rtsp_url(dvr: DVR, channel_number: int, substream: bool) -> str:
    """Monta a URL RTSP do canal ao vivo. Usuário/senha vão url-encoded
    (`quote`, sem caracteres "seguros") porque senhas cadastradas podem
    conter `@`, `:`, `/` — sem escapar, esses caracteres quebrariam o
    parsing da URL (ex.: um `@` na senha seria confundido com o separador
    userinfo/host)."""
    track_id = _rtsp_track_id(channel_number, substream)
    user = quote(dvr.usuario, safe="")
    password = quote(dvr.senha, safe="")
    return f"rtsp://{user}:{password}@{dvr.ip_address}:{dvr.porta_rtsp}/Streaming/Channels/{track_id}"


# userinfo de qualquer URL rtsp/http: guloso até o ÚLTIMO "@" antes da barra ou
# do espaço, para uma senha com "@" sem escapar ("p@ss") não vazar o pedaço depois
# do primeiro "@". Sem atravessar espaço: duas URLs na mesma linha não se fundem.
_URL_USERINFO_RE = re.compile(r"(?i)\b(rtsps?|https?)://[^\s/]*@")


def dvr_secrets(dvr: DVR) -> tuple[str, ...]:
    """Senha do DVR como pode aparecer num log: pura e url-encoded (como vai na URL)."""
    senha = dvr.senha or ""
    return tuple({v for v in (senha, quote(senha, safe=""), quote(senha)) if len(v) >= 3})


def _redact_rtsp_url(text: str, secrets: tuple = ()) -> str:
    """Remove credenciais antes de logar ou devolver um erro: o userinfo de URLs
    rtsp/http e, se passados, os segredos conhecidos em qualquer lugar do texto
    (o ffmpeg às vezes repete a URL decodificada, ou só a senha)."""
    text = _URL_USERINFO_RE.sub(lambda m: f"{m.group(1)}://***:***@", text)
    for secret in sorted(secrets, key=len, reverse=True):
        if secret:
            text = text.replace(secret, "***")
    return text


_LIVE_PROBE_TIMEOUT_SECONDS = 10.0

# Combinação padrão de baixa latência para RTSP no ffmpeg (usada em
# `stream_live_pipe`, não no probe): `nobuffer`/`low_delay` desligam o
# enfileiramento interno que o ffmpeg normalmente usa pra suavizar jitter
# de rede — bom para VOD, ruim para "ao vivo" (adiciona atraso fixo antes
# de qualquer frame sair). `probesize 32` + `analyzeduration 0` cortam o
# tempo que o ffmpeg gasta "olhando" o stream antes de começar a
# remuxar — seguro aqui porque o codec real já foi confirmado por
# `probe_live_codec` alguns instantes antes (não estamos adivinhando
# `-c:v`, só describemos o SPS/PPS já esperado). `max_delay 0` evita que o
# demuxer RTSP reordene/atrase pacotes tentando compensar jitter.
# Contrapartida: numa rede muito instável isso pode gerar mais artefatos
# visuais (menos tolerância a pacotes fora de ordem) — não medido nesta
# sessão contra a rede real de cada loja, só validado que o streaming
# continua funcionando e que o primeiro byte da resposta chega mais rápido
# (ver notas de validação no commit).
_LIVE_LOW_LATENCY_INPUT_ARGS = [
    "-rtsp_transport", "tcp",
    "-fflags", "nobuffer",
    "-flags", "low_delay",
    "-probesize", "32",
    "-analyzeduration", "0",
    "-max_delay", "0",
]


async def probe_live_codec(dvr: DVR, channel_number: int, substream: bool) -> Optional[str]:
    """Sonda o RTSP ao vivo via ffprobe: detecta o codec de vídeo real
    (mesma lógica de `probe_playback_codec` — `h264` -> `-c:v copy`,
    qualquer outro -> recodifica) e, tão importante quanto isso, confirma
    ANTES de abrir o `StreamingResponse` que o canal está alcançável.

    Isso importa mais aqui do que no playback: lá existe fallback
    automático de porta/autenticação (`_candidate_ports`/Digest->Basic) se
    a primeira tentativa falhar; aqui não — RTSP fala só na porta
    cadastrada (`settings.RTSP_PORT`), então se o canal não responder o
    único jeito de saber é tentando, e é exatamente isso que evita a
    grade de mosaico ficar com uma tile presa em "carregando" para sempre
    (o mesmo problema de "0 bytes pendurado" que motivou o probe do
    playback, ver a nota grande lá).

    Ausência de ffprobe no container não é erro (mesma convenção do probe
    de playback): retorna `None`, e o chamador assume o pior caso
    (recodifica) em vez de arriscar `-c:v copy` num codec não confirmado.
    """
    if FFPROBE_BIN is None:
        return None

    url = _rtsp_url(dvr, channel_number, substream)
    proc = await asyncio.create_subprocess_exec(
        FFPROBE_BIN,
        "-v", "error",
        "-rtsp_transport", "tcp",
        "-select_streams", "v:0",
        "-show_entries", "stream=codec_name",
        "-of", "csv=p=0",
        "-i", url,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(), timeout=_LIVE_PROBE_TIMEOUT_SECONDS
        )
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise RuntimeError(
            f"canal {channel_number} do DVR {dvr.nome}: sem resposta RTSP em "
            f"{_LIVE_PROBE_TIMEOUT_SECONDS:.0f}s (DVR ou câmera pode estar offline)"
        )

    if proc.returncode != 0 or not stdout.strip():
        # `_redact_rtsp_url`: o próprio ffprobe ecoa a URL RTSP completa
        # (usuário/senha em texto plano) nas mensagens de erro dele — sem
        # redigir aqui, a senha do DVR vazaria tanto no corpo do HTTP 502
        # devolvido ao navegador quanto no log do endpoint (`stream.py`,
        # que loga esse `str(exc)` inteiro).
        stderr_tail = _redact_rtsp_url(stderr.decode(errors="ignore").strip(), dvr_secrets(dvr))[-300:]
        raise RuntimeError(
            f"canal {channel_number} do DVR {dvr.nome}: RTSP indisponível"
            + (f" ({stderr_tail})" if stderr_tail else "")
        )
    return stdout.decode(errors="ignore").strip() or None


# Watchdog próprio para o ao vivo (bem maior que `_MAX_STREAM_SECONDS` do
# playback, 30 min): ali o teto existe porque um trecho gravado tem
# duração conhecida e curta; aqui a transmissão é pra durar o tempo
# inteiro que a câmera estiver em tela num monitor de loja — um teto de
# 30 min cortaria a transmissão no meio de um turno normal. 4h ainda
# funciona como rede de segurança contra o mesmo tipo de processo órfão
# encontrado testando `stream_video_pipe` contra hardware real (ver nota
# lá); o frontend também é responsável por encerrar/reconectar tiles que
# saem de tela (troca de aba, grade reconfigurada).
_MAX_LIVE_STREAM_SECONDS = 4 * 3600.0


async def stream_live_pipe(
    dvr: DVR,
    channel_number: int,
    substream: bool,
    source_codec: Optional[str],
    request: Optional[Request] = None,
) -> AsyncIterator[bytes]:
    """Transmissão ao vivo em MP4 fragmentado via pipe (zero disco, mesma
    técnica de `stream_video_pipe` — ver a nota grande acima sobre por que
    só o `movflags` fragmentado funciona numa saída não-seekável), lendo
    RTSP direto do DVR: sem a ponte `_feed_ffmpeg_stdin`, porque o ffmpeg
    já fala RTSP (com autenticação) nativamente.

    Sem áudio (`-an`): o mosaico é uma parede de monitoramento sem som, e
    G.711 (comum em CFTV) exigiria transcodificar áudio à toa em todas as
    câmeras simultâneas — CPU melhor gasta decodificando/copiando vídeo,
    que é o que realmente aparece na tela.
    """
    if FFMPEG_BIN is None:
        raise RuntimeError(
            "ffmpeg não está instalado/disponível no PATH do container da API — rebuild a imagem "
            "Docker (docker compose up --build) para que a instalação do backend/Dockerfile tenha efeito."
        )

    url = _rtsp_url(dvr, channel_number, substream)
    video_codec_args = (
        ["-c:v", "copy"] if source_codec == "h264"
        # `-g`/`-keyint_min`/`-sc_threshold 0`: GOP curto e fixo (~1s a
        # 15fps, típico de sub-stream) força o encoder a fechar um
        # keyframe com frequência: como a saída usa `frag_keyframe`
        # (_WEB_PIPE_MOVFLAGS), cada keyframe é o que dispara um novo
        # fragmento MP4 pro navegador — sem isso o libx264 escolhe o GOP
        # sozinho (por padrão bem maior), e o primeiro fragmento (logo a
        # primeira imagem na tela) demora muito mais para sair. Só se
        # aplica a este branch: no `copy` o GOP já vem pronto do DVR, fora
        # do nosso controle.
        else ["-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency", "-g", "15", "-keyint_min", "15", "-sc_threshold", "0"]
    )
    logger.info(
        "DVR %s canal %s (%s): codec ao vivo = %s -> %s",
        dvr.nome, channel_number, "sub-stream" if substream else "stream principal",
        source_codec or "desconhecido",
        "cópia direta" if source_codec == "h264" else "recodificando para H.264",
    )

    args = [
        *_LIVE_LOW_LATENCY_INPUT_ARGS,
        "-i", url,
        "-an",
        *video_codec_args,
        "-flush_packets", "1",
        "-movflags", _WEB_PIPE_MOVFLAGS,
        "-f", "mp4", "pipe:1",
    ]
    logger.info(
        "ffmpeg (live) DVR %s canal %s: %s %s -i %s -an %s -flush_packets 1 -movflags %s -f mp4 pipe:1",
        dvr.nome, channel_number, FFMPEG_BIN, " ".join(_LIVE_LOW_LATENCY_INPUT_ARGS), _redact_rtsp_url(url),
        " ".join(video_codec_args), _WEB_PIPE_MOVFLAGS,
    )

    proc = await asyncio.create_subprocess_exec(
        FFMPEG_BIN, *args,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    async def _drain_stderr() -> bytes:
        return await proc.stderr.read()

    stderr_task = asyncio.create_task(_drain_stderr())

    started = time.monotonic()
    stop_reason: Optional[str] = None
    try:
        while True:
            if time.monotonic() - started > _MAX_LIVE_STREAM_SECONDS:
                stop_reason = f"watchdog de {_MAX_LIVE_STREAM_SECONDS:.0f}s atingido"
                break
            if request is not None and await request.is_disconnected():
                stop_reason = "cliente desconectou (is_disconnected)"
                break
            try:
                chunk = await asyncio.wait_for(proc.stdout.read(64 * 1024), timeout=10.0)
            except asyncio.TimeoutError:
                if proc.returncode is not None:
                    break
                continue
            if not chunk:
                break
            yield chunk

        if stop_reason:
            logger.info(
                "DVR %s canal %s: streaming ao vivo encerrado (%s)", dvr.nome, channel_number, stop_reason
            )
        elif proc.returncode not in (0, None):
            stderr_data = await stderr_task
            # `_redact_rtsp_url`: mesma razão do probe (ver nota lá) — o
            # próprio ffmpeg ecoa a URL RTSP completa (usuário/senha em
            # texto plano) nas mensagens de erro dele.
            logger.error(
                "DVR %s canal %s: ffmpeg (live) terminou com código %s:\n%s",
                dvr.nome, channel_number, proc.returncode,
                _redact_rtsp_url(stderr_data.decode(errors="ignore"), dvr_secrets(dvr))[-2000:],
            )
    finally:
        if proc.returncode is None:
            proc.kill()
        await proc.wait()
        stderr_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await stderr_task
