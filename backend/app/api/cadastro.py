"""Lojas, DVRs e câmeras. Leitura para qualquer usuário logado; escrita só gerente."""
from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.api import auditoria
from app.api.schemas import (
    CameraEditar, CameraSaida, DVRCriar, DVREditar, DVRSaida, LojaEntrada, LojaSaida,
)
from app.core.acesso import Usuario, exigir_gerente, usuario_atual
from app.core.cripto import cifrar
from app.db.sessao import SessionLocal, get_db
from app.models import DVR, Camera, Loja
import httpx

from app.services import coletor, isapi
from app.services.conexao import ConexaoDVR

router = APIRouter()


@router.get("/eu", tags=["Sessão"])
def eu(u: Usuario = Depends(usuario_atual)):
    """Quem está logado (a interface esconde os botões de edição de quem não é gerente)."""
    return {"login": u.login, "nivel": u.nivel, "gerente": u.gerente}


# ------------------------------------------------------------------ Lojas
@router.get("/lojas", response_model=list[LojaSaida], tags=["Lojas"])
def listar_lojas(db: Session = Depends(get_db), _: Usuario = Depends(usuario_atual)):
    return db.scalars(select(Loja).order_by(Loja.codigo)).all()


@router.post("/lojas", response_model=LojaSaida, status_code=201, tags=["Lojas"])
def criar_loja(dados: LojaEntrada, request: Request, db: Session = Depends(get_db),
               u: Usuario = Depends(exigir_gerente)):
    if db.get(Loja, dados.codigo):
        raise HTTPException(409, "Já existe loja com esse código.")
    loja = Loja(**dados.model_dump())
    db.add(loja)
    auditoria.registrar(db, request, u, "criar", "loja", dados.codigo, dados.model_dump())
    db.commit()
    return loja


@router.put("/lojas/{codigo}", response_model=LojaSaida, tags=["Lojas"])
def editar_loja(codigo: str, dados: LojaEntrada, request: Request, db: Session = Depends(get_db),
                u: Usuario = Depends(exigir_gerente)):
    loja = db.get(Loja, codigo) or _404("Loja")
    loja.nome, loja.ativa, loja.pasta_mapas = dados.nome, dados.ativa, dados.pasta_mapas
    auditoria.registrar(db, request, u, "editar", "loja", codigo, dados.model_dump())
    db.commit()
    return loja


# ------------------------------------------------------------------ DVRs
def _404(oque: str):
    raise HTTPException(404, f"{oque} não encontrado(a).")


def _dvr_saida(dvr: DVR) -> DVRSaida:
    return DVRSaida.model_validate({
        **{c: getattr(dvr, c) for c in DVRSaida.model_fields if hasattr(dvr, c) and c != "hdds"},
        "tem_usuario_live": bool(dvr.live_usuario),
        "total_cameras": len(dvr.cameras),
        "hdds": sorted(dvr.hdds, key=lambda h: h.indice),
    })


def _carregar_dvr(db: Session, dvr_id: int) -> DVR:
    dvr = db.scalar(select(DVR).options(selectinload(DVR.cameras), selectinload(DVR.hdds)).where(DVR.id == dvr_id))
    return dvr or _404("DVR")


@router.get("/dvrs", response_model=list[DVRSaida], tags=["DVRs"])
def listar_dvrs(loja: str | None = None, db: Session = Depends(get_db), _: Usuario = Depends(usuario_atual)):
    q = select(DVR).options(selectinload(DVR.cameras), selectinload(DVR.hdds)).order_by(DVR.loja_codigo, DVR.nome)
    if loja:
        q = q.where(DVR.loja_codigo == loja)
    return [_dvr_saida(d) for d in db.scalars(q)]


@router.get("/dvrs/{dvr_id}", response_model=DVRSaida, tags=["DVRs"])
def ver_dvr(dvr_id: int, db: Session = Depends(get_db), _: Usuario = Depends(usuario_atual)):
    return _dvr_saida(_carregar_dvr(db, dvr_id))


