"""Plantas das lojas e fotos de campo das câmeras (pasta `cameras-lojas`, só leitura).

A pasta é mantida à mão pela equipe de campo, fora do sistema. Convenções (herdadas
do v1, conferidas no acervo real):

- `<pasta da loja>/Mapas/*.png|jpg`  plantas; "ADM"/"LOJA" no nome classifica.
- `<pasta da loja>/<número>/`        fotos de um DVR; o número é o último octeto do IP
  (ex.: "Loja Centro/74" = DVR 192.168.20.74).
- `...CameraN_...jpg`                foto da câmera do canal N. "IP CameraN_" é OUTRA
  câmera (IP) que só reaproveita o número, então fica de fora.

No v2 a pasta de cada loja é um campo (`lojas.pasta_mapas`), não um mapa fixo no código.
Todo nome vindo da URL é validado contra path traversal.
"""
from __future__ import annotations

import re
from pathlib import Path

from app.core.config import settings
from app.models import Camera, Loja

EXTENSOES = {".png", ".jpg", ".jpeg"}


def _raiz() -> Path:
    return Path(settings.CAMERA_ASSETS_DIR)


def pasta_loja(loja: Loja) -> Path | None:
    if not loja.pasta_mapas:
        return None
    raiz = _raiz().resolve()
    p = (raiz / loja.pasta_mapas).resolve()
    return p if p.is_dir() and raiz in p.parents else None


def tipo_mapa(nome: str) -> str:
    n = nome.lower()
    return "ADM" if "adm" in n else "LOJA" if "loja" in n else "OUTRO"


def mapas_da_loja(loja: Loja) -> list[dict]:
    pasta = pasta_loja(loja)
    if not pasta or not (pasta / "Mapas").is_dir():
        return []
    return [{"arquivo": f.name, "tipo": tipo_mapa(f.name)}
            for f in sorted((pasta / "Mapas").iterdir()) if f.is_file() and f.suffix.lower() in EXTENSOES]


def caminho_mapa(loja: Loja, arquivo: str) -> Path | None:
    if not arquivo or "/" in arquivo or "\\" in arquivo or arquivo in (".", ".."):
        return None
    pasta = pasta_loja(loja)
    if not pasta:
        return None
    mapas = (pasta / "Mapas").resolve()
    alvo = (mapas / arquivo).resolve()
    if alvo.parent != mapas or not alvo.is_file() or alvo.suffix.lower() not in EXTENSOES:
        return None
    return alvo


def foto_de_campo(camera: Camera) -> Path | None:
    """Foto mais recente da câmera tirada em campo, ou None (sem erro)."""
    pasta = pasta_loja(camera.dvr.loja)
    if not pasta:
        return None
    octeto = camera.dvr.ip.rsplit(".", 1)[-1]
    pasta_dvr = next((d for d in pasta.iterdir()
                      if d.is_dir() and d.name != "Mapas" and re.sub(r"\D", "", d.name) == octeto), None)
    if not pasta_dvr:
        return None
    padrao = re.compile(rf"(?<!ip )camera{camera.canal}_")
    fotos = [f for f in pasta_dvr.iterdir()
             if f.is_file() and f.suffix.lower() in EXTENSOES and padrao.search(f.name.lower())]
    return max(fotos, key=lambda f: f.stat().st_mtime) if fotos else None
