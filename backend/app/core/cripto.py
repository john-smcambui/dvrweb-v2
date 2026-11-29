"""Criptografia das credenciais de DVR com chaveiro versionado.

Formato gravado no banco: "v<id>:<token Fernet>". O id diz qual chave do chaveiro
(arquivo FERNET_KEYS_FILE, uma linha "id:chave" por chave) cifrou o valor.
A primeira linha do chaveiro é a chave atual (usada para gravar); as outras só
leem. Rotação: coloque a chave nova na primeira linha, rode
`python -m app.scripts.recriptografar` e depois remova a chave velha.

Diferente do v1, valor sem prefixo (texto puro) NÃO é aceito: dá erro.
"""
from __future__ import annotations

from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings


class ErroCripto(RuntimeError):
    pass


@lru_cache(maxsize=1)
def _chaveiro() -> tuple[str, dict[str, Fernet]]:
    bruto = settings.fernet_keys_raw
    if not bruto:
        raise ErroCripto("chaveiro de criptografia (FERNET_KEYS_FILE) não configurado")
    chaves: dict[str, Fernet] = {}
    atual = None
    for linha in bruto.splitlines():
        linha = linha.strip()
        if not linha or linha.startswith("#"):
            continue
        ident, _, chave = linha.partition(":")
        if not ident or not chave:
            raise ErroCripto("linha inválida no chaveiro (esperado 'id:chave')")
        chaves[ident] = Fernet(chave.encode())
        atual = atual or ident
    if atual is None:
        raise ErroCripto("chaveiro vazio")
    return atual, chaves


def cifrar(texto: str) -> str:
    atual, chaves = _chaveiro()
    return f"v{atual}:" + chaves[atual].encrypt(texto.encode()).decode()


def decifrar(valor: str) -> str:
    if not valor.startswith("v") or ":" not in valor:
        raise ErroCripto("valor sem versão de chave: credencial em texto puro não é aceita")
    ident, _, token = valor[1:].partition(":")
    _, chaves = _chaveiro()
    chave = chaves.get(ident)
    if chave is None:
        raise ErroCripto(f"chave v{ident} não está no chaveiro")
    try:
        return chave.decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise ErroCripto("credencial não pôde ser decifrada (chave errada ou valor corrompido)") from exc


def versao_atual() -> str:
    return _chaveiro()[0]


def precisa_recriptografar(valor: str) -> bool:
    return not valor.startswith(f"v{versao_atual()}:")
