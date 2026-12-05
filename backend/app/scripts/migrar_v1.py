"""Importa os dados do DVRweb v1 para o v2.

    python -m app.scripts.migrar_v1 --v1-host dvr_staging_db --v1-env /run/v1/.env [--aplicar]

Sem --aplicar só simula (desfaz tudo no fim) e mostra o que faria.
O banco v1 é só LIDO. Pode rodar mais de uma vez: DVR já importado (mesmo IP+porta) é pulado.

O que vem:
  lojas (lista oficial + as que existirem no v1), DVRs (senha decifrada com a chave do
  v1 e cifrada com a do v2), incidentes, histórico de HDD (+ estado atual), pinos do mapa
  e fotos de câmera. As câmeras em si o coletor descobre; só são criadas aqui as que os
  pinos/fotos do v1 referenciam.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import psycopg2
import psycopg2.extras
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select, text

from app.core.cripto import cifrar
from app.db.sessao import SessionLocal
from app.models import (
    DVR, HDD, Camera, CameraFoto, HDDLeitura, Incidente, Loja, MapaPino,
)

LOJAS_OFICIAIS = {
    "001": "Matriz", "002": "Loja Praia", "004": "Loja Centro",
    "006": "Loja Norte", "007": "Loja Sul", "008": "Loja Leste",
    "DP/RH": "Departamento Pessoal", "MON": "Monitoramento",
}
PASTAS = {"001": "Matriz", "002": "Loja Praia", "004": "Loja Centro", "006": "Loja Norte", "007": "Loja Sul", "008": "Loja Leste"}
TIPOS = {"HDD_FAIL": "hdd_falha", "RECORDING_STOPPED": "gravacao_parada", "DVR_OFFLINE": "dvr_offline",
         "HIGH_TEMP": "hdd_temperatura", "AUTH_ERROR": "erro_autenticacao"}
STATUS = {"OPEN": "aberto", "ACKNOWLEDGED": "reconhecido", "RESOLVED": "resolvido", "VERIFIED": "verificado"}
SEVERIDADE = {"dvr_offline": "critico", "erro_autenticacao": "critico", "hdd_falha": "critico",
              "gravacao_parada": "critico", "hdd_temperatura": "aviso"}


def ler_env(caminho: str) -> dict[str, str]:
    env = {}
    for linha in Path(caminho).read_text().splitlines():
        linha = linha.strip()
        if linha and not linha.startswith("#") and "=" in linha:
            k, _, v = linha.partition("=")
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--v1-host", required=True)
    ap.add_argument("--v1-env", required=True, help=".env do v1 (senha do banco e chave)")
    ap.add_argument("--aplicar", action="store_true")
    args = ap.parse_args()

    env = ler_env(args.v1_env)
    fernet_v1 = Fernet(env["DVR_ENCRYPTION_KEY"].encode())
    v1 = psycopg2.connect(host=args.v1_host, dbname="dvr_monitor", user="dvr_admin",
                          password=env["POSTGRES_PASSWORD"], cursor_factory=psycopg2.extras.RealDictCursor)
    v1.set_session(readonly=True)
    cur = v1.cursor()
    db = SessionLocal()
    rel: list[str] = []

    # ---- Lojas
    cur.execute("SELECT DISTINCT loja FROM dvrs")
    lojas_v1 = {r["loja"] for r in cur.fetchall()}
    for codigo in sorted(set(LOJAS_OFICIAIS) | lojas_v1):
        if not db.get(Loja, codigo):
            db.add(Loja(codigo=codigo, nome=LOJAS_OFICIAIS.get(codigo, f"Loja {codigo}"), pasta_mapas=PASTAS.get(codigo)))
            rel.append(f"loja criada: {codigo}")
    db.flush()

    # ---- DVRs
    cur.execute("SELECT * FROM dvrs ORDER BY id")
    mapa: dict[int, DVR] = {}
    texto_puro = 0
    for r in cur.fetchall():
        existente = db.scalar(select(DVR).where(DVR.ip == r["ip_address"], DVR.porta_http == r["porta"]))
        if existente:
            mapa[r["id"]] = existente
            rel.append(f"DVR já existe, pulado: {r['nome']} ({r['ip_address']})")
            continue
        try:
            senha = fernet_v1.decrypt(r["senha"].encode()).decode()
        except InvalidToken:
            senha = r["senha"]  # o v1 aceitava texto puro legado
            texto_puro += 1
        # MANTÉM o id do v1 (o TV'sWEB guarda dvr_id nos mosaicos das TVs/quiosques)
        mesmo_id = r["id"] if db.get(DVR, r["id"]) is None else None
        dvr = DVR(id=mesmo_id, loja_codigo=r["loja"], nome=r["nome"], localizacao=r["localizacao"], ip=r["ip_address"],
                  porta_http=r["porta"], monitor_usuario=r["usuario"], monitor_senha_cripto=cifrar(senha),
                  ativo=r["ativo"])
        db.add(dvr)
        db.flush()
        mapa[r["id"]] = dvr
        rel.append(f"DVR importado: id {dvr.id} {r['nome']} ({r['ip_address']}:{r['porta']}) usuário '{r['usuario']}'")
    if texto_puro:
        rel.append(f"ATENÇÃO: {texto_puro} senha(s) estavam em texto puro no v1")

    novos = {v1_id for v1_id, d in mapa.items() if d.criado_em is None or True}

    # ---- Incidentes (só para DVRs sem incidente no v2, para não duplicar)
    cur.execute("SELECT * FROM incidents ORDER BY created_at")
    importados = pulados = 0
    abertos_vistos: set[tuple[int, str]] = set()
    sem_inc = {d.id for d in mapa.values()
               if db.scalar(select(Incidente.id).where(Incidente.dvr_id == d.id).limit(1)) is None}
    for r in cur.fetchall():
        dvr = mapa.get(r["dvr_id"])
        if dvr is None or dvr.id not in sem_inc:
            pulados += 1
            continue
        tipo, status = TIPOS[r["type"]], STATUS[r["status"]]
        if status in ("aberto", "reconhecido"):
            if (dvr.id, tipo) in abertos_vistos:   # v1 permitia duplicado; v2 não
                status = "resolvido"
            abertos_vistos.add((dvr.id, tipo))
        db.add(Incidente(dvr_id=dvr.id, tipo=tipo, status=status, severidade=SEVERIDADE[tipo],
                         descricao=r["description"], aberto_em=r["created_at"], resolvido_em=r["resolved_at"],
                         resolvido_por="sistema" if r["resolved_at"] else None,
                         observacoes="importado do DVRweb v1"))
        importados += 1
    rel.append(f"incidentes importados: {importados} (pulados: {pulados})")

    # ---- HDD: histórico + estado atual (só DVRs recém-importados, sem leituras no v2)
    cur.execute("SELECT * FROM hdd_metrics ORDER BY recorded_at")
    leituras = 0
    ultimo: dict[tuple[int, int], dict] = {}
    sem_hdd = {d.id for d in mapa.values()
               if db.scalar(select(HDDLeitura.id).where(HDDLeitura.dvr_id == d.id).limit(1)) is None}
    for r in cur.fetchall():
        dvr = mapa.get(r["dvr_id"])
        if dvr is None or dvr.id not in sem_hdd:
            continue
        db.add(HDDLeitura(dvr_id=dvr.id, indice=r["hdd_index"], capacidade_gb=r["capacity_gb"],
                          livre_gb=r["free_space_gb"], temperatura_c=r["temperature_c"],
                          smart_status=r["smart_status"], setores_ruins=r["bad_sectors_count"],
                          health_score=r["health_score"], lido_em=r["recorded_at"]))
        ultimo[(dvr.id, r["hdd_index"])] = r
        leituras += 1
    for (dvr_id, indice), r in ultimo.items():
        if not db.scalar(select(HDD.id).where(HDD.dvr_id == dvr_id, HDD.indice == indice)):
            db.add(HDD(dvr_id=dvr_id, indice=indice, capacidade_gb=r["capacity_gb"], livre_gb=r["free_space_gb"],
                       temperatura_c=r["temperature_c"], smart_status=r["smart_status"],
                       setores_ruins=r["bad_sectors_count"], health_score=r["health_score"],
                       atualizado_em=r["recorded_at"]))
    rel.append(f"leituras de HDD importadas: {leituras}")

    # ---- Câmeras referenciadas por pinos/fotos
    def camera(dvr: DVR, canal: int) -> Camera:
        cam = db.scalar(select(Camera).where(Camera.dvr_id == dvr.id, Camera.canal == canal))
        if cam is None:
            cam = Camera(dvr_id=dvr.id, canal=canal, nome=f"Canal {canal}")
            db.add(cam)
            db.flush()
        return cam

    cur.execute("SELECT * FROM camera_map_pins ORDER BY id")
    pinos = 0
    for r in cur.fetchall():
        dvr = mapa.get(r["dvr_id"])
        if dvr is None:
            continue
        cam = camera(dvr, r["channel_number"])
        if not db.scalar(select(MapaPino.id).where(MapaPino.camera_id == cam.id, MapaPino.arquivo_mapa == r["map_file"])):
            db.add(MapaPino(loja_codigo=r["loja"], arquivo_mapa=r["map_file"], camera_id=cam.id,
                            x_pct=r["x_pct"], y_pct=r["y_pct"], rotulo=r["label"], criado_em=r["created_at"]))
            pinos += 1
    rel.append(f"pinos de mapa importados: {pinos}")

    cur.execute("SELECT * FROM camera_custom_thumbnails")
    fotos = 0
    for r in cur.fetchall():
        dvr = mapa.get(r["dvr_id"])
        if dvr is None:
            continue
        cam = camera(dvr, r["channel_number"])
        if not db.get(CameraFoto, cam.id):
            db.add(CameraFoto(camera_id=cam.id, content_type=r["content_type"], dados=bytes(r["image_data"])))
            fotos += 1
    rel.append(f"fotos de câmera importadas: {fotos}")

    # ids explícitos não avançam a sequência: acerta para o próximo DVR cadastrado não colidir
    db.execute(text("SELECT setval(pg_get_serial_sequence('dvrweb.dvrs', 'id'), "
                    "GREATEST((SELECT max(id) FROM dvrweb.dvrs), 1))"))
    print("\n".join(rel))
    if args.aplicar:
        db.commit()
        print("\nAPLICADO.")
    else:
        db.rollback()
        print("\nSIMULAÇÃO: nada foi gravado. Rode com --aplicar para gravar.")
    v1.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
