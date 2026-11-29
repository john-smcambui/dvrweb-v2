"""Diagnóstico de um DVR (só leitura): python -m app.scripts.diagnostico_isapi <dvr_id> <canal>

Mostra a configuração crua do stream main do canal e o resultado da busca de
gravações em janelas diferentes. Não imprime credenciais.
"""
import asyncio
import re
import sys
from datetime import datetime, timedelta, timezone

from app.db.sessao import SessionLocal
from app.models import DVR
from app.services import isapi
from app.services.conexao import ConexaoDVR


async def main(dvr_id: int, canal: int) -> None:
    with SessionLocal() as db:
        conn = ConexaoDVR.monitoramento(db.get(DVR, dvr_id))
    r = await isapi._isapi_request(conn, "GET", f"/ISAPI/Streaming/channels/{canal}01")
    video = re.search(r"<Video>.*?</Video>", r.text, re.S)
    print("== stream main (Video):\n", video.group(0) if video else r.text[:1500])
    r = await isapi._isapi_request(conn, "GET", "/ISAPI/System/time")
    print("== hora do DVR:\n", r.text[:400])
    agora = datetime.now(timezone.utc)
    for horas in (1, 6, 24):
        achados = await isapi.search_recordings(conn, canal, agora - timedelta(hours=horas), agora)
        print(f"== gravações nas últimas {horas}h: {len(achados)}",
              (achados[0].start_time, achados[-1].end_time) if achados else "")


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]), int(sys.argv[2])))