async def _coletar_em_segundo_plano(dvr_id: int) -> None:
    with SessionLocal() as db:
        dvr = db.get(DVR, dvr_id)
        if dvr:
            await coletor.coletar_dvr(db, dvr)


@router.post("/dvrs", response_model=DVRSaida, status_code=201, tags=["DVRs"])
def criar_dvr(dados: DVRCriar, request: Request, tarefas: BackgroundTasks,
              db: Session = Depends(get_db), u: Usuario = Depends(exigir_gerente)):
    if not db.get(Loja, dados.loja_codigo):
        raise HTTPException(422, "Loja inexistente.")
    if bool(dados.live_usuario) != bool(dados.live_senha):
        raise HTTPException(422, "Usuário ao vivo e senha ao vivo vão juntos.")
    campos = dados.model_dump(exclude={"monitor_senha", "live_senha", "live_usuario"})
    dvr = DVR(**campos, monitor_senha_cripto=cifrar(dados.monitor_senha),
              live_usuario=dados.live_usuario or None,
              live_senha_cripto=cifrar(dados.live_senha) if dados.live_senha else None)
    db.add(dvr)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Já existe DVR com esse IP e porta.") from None
    auditoria.registrar(db, request, u, "criar", "dvr", dvr.id, campos | {"live": bool(dados.live_usuario)})
    db.commit()
    tarefas.add_task(_coletar_em_segundo_plano, dvr.id)  # descobre câmeras já
    return _dvr_saida(_carregar_dvr(db, dvr.id))


@router.patch("/dvrs/{dvr_id}", response_model=DVRSaida, tags=["DVRs"])
def editar_dvr(dvr_id: int, dados: DVREditar, request: Request, tarefas: BackgroundTasks,
               db: Session = Depends(get_db), u: Usuario = Depends(exigir_gerente)):
    dvr = _carregar_dvr(db, dvr_id)
    mudou = dados.model_dump(exclude_unset=True, exclude={"monitor_senha", "live_senha", "remover_live"})
    if "loja_codigo" in mudou and not db.get(Loja, mudou["loja_codigo"]):
        raise HTTPException(422, "Loja inexistente.")
    for campo, valor in mudou.items():
        if campo != "live_usuario":
            setattr(dvr, campo, valor)
    if dados.monitor_senha:
        dvr.monitor_senha_cripto = cifrar(dados.monitor_senha)
    if dados.remover_live:
        dvr.live_usuario = dvr.live_senha_cripto = None
    elif dados.live_usuario is not None or dados.live_senha:
        novo_usuario = dados.live_usuario if dados.live_usuario is not None else dvr.live_usuario
        if not novo_usuario or not (dados.live_senha or dvr.live_senha_cripto):
            raise HTTPException(422, "Usuário ao vivo e senha ao vivo vão juntos.")
        dvr.live_usuario = novo_usuario
        if dados.live_senha:
            dvr.live_senha_cripto = cifrar(dados.live_senha)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Já existe DVR com esse IP e porta.") from None
    auditoria.registrar(db, request, u, "editar", "dvr", dvr.id, mudou | {
        "trocou_senha_monitor": bool(dados.monitor_senha), "trocou_live": bool(dados.live_senha or dados.remover_live)})
    db.commit()
    if dados.monitor_senha or {"ip", "porta_http"} & mudou.keys():
        tarefas.add_task(_coletar_em_segundo_plano, dvr.id)
    return _dvr_saida(_carregar_dvr(db, dvr.id))


@router.delete("/dvrs/{dvr_id}", status_code=204, tags=["DVRs"])
def excluir_dvr(dvr_id: int, request: Request, db: Session = Depends(get_db), u: Usuario = Depends(exigir_gerente)):
    dvr = db.get(DVR, dvr_id) or _404("DVR")
    auditoria.registrar(db, request, u, "excluir", "dvr", dvr.id, {"nome": dvr.nome, "ip": dvr.ip})
    db.delete(dvr)
    db.commit()
    return Response(status_code=204)


