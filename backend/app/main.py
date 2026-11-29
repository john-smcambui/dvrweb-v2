import logging
from pathlib import Path

from fastapi import FastAPI, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.api import cadastro, gravacoes, incidentes, interno, mapas, mosaicos
from app.core.config import settings
from app.db.sessao import SessionLocal

logging.basicConfig(level=getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO),
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("dvrweb")

if settings.AUTH_MODE == "legado":
    logger.warning("AUTH_MODE=legado: aceitando X-Auth-Role sem assinatura. Não use em produção.")

# Sem CORS: o frontend é servido pela própria API, atrás do gateway (mesma origem).
app = FastAPI(title=settings.PROJECT_NAME, version=settings.VERSION,
              docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None)

for r in (cadastro.router, gravacoes.router, incidentes.router, mapas.router, mosaicos.router):
    app.include_router(r, prefix=settings.API_V1_PREFIX)
app.include_router(interno.router)


@app.middleware("http")
async def cabecalhos(request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    if request.url.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    else:
        resp.headers.setdefault("Cache-Control", "no-cache")
    return resp


@app.get("/api/health", include_in_schema=False)
def health(response: Response):
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
        return {"status": "ok", "versao": settings.VERSION}
    except Exception as exc:  # noqa: BLE001
        response.status_code = 503
        logger.warning("health: banco indisponível: %s", exc.__class__.__name__)
        return {"status": "degradado"}


FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
if FRONTEND.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND), html=True), name="frontend")
