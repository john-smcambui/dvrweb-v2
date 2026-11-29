"""Coletor periódico: `python -m app.worker`.

A cada COLLECTOR_INTERVAL_MINUTES coleta todos os DVRs ativos; uma vez por dia
apaga o histórico que passou da retenção.
"""
from __future__ import annotations

import asyncio
import logging
import time

from app.core.config import settings
from app.db.sessao import SessionLocal
from app.services import coletor

logging.basicConfig(level=getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO),
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("dvrweb.worker")


async def main() -> None:
    ultima_limpeza = 0.0
    while True:
        inicio = time.monotonic()
        try:
            await coletor.coletar_todos(SessionLocal)
            if time.time() - ultima_limpeza > 86400:
                with SessionLocal() as db:
                    coletor.limpar_historico(db)
                ultima_limpeza = time.time()
        except Exception:  # noqa: BLE001
            logger.exception("rodada de coleta falhou")
        duracao = time.monotonic() - inicio
        logger.info("rodada de coleta em %.1fs", duracao)
        await asyncio.sleep(max(30.0, settings.COLLECTOR_INTERVAL_MINUTES * 60 - duracao))


if __name__ == "__main__":
    asyncio.run(main())