@router.post("/dvrs/{dvr_id}/coletar", response_model=DVRSaida, tags=["DVRs"])
async def coletar_agora(dvr_id: int, db: Session = Depends(get_db), _: Usuario = Depends(usuario_atual)):
    """Roda a coleta deste DVR na hora (status, câmeras, HDDs, gravação)."""
    dvr = _carregar_dvr(db, dvr_id)
    await coletor.coletar_dvr(db, dvr)
    db.expire_all()
    return _dvr_saida(_carregar_dvr(db, dvr_id))


# ------------------------------------------------------------------ Câmeras
@router.get("/cameras", response_model=list[CameraSaida], tags=["Câmeras"])
def listar_cameras(dvr_id: int | None = None, loja: str | None = None, so_ativas: bool = False,
                   db: Session = Depends(get_db), _: Usuario = Depends(usuario_atual)):
    q = select(Camera).join(DVR).order_by(DVR.loja_codigo, DVR.nome, Camera.canal)
    if dvr_id:
        q = q.where(Camera.dvr_id == dvr_id)
    if loja:
        q = q.where(DVR.loja_codigo == loja)
    if so_ativas:
        q = q.where(Camera.ativa.is_(True))
    return db.scalars(q).all()


@router.patch("/cameras/{camera_id}", response_model=CameraSaida, tags=["Câmeras"])
def editar_camera(camera_id: int, dados: CameraEditar, request: Request, db: Session = Depends(get_db),
                  u: Usuario = Depends(exigir_gerente)):
    cam = db.get(Camera, camera_id) or _404("Câmera")
    mudou = dados.model_dump(exclude_unset=True)
    for campo, valor in mudou.items():
        setattr(cam, campo, valor)
    auditoria.registrar(db, request, u, "editar", "camera", cam.id, mudou)
    db.commit()
    return cam


@router.get("/cameras/{camera_id}/foto", tags=["Câmeras"])
async def foto_ao_vivo(camera_id: int, db: Session = Depends(get_db), _: Usuario = Depends(usuario_atual)):
    """Foto instantânea da câmera (JPEG do próprio DVR), para conferir enquadramento.
    Passa pelo servidor: a senha do DVR não vai para o navegador."""
    cam = db.scalar(select(Camera).options(selectinload(Camera.dvr)).where(Camera.id == camera_id)) or _404("Câmera")
    conn = ConexaoDVR.monitoramento(cam.dvr)
    for faixa in ("01", "02"):
        try:
            r = await isapi._isapi_request(conn, "GET", f"/ISAPI/Streaming/channels/{cam.canal}{faixa}/picture")
        except httpx.HTTPError:
            raise HTTPException(502, "DVR não respondeu.") from None
        if r.status_code == 200 and r.headers.get("content-type", "").startswith("image/"):
            return Response(r.content, media_type=r.headers["content-type"], headers={"Cache-Control": "no-store"})
    raise HTTPException(502, "O DVR não entregou imagem desta câmera.")


@router.get("/resumo", tags=["Painel"])
def resumo(db: Session = Depends(get_db), _: Usuario = Depends(usuario_atual)):
    """Números do topo do painel."""
    from app.models import INCIDENTE_ABERTOS, Incidente
    por_status = dict(db.execute(select(DVR.status, func.count()).where(DVR.ativo.is_(True)).group_by(DVR.status)).all())
    cams = db.execute(select(
        func.count(), func.count().filter(Camera.gravando.is_(False)), func.count().filter(Camera.sinal_video.is_(False))
    ).where(Camera.ativa.is_(True))).one()
    abertos = dict(db.execute(select(Incidente.severidade, func.count())
                              .where(Incidente.status.in_(INCIDENTE_ABERTOS)).group_by(Incidente.severidade)).all())
    return {
        "dvrs": {"total": sum(por_status.values()), **por_status},
        "cameras": {"ativas": cams[0], "sem_gravacao": cams[1], "sem_sinal": cams[2]},
        "incidentes_abertos": {"total": sum(abertos.values()), **abertos},
    }
