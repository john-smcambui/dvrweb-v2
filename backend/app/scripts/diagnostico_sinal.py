"""Diagnóstico (só leitura): como o DVR informa sinal de vídeo e o fps do sub.
python -m app.scripts.diagnostico_sinal <dvr_id>"""
import asyncio
import re
import sys

from app.db.sessao import SessionLocal
from app.models import DVR
from app.services import isapi
from app.services.conexao import ConexaoDVR


async def main(dvr_id: int) -> None:
    with SessionLocal() as db:
        conn = ConexaoDVR.monitoramento(db.get(DVR, dvr_id))
    r = await isapi._isapi_request(conn, "GET", "/ISAPI/System/Video/inputs/channels")
    for bloco in re.findall(r"<VideoInputChannel.*?</VideoInputChannel>", r.text, re.S)[:4]:
        print(re.sub(r"\s+", " ", bloco)[:400])
    for caminho in ("/ISAPI/System/Video/inputs/channels/3/status", "/ISAPI/ContentMgmt/InputProxy/channels/status"):
        r = await isapi._isapi_request(conn, "GET", caminho)
        print(caminho, r.status_code, re.sub(r"\s+", " ", r.text)[:300])
    r = await isapi._isapi_request(conn, "GET", "/ISAPI/Streaming/channels/302")
    print("SUB 302:", re.findall(r"<(maxFrameRate|videoResolutionWidth|videoCodecType)>([^<]*)<", r.text))


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1])))
