"""Testa se o DVR entrega o RTSP (main) de uma câmera, sem imprimir a senha.
python -m app.scripts.testar_rtsp <camera_id> [...]"""
import subprocess
import sys
import time

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.db.sessao import SessionLocal
from app.models import Camera
from app.services import isapi
from app.services.conexao import ConexaoDVR

with SessionLocal() as db:
    for ident in map(int, sys.argv[1:]):
        cam = db.scalar(select(Camera).options(selectinload(Camera.dvr)).where(Camera.id == ident))
        url = isapi._rtsp_url(ConexaoDVR.ao_vivo(cam.dvr), cam.canal, substream=False)
        inicio = time.monotonic()
        r = subprocess.run(["ffprobe", "-v", "error", "-rtsp_transport", "tcp", "-timeout", "8000000",
                            "-show_entries", "stream=codec_name,width,height", "-of", "csv=p=0", url],
                           capture_output=True, text=True, timeout=20)
        saida = (r.stdout.strip() or r.stderr.strip()).replace(url, "rtsp://***")
        print(f"camera {ident} ({cam.nome}): {time.monotonic() - inicio:.1f}s -> {saida[:160]}")
