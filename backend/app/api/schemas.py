"""Formatos de entrada/saída da API. Senhas: só entrada (write-only), nunca saída."""
from __future__ import annotations

import ipaddress
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


def validar_ip(v: str | None) -> str | None:
    if v is None:
        return v
    v = v.strip()
    try:
        ipaddress.ip_address(v)
    except ValueError:
        raise ValueError("IP inválido") from None
    return v


class Saida(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------- Lojas
class LojaEntrada(BaseModel):
    codigo: str = Field(min_length=1, max_length=10)
    nome: str = Field(min_length=1, max_length=120)
    ativa: bool = True
    pasta_mapas: str | None = Field(default=None, max_length=120)


class LojaSaida(Saida):
    codigo: str
    nome: str
    ativa: bool
    pasta_mapas: str | None = None


# ---------- DVRs
class DVRBase(BaseModel):
    loja_codigo: str
    nome: str = Field(min_length=1, max_length=120)
    localizacao: str | None = Field(default=None, max_length=200)
    ip: str
    porta_http: int = Field(default=80, ge=1, le=65535)
    porta_rtsp: int = Field(default=554, ge=1, le=65535)
    banda_saida_max_mbps: int | None = Field(default=None, ge=1, le=10000)
    ativo: bool = True

    @field_validator("ip")
    @classmethod
    def _ip(cls, v: str) -> str:
        return validar_ip(v)


class DVRCriar(DVRBase):
    monitor_usuario: str = Field(min_length=1, max_length=80)
    monitor_senha: str = Field(min_length=1, max_length=200)
    live_usuario: str | None = Field(default=None, max_length=80)
    live_senha: str | None = Field(default=None, max_length=200)


class DVREditar(BaseModel):
    """Campos omitidos não mudam. Senha omitida ou vazia = mantém a atual."""
    loja_codigo: str | None = None
    nome: str | None = Field(default=None, min_length=1, max_length=120)
    localizacao: str | None = Field(default=None, max_length=200)
    ip: str | None = None
    porta_http: int | None = Field(default=None, ge=1, le=65535)
    porta_rtsp: int | None = Field(default=None, ge=1, le=65535)
    banda_saida_max_mbps: int | None = Field(default=None, ge=1, le=10000)
    ativo: bool | None = None
    monitor_usuario: str | None = Field(default=None, min_length=1, max_length=80)
    monitor_senha: str | None = Field(default=None, max_length=200)
    live_usuario: str | None = Field(default=None, max_length=80)
    live_senha: str | None = Field(default=None, max_length=200)
    remover_live: bool = False

    @field_validator("ip")
    @classmethod
    def _ip(cls, v: str | None) -> str | None:
        return validar_ip(v)


class HDDSaida(Saida):
    indice: int
    capacidade_gb: float | None
    livre_gb: float | None
    temperatura_c: float | None
    smart_status: str | None
    setores_ruins: int
    health_score: int
    atualizado_em: datetime


class DVRSaida(Saida):
    id: int
    loja_codigo: str
    nome: str
    localizacao: str | None
    ip: str
    porta_http: int
    porta_rtsp: int
    banda_saida_max_mbps: int | None
    monitor_usuario: str
    live_usuario: str | None
    tem_usuario_live: bool
    modelo: str | None
    serial: str | None
    firmware: str | None
    ativo: bool
    status: str
    ultimo_contato_em: datetime | None
    fuso_min: int | None = None
    relogio_desvio_s: int | None = None
    total_cameras: int
    hdds: list[HDDSaida] = []


# ---------- Câmeras
class CameraSaida(Saida):
    id: int
    dvr_id: int
    canal: int
    nome: str
    ativa: bool
    sinal_video: bool | None
    gravando: bool | None
    main_codec: str | None
    main_largura: int | None
    main_altura: int | None
    main_fps: float | None
    main_bitrate_kbps: int | None
    sub_codec: str | None
    sub_largura: int | None
    sub_altura: int | None
    sub_fps: float | None
    sub_bitrate_kbps: int | None
    sincronizada_em: datetime | None


class CameraEditar(BaseModel):
    nome: str | None = Field(default=None, min_length=1, max_length=120)
    ativa: bool | None = None


# ---------- Incidentes
class IncidenteSaida(Saida):
    id: int
    dvr_id: int
    camera_id: int | None
    tipo: str
    severidade: str
    status: str
    descricao: str
    aberto_em: datetime
    reconhecido_em: datetime | None
    reconhecido_por: str | None
    resolvido_em: datetime | None
    resolvido_por: str | None
    observacoes: str | None


class IncidenteAcao(BaseModel):
    observacoes: str | None = Field(default=None, max_length=2000)


# ---------- Mosaicos
class TileEntrada(BaseModel):
    posicao: int = Field(ge=0, le=3)
    camera_id: int


class MosaicoEntrada(BaseModel):
    nome: str = Field(min_length=1, max_length=120)
    loja_codigo: str | None = None
    grade: str = Field(default="2x2", pattern="^(1x1|2x2)$")
    qualidade: str = Field(default="main", pattern="^(main|sub)$")
    tiles: list[TileEntrada] = Field(default_factory=list, max_length=4)


class TileSaida(Saida):
    posicao: int
    camera_id: int


class MosaicoSaida(Saida):
    id: int
    nome: str
    loja_codigo: str | None
    grade: str
    qualidade: str
    versao: int
    criado_por: str | None
    atualizado_em: datetime
    tiles: list[TileSaida]
    # Calculado: soma do bitrate das câmeras na qualidade escolhida e o limite do(s) DVR(s).
    banda_estimada_mbps: float | None = None
    alertas: list[str] = []


# ---------- Eventos dos players
class StreamEventoEntrada(BaseModel):
    origem: str = Field(min_length=1, max_length=80)
    camera_id: int
    evento: str = Field(pattern="^(no_ar|caiu|reconectou|erro_autenticacao|imagem_congelada)$")
    detalhe: str | None = Field(default=None, max_length=500)
