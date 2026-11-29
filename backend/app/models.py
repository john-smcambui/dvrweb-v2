"""Modelo de dados do DVRweb v2 (schema "dvrweb").

Decisões em relação ao v1:
- Lojas viram tabela (antes: enum fixo no código).
- Credenciais de DVR separadas: monitoramento (ISAPI) e visualização ao vivo
  (RTSP para os players). A senha de admin do DVR não é cadastrada.
- `cameras` substitui `dvr_channels` e é preenchida pelo coletor (descoberta
  automática via ISAPI), não à mão — no v1 ficava vazia e o alerta de
  "parou de gravar" nunca disparava.
- Estado atual (hdds) separado do histórico (hdd_leituras), com retenção.
- Valores de domínio como texto + CHECK (não ENUM do Postgres): adicionar um
  tipo novo é uma migração simples, sem ALTER TYPE.
- Mosaicos saem do navegador (localStorage) e vão para o banco.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, DateTime, Float, ForeignKey, Index, Integer,
    LargeBinary, SmallInteger, String, Text, UniqueConstraint, func, text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.sessao import Base

DVR_STATUS = ("desconhecido", "online", "offline", "erro_autenticacao")
INCIDENTE_TIPOS = (
    "dvr_offline", "erro_autenticacao", "hdd_falha", "hdd_temperatura",
    "gravacao_parada", "camera_sem_sinal", "stream_caido_tela",
)
INCIDENTE_STATUS = ("aberto", "reconhecido", "resolvido", "verificado")
INCIDENTE_ABERTOS = ("aberto", "reconhecido")
SEVERIDADES = ("info", "aviso", "critico")
GRADES = ("1x1", "2x2")
QUALIDADES = ("main", "sub")
STREAM_EVENTOS = ("no_ar", "caiu", "reconectou", "erro_autenticacao", "imagem_congelada")


def _em(valores: tuple[str, ...]) -> str:
    return "(" + ", ".join(f"'{v}'" for v in valores) + ")"


def _agora():
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Loja(Base):
    __tablename__ = "lojas"

    codigo: Mapped[str] = mapped_column(String(10), primary_key=True)
    nome: Mapped[str] = mapped_column(String(120))
    ativa: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    # Pasta da loja dentro de CAMERA_ASSETS_DIR (plantas em Mapas/, fotos por DVR). Ex.: "Loja Centro".
    pasta_mapas: Mapped[str | None] = mapped_column(String(120))
    criado_em: Mapped[datetime] = _agora()

    dvrs: Mapped[list["DVR"]] = relationship(back_populates="loja")


class DVR(Base):
    __tablename__ = "dvrs"
    __table_args__ = (
        UniqueConstraint("ip", "porta_http"),
        CheckConstraint(f"status IN {_em(DVR_STATUS)}", name="status"),
        CheckConstraint("porta_http BETWEEN 1 AND 65535 AND porta_rtsp BETWEEN 1 AND 65535", name="portas"),
        CheckConstraint("(live_usuario IS NULL) = (live_senha_cripto IS NULL)", name="live_par"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    loja_codigo: Mapped[str] = mapped_column(ForeignKey("lojas.codigo", ondelete="RESTRICT"), index=True)
    nome: Mapped[str] = mapped_column(String(120))
    localizacao: Mapped[str | None] = mapped_column(String(200))
    ip: Mapped[str] = mapped_column(String(45))
    porta_http: Mapped[int] = mapped_column(Integer, server_default=text("80"))
    porta_rtsp: Mapped[int] = mapped_column(Integer, server_default=text("554"))
    # Usuário de MONITORAMENTO (ISAPI: saúde, HDD, gravações). Não precisa ser admin.
    monitor_usuario: Mapped[str] = mapped_column(String(80))
    monitor_senha_cripto: Mapped[str] = mapped_column(Text)
    # Usuário SÓ DE VISUALIZAÇÃO AO VIVO, entregue aos players das telas de inibição.
    live_usuario: Mapped[str | None] = mapped_column(String(80))
    live_senha_cripto: Mapped[str | None] = mapped_column(Text)
    banda_saida_max_mbps: Mapped[int | None] = mapped_column(Integer)
    # Preenchidos pela descoberta (ISAPI deviceInfo)
    modelo: Mapped[str | None] = mapped_column(String(80))
    serial: Mapped[str | None] = mapped_column(String(80))
    firmware: Mapped[str | None] = mapped_column(String(80))
    ativo: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    status: Mapped[str] = mapped_column(String(20), server_default=text("'desconhecido'"))
    ultimo_contato_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Relógio do DVR (lido a cada coleta): fuso em minutos e diferença para o servidor.
    # O DVR marca as gravações com a hora LOCAL dele (com "Z"), então as buscas usam isso.
    fuso_min: Mapped[int | None] = mapped_column(Integer)
    relogio_desvio_s: Mapped[int | None] = mapped_column(Integer)
    criado_em: Mapped[datetime] = _agora()
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    loja: Mapped[Loja] = relationship(back_populates="dvrs")
    cameras: Mapped[list["Camera"]] = relationship(
        back_populates="dvr", cascade="all, delete-orphan", order_by="Camera.canal"
    )
    hdds: Mapped[list["HDD"]] = relationship(back_populates="dvr", cascade="all, delete-orphan")


class Camera(Base):
    __tablename__ = "cameras"
    __table_args__ = (UniqueConstraint("dvr_id", "canal"), CheckConstraint("canal > 0", name="canal"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dvr_id: Mapped[int] = mapped_column(ForeignKey("dvrs.id", ondelete="CASCADE"), index=True)
    canal: Mapped[int] = mapped_column(Integer)
    nome: Mapped[str] = mapped_column(String(120))
    # Desmarcar = não monitorar gravação nem oferecer no mosaico (ex.: canal sem câmera).
    ativa: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    sinal_video: Mapped[bool | None] = mapped_column(Boolean)
    gravando: Mapped[bool | None] = mapped_column(Boolean)
    main_codec: Mapped[str | None] = mapped_column(String(20))
    main_largura: Mapped[int | None] = mapped_column(Integer)
    main_altura: Mapped[int | None] = mapped_column(Integer)
    main_fps: Mapped[float | None] = mapped_column(Float)
    main_bitrate_kbps: Mapped[int | None] = mapped_column(Integer)
    sub_codec: Mapped[str | None] = mapped_column(String(20))
    sub_largura: Mapped[int | None] = mapped_column(Integer)
    sub_altura: Mapped[int | None] = mapped_column(Integer)
    sub_fps: Mapped[float | None] = mapped_column(Float)
    sub_bitrate_kbps: Mapped[int | None] = mapped_column(Integer)
    sincronizada_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    criado_em: Mapped[datetime] = _agora()

    dvr: Mapped[DVR] = relationship(back_populates="cameras")


class HDD(Base):
    """Estado ATUAL de cada disco (uma linha por disco)."""
    __tablename__ = "hdds"
    __table_args__ = (UniqueConstraint("dvr_id", "indice"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dvr_id: Mapped[int] = mapped_column(ForeignKey("dvrs.id", ondelete="CASCADE"), index=True)
    indice: Mapped[int] = mapped_column(Integer)
    capacidade_gb: Mapped[float | None] = mapped_column(Float)
    livre_gb: Mapped[float | None] = mapped_column(Float)
    temperatura_c: Mapped[float | None] = mapped_column(Float)
    smart_status: Mapped[str | None] = mapped_column(String(30))
    setores_ruins: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    health_score: Mapped[int] = mapped_column(SmallInteger, server_default=text("100"))
    atualizado_em: Mapped[datetime] = _agora()

    dvr: Mapped[DVR] = relationship(back_populates="hdds")


class HDDLeitura(Base):
    """Histórico de leituras de HDD (gráficos). Limpo após RETENCAO_HDD_DIAS."""
    __tablename__ = "hdd_leituras"
    __table_args__ = (Index(None, "dvr_id", "lido_em"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    dvr_id: Mapped[int] = mapped_column(ForeignKey("dvrs.id", ondelete="CASCADE"))
    indice: Mapped[int] = mapped_column(Integer)
    capacidade_gb: Mapped[float | None] = mapped_column(Float)
    livre_gb: Mapped[float | None] = mapped_column(Float)
    temperatura_c: Mapped[float | None] = mapped_column(Float)
    smart_status: Mapped[str | None] = mapped_column(String(30))
    setores_ruins: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    health_score: Mapped[int] = mapped_column(SmallInteger)
    lido_em: Mapped[datetime] = _agora()


class GravacaoVerificacao(Base):
    __tablename__ = "gravacao_verificacoes"
    __table_args__ = (Index(None, "camera_id", "verificado_em"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    camera_id: Mapped[int] = mapped_column(ForeignKey("cameras.id", ondelete="CASCADE"))
    gravando: Mapped[bool] = mapped_column(Boolean)
    verificado_em: Mapped[datetime] = _agora()


class Incidente(Base):
    __tablename__ = "incidentes"
    __table_args__ = (
        CheckConstraint(f"tipo IN {_em(INCIDENTE_TIPOS)}", name="tipo"),
        CheckConstraint(f"status IN {_em(INCIDENTE_STATUS)}", name="status"),
        CheckConstraint(f"severidade IN {_em(SEVERIDADES)}", name="severidade"),
        # No máximo UM incidente em aberto por (DVR, câmera, tipo): o coletor não duplica.
        Index(
            "uq_incidentes_um_aberto", "dvr_id", text("coalesce(camera_id, 0)"), "tipo",
            unique=True, postgresql_where=text(f"status IN {_em(INCIDENTE_ABERTOS)}"),
        ),
        Index(None, "status", "aberto_em"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dvr_id: Mapped[int] = mapped_column(ForeignKey("dvrs.id", ondelete="CASCADE"), index=True)
    camera_id: Mapped[int | None] = mapped_column(ForeignKey("cameras.id", ondelete="CASCADE"))
    tipo: Mapped[str] = mapped_column(String(30))
    severidade: Mapped[str] = mapped_column(String(10), server_default=text("'aviso'"))
    status: Mapped[str] = mapped_column(String(15), server_default=text("'aberto'"))
    descricao: Mapped[str] = mapped_column(Text)
    aberto_em: Mapped[datetime] = _agora()
    reconhecido_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reconhecido_por: Mapped[str | None] = mapped_column(String(80))
    resolvido_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolvido_por: Mapped[str | None] = mapped_column(String(80))  # "sistema" quando o coletor fecha
    observacoes: Mapped[str | None] = mapped_column(Text)

    dvr: Mapped[DVR] = relationship()
    camera: Mapped[Camera | None] = relationship()


class Mosaico(Base):
    """Layout de até 4 câmeras. Qual tela mostra qual mosaico é decidido no TV'sWEB."""
    __tablename__ = "mosaicos"
    __table_args__ = (
        CheckConstraint(f"grade IN {_em(GRADES)}", name="grade"),
        CheckConstraint(f"qualidade IN {_em(QUALIDADES)}", name="qualidade"),
        UniqueConstraint("nome"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nome: Mapped[str] = mapped_column(String(120))
    loja_codigo: Mapped[str | None] = mapped_column(ForeignKey("lojas.codigo", ondelete="SET NULL"))
    grade: Mapped[str] = mapped_column(String(5), server_default=text("'2x2'"))
    qualidade: Mapped[str] = mapped_column(String(5), server_default=text("'main'"))
    # Sobe a cada alteração: os players comparam para saber se precisam recarregar.
    versao: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    criado_por: Mapped[str | None] = mapped_column(String(80))
    criado_em: Mapped[datetime] = _agora()
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    tiles: Mapped[list["MosaicoTile"]] = relationship(
        back_populates="mosaico", cascade="all, delete-orphan", order_by="MosaicoTile.posicao"
    )


class MosaicoTile(Base):
    __tablename__ = "mosaico_tiles"
    __table_args__ = (
        UniqueConstraint("mosaico_id", "posicao"),
        CheckConstraint("posicao BETWEEN 0 AND 3", name="posicao"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mosaico_id: Mapped[int] = mapped_column(ForeignKey("mosaicos.id", ondelete="CASCADE"))
    posicao: Mapped[int] = mapped_column(SmallInteger)
    camera_id: Mapped[int] = mapped_column(ForeignKey("cameras.id", ondelete="CASCADE"))

    mosaico: Mapped[Mosaico] = relationship(back_populates="tiles")
    camera: Mapped[Camera] = relationship()


class StreamEvento(Base):
    """Eventos enviados pelos players das telas de inibição (câmera caiu/voltou)."""
    __tablename__ = "stream_eventos"
    __table_args__ = (
        CheckConstraint(f"evento IN {_em(STREAM_EVENTOS)}", name="evento"),
        Index(None, "camera_id", "ocorrido_em"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # Identificador da tela no TV'sWEB (ex.: "quiosque:12").
    origem: Mapped[str] = mapped_column(String(80))
    camera_id: Mapped[int] = mapped_column(ForeignKey("cameras.id", ondelete="CASCADE"))
    evento: Mapped[str] = mapped_column(String(20))
    detalhe: Mapped[str | None] = mapped_column(Text)
    ocorrido_em: Mapped[datetime] = _agora()


class MapaPino(Base):
    """Posição de uma câmera sobre a planta da loja (imagem em CAMERA_ASSETS_DIR)."""
    __tablename__ = "mapa_pinos"
    __table_args__ = (
        CheckConstraint("x_pct BETWEEN 0 AND 100 AND y_pct BETWEEN 0 AND 100", name="posicao"),
        Index(None, "loja_codigo", "arquivo_mapa"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    loja_codigo: Mapped[str] = mapped_column(ForeignKey("lojas.codigo", ondelete="CASCADE"))
    arquivo_mapa: Mapped[str] = mapped_column(String(255))
    camera_id: Mapped[int] = mapped_column(ForeignKey("cameras.id", ondelete="CASCADE"))
    x_pct: Mapped[float] = mapped_column(Float)
    y_pct: Mapped[float] = mapped_column(Float)
    rotulo: Mapped[str | None] = mapped_column(String(120))
    criado_em: Mapped[datetime] = _agora()

    camera: Mapped[Camera] = relationship()


class CameraFoto(Base):
    __tablename__ = "camera_fotos"

    camera_id: Mapped[int] = mapped_column(ForeignKey("cameras.id", ondelete="CASCADE"), primary_key=True)
    content_type: Mapped[str] = mapped_column(String(50))
    dados: Mapped[bytes] = mapped_column(LargeBinary)
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Auditoria(Base):
    __tablename__ = "auditoria"
    __table_args__ = (Index(None, "entidade", "entidade_id"), Index(None, "ocorrido_em"))

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    usuario: Mapped[str] = mapped_column(String(80))
    nivel: Mapped[str | None] = mapped_column(String(30))
    acao: Mapped[str] = mapped_column(String(40))          # criar, editar, excluir, ...
    entidade: Mapped[str] = mapped_column(String(40))      # dvr, camera, mosaico, ...
    entidade_id: Mapped[str | None] = mapped_column(String(40))
    detalhes: Mapped[dict | None] = mapped_column(JSONB)   # nunca contém senha
    ip: Mapped[str | None] = mapped_column(String(45))
    ocorrido_em: Mapped[datetime] = _agora()
