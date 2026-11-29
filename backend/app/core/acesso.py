"""Quem está chamando a API e o que pode fazer.

O DVRweb não tem login próprio: o gateway valida a sessão central e repassa o
usuário. No v1 ele repassava só `X-Auth-Role: administrador` em texto, e a API
acreditava em qualquer valor que chegasse. No v2 o gateway ASSINA:

    X-Inova-Auth: <base64url(json)>.<hmac-sha256 hex>
    json = {"u": "<login>", "r": "<nível>", "iat": <unix>}

A API confere a assinatura com a chave GATEWAY_HMAC_KEY_FILE e rejeita token com
mais de AUTH_MAX_IDADE_SEGUNDOS. O modo "legado" (AUTH_MODE=legado) aceita o
cabeçalho antigo só enquanto o gateway não for atualizado — nunca em produção.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request

from app.core.config import settings

GERENTES = ("administrador", "diretor")


@dataclass(frozen=True)
class Usuario:
    login: str
    nivel: str

    @property
    def gerente(self) -> bool:
        return self.nivel in GERENTES


def _b64url_decode(texto: str) -> bytes:
    return base64.urlsafe_b64decode(texto + "=" * (-len(texto) % 4))


def assinar(login: str, nivel: str, chave: bytes, agora: int | None = None) -> str:
    """Gera o cabeçalho (usado nos testes e como referência para o gateway)."""
    payload = json.dumps({"u": login, "r": nivel, "iat": agora or int(time.time())}, separators=(",", ":"))
    corpo = base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")
    assinatura = hmac.new(chave, corpo.encode(), hashlib.sha256).hexdigest()
    return f"{corpo}.{assinatura}"


def verificar(token: str, chave: bytes, max_idade: int, agora: int | None = None) -> Usuario:
    try:
        corpo, assinatura = token.rsplit(".", 1)
    except ValueError:
        raise HTTPException(status_code=401, detail="autenticação inválida") from None
    esperado = hmac.new(chave, corpo.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(esperado, assinatura):
        raise HTTPException(status_code=401, detail="autenticação inválida")
    try:
        dados = json.loads(_b64url_decode(corpo))
        login, nivel, iat = str(dados["u"]), str(dados["r"]), int(dados["iat"])
    except (ValueError, KeyError, TypeError):
        raise HTTPException(status_code=401, detail="autenticação inválida") from None
    agora = agora or int(time.time())
    if iat > agora + 30 or agora - iat > max_idade:
        raise HTTPException(status_code=401, detail="autenticação expirada")
    return Usuario(login=login, nivel=nivel.lower())


def usuario_atual(request: Request) -> Usuario:
    if settings.AUTH_MODE == "legado":
        nivel = request.headers.get("x-auth-role", "").strip().lower()
        if not nivel:
            raise HTTPException(status_code=401, detail="sem sessão")
        return Usuario(login=request.headers.get("x-auth-user", "desconhecido"), nivel=nivel)

    chave = settings.gateway_hmac_key
    token = request.headers.get("x-inova-auth")
    if not chave or not token:
        raise HTTPException(status_code=401, detail="sem sessão")
    return verificar(token, chave, settings.AUTH_MAX_IDADE_SEGUNDOS)


def exigir_gerente(usuario: Usuario = Depends(usuario_atual)) -> Usuario:
    if not usuario.gerente:
        raise HTTPException(status_code=403, detail="Só Administrador ou Diretor podem fazer isso.")
    return usuario


def exigir_interno(request: Request) -> None:
    """API interna (TV'sWEB, players): token próprio e nunca pelo gateway."""
    token = settings.internal_api_token
    if not token or "x-forwarded-for" in request.headers or "x-forwarded-prefix" in request.headers:
        raise HTTPException(status_code=404)
    if not hmac.compare_digest(request.headers.get("x-internal-token", ""), token):
        raise HTTPException(status_code=401, detail="token interno inválido")
