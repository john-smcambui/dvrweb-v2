"""Configuração do DVRweb v2.

Segredos NUNCA vêm de variável de ambiente com o valor: a variável aponta para um
arquivo (`*_FILE`, montado pelo Docker em /run/secrets) e o valor é lido de lá.
Assim nada aparece em `docker inspect`, `docker exec env` ou no `ps`.
"""
from __future__ import annotations

from functools import cached_property
from pathlib import Path
from urllib.parse import quote

from pydantic_settings import BaseSettings, SettingsConfigDict


def _ler_segredo(caminho: str | None) -> str | None:
    if not caminho:
        return None
    p = Path(caminho)
    if not p.is_file():
        raise RuntimeError(f"arquivo de segredo não encontrado: {caminho}")
    return p.read_text(encoding="utf-8").strip()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    PROJECT_NAME: str = "DVRweb"
    VERSION: str = "2.0.0"
    API_V1_PREFIX: str = "/api/v1"
    LOG_LEVEL: str = "INFO"

    DB_HOST: str = "db"
    DB_PORT: int = 5432
    DB_NAME: str = "dvrweb"
    DB_USER: str = "dvrweb_app"
    DB_PASSWORD_FILE: str | None = None

    FERNET_KEYS_FILE: str | None = None
    GATEWAY_HMAC_KEY_FILE: str | None = None
    INTERNAL_API_TOKEN_FILE: str | None = None

    # "assinado": exige X-Inova-Auth assinado (HMAC) pelo gateway.
    # "legado": aceita X-Auth-Role puro do gateway atual — só em teste, até o gateway assinar.
    AUTH_MODE: str = "assinado"
    AUTH_MAX_IDADE_SEGUNDOS: int = 300

    # Coleta ISAPI
    ISAPI_TIMEOUT_SECONDS: float = 10.0
    RECORDING_CHECK_WINDOW_MINUTES: int = 60
    HDD_TEMP_WARNING_C: float = 45.0
    HDD_TEMP_CRITICAL_C: float = 55.0
    COLLECTOR_INTERVAL_MINUTES: int = 5
    RTSP_PORT: int = 554  # padrão para DVRs sem porta RTSP cadastrada

    # Retenção do histórico (dias)
    RETENCAO_HDD_DIAS: int = 180
    RETENCAO_GRAVACAO_DIAS: int = 90
    RETENCAO_STREAM_EVENTOS_DIAS: int = 90

    CAMERA_ASSETS_DIR: str = "/data/cameras-lojas"

    @cached_property
    def db_password(self) -> str:
        valor = _ler_segredo(self.DB_PASSWORD_FILE)
        if not valor:
            raise RuntimeError("DB_PASSWORD_FILE não configurado")
        return valor

    @cached_property
    def fernet_keys_raw(self) -> str | None:
        return _ler_segredo(self.FERNET_KEYS_FILE)

    @cached_property
    def gateway_hmac_key(self) -> bytes | None:
        valor = _ler_segredo(self.GATEWAY_HMAC_KEY_FILE)
        return valor.encode() if valor else None

    @cached_property
    def internal_api_token(self) -> str | None:
        valor = _ler_segredo(self.INTERNAL_API_TOKEN_FILE)
        if valor is not None and len(valor) < 32:
            raise RuntimeError("token da API interna curto demais (mínimo 32 caracteres)")
        return valor

    @property
    def database_url(self) -> str:
        return (
            f"postgresql+psycopg2://{quote(self.DB_USER, safe='')}:{quote(self.db_password, safe='')}"
            f"@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}"
        )


settings = Settings()
