# DVRweb v2 — arquitetura e desenvolvimento

## Serviços (docker compose)

| Serviço | O que faz | Rede |
|---|---|---|
| `db` | PostgreSQL 16, banco `dvrweb`, schema `dvrweb`. Sem porta no host. `db/init/01-usuarios.sh` cria os 3 usuários | `interna` |
| `migrate` | roda `alembic upgrade head` como `dvrweb_migrations` e sai. `api` e `worker` só sobem depois dele | `interna` |
| `api` | FastAPI (uvicorn): páginas (frontend estático), API `/api/v1` e API interna `/internal/v1` | `interna`, `dvrs`, `tvsweb` |
| `worker` | coletor: a cada `COLLECTOR_INTERVAL_MINUTES` (5) visita todos os DVRs e limpa o histórico antigo | `interna`, `dvrs` |

Os quatro usam a mesma imagem (`DVRWEB_IMAGE`). A rede `tvsweb` é a do TV'sWEB do mesmo
ambiente (`TVSWEB_DOCKER_NETWORK`): é por ela que o TV'sWEB chama a API interna.

## Pastas

```
dvrweb-v2/
├── docker-compose.yml        serviços, segredos (/run/secrets), redes
├── db/init/01-usuarios.sh    usuários e permissões do Postgres (só na criação do volume)
├── backend/
│   ├── Dockerfile            estágio node (Tailwind) + python 3.12-slim com ffmpeg; usuário 10001
│   ├── alembic/              migrações (schema dvrweb, version_table no próprio schema)
│   └── app/
│       ├── main.py           FastAPI + frontend estático
│       ├── worker.py         laço do coletor
│       ├── models.py         tabelas (SQLAlchemy 2.0)
│       ├── core/             config (segredos *_FILE), cripto (chaveiro), acesso (login assinado), db
│       ├── services/         isapi (cliente Hikvision), conexao, descoberta, coletor, mapas
│       ├── api/              cadastro, incidentes, gravacoes, mapas, mosaicos, interno, auditoria, schemas
│       └── scripts/          migrar_v1, diagnostico_isapi, diagnostico_sinal, testar_rtsp
├── frontend/                 index.html, js/ (app, api, ui, paginas/*), input.css, tailwind.config.js
├── scripts/                  segredos, checagens headless das telas, patches usados na implantação
└── docs/                     ARQUITETURA.md (este), OPERACAO.md
```

## Banco (schema `dvrweb`)

| Tabela | Conteúdo |
|---|---|
| `lojas` | código, nome, `pasta_mapas` (pasta das plantas em `cameras-lojas`) |
| `dvrs` | loja, host/portas (HTTP, RTSP), credenciais de monitoramento e de visualização (cifradas), modelo, firmware, `online`, `fuso_min`, `relogio_desvio_s`, `banda_saida_max_mbps` |
| `cameras` | DVR, canal, nome, `habilitada_no_dvr`, sinal, gravação, dados do main e do sub stream |
| `hdds` / `hdd_leituras` | HDDs de cada DVR e o histórico (saúde, temperatura, espaço) — 180 dias |
| `gravacao_verificacoes` | se cada câmera tinha gravação recente — 90 dias |
| `incidentes` | tipo, severidade, descrição, aberto/reconhecido/resolvido. Índice único parcial: **um** aberto (ou reconhecido) por (DVR, câmera, tipo) |
| `mosaicos` / `mosaico_tiles` | grade (1x1, 2x2), qualidade, versão; posição → câmera |
| `stream_eventos` | queda/volta de câmera numa tela, vindos dos players — 90 dias |
| `mapa_pinos` / `camera_fotos` | pinos nas plantas e fotos das câmeras |
| `auditoria` | quem, quando, o quê (alterações e downloads de gravação) |

Tipos de incidente: `dvr_offline`, `erro_autenticacao`, `hdd_falha`, `hdd_temperatura`,
`camera_sem_sinal`, `gravacao_parada`, `stream_caido_tela`.

Migração nova: altere `models.py` e gere no container de teste
(`docker compose run --rm migrate alembic revision --autogenerate -m "..."`); revise o
arquivo em `backend/alembic/versions/` antes do commit. O `env.py` só olha o schema
`dvrweb` e usa `search_path=public` na conexão, senão o autogenerate acha que as tabelas
sumiram.

## Coletor (worker)

Para cada DVR, a cada 5 min (`services/coletor.py`):

1. `GET /ISAPI/System/time`: relógio e fuso do DVR (base para todo o resto).
2. `deviceInfo`, canais (`Video/inputs/channels`; "NO VIDEO" = sem sinal, com ou sem
   espaço no texto) e streams (`Streaming/channels`: codec, resolução, fps, taxa).
3. HDDs; `ContentMgmt/search` para saber se cada câmera gravou nos últimos minutos.
4. Abre ou fecha incidentes conforme o resultado. DVR que não responde → `dvr_offline`
   (as câmeras dele não viram "sem sinal" por causa disso).
5. Apaga o histórico além da retenção.

## API

Pública (`/api/v1`, pelo gateway em `/dvr/api/v1`, exige `X-Inova-Auth`):

- `GET /eu`, `GET /resumo`
- `lojas`, `dvrs` (CRUD; escrita só Administrador/Diretor), `POST /dvrs/{id}/coletar`
- `cameras`, `PATCH /cameras/{id}`, fotos
- `incidentes` (`/reconhecer`, `/resolver`)
- `gravacoes/buscar|assistir|baixar|recortar` (a URI de playback é validada: só do DVR certo)
- `mapas`, `mapas/pinos`, `mapas/imagem`
- `mosaicos` (CRUD + avaliação de banda)

Interna (`/internal/v1`, só pela rede Docker, `X-Internal-Token`):

| Rota | Uso no TV'sWEB |
|---|---|
| `GET /dvrs`, `GET /dvrs/{id}/canais-ao-vivo` | catálogo de DVRs e canais (mosaico das TVs) |
| `GET /dvrs/{id}/rtsp` | URL RTSP com o perfil de visualização |
| `GET /mosaicos`, `GET /mosaicos/{id}` | mosaicos para os quiosques (com as URLs RTSP de cada posição) |
| `POST /stream-eventos` | queda/volta de câmera numa tela → incidente `stream_caido_tela` |

## Login assinado

O gateway (njs, `njs/inova_auth.js`) monta `base64url({"u": login, "r": nível, "iat": agora})`
e a assinatura HMAC-SHA256 com a chave `gateway_hmac_key` (mesmo arquivo nos dois lados).
`core/acesso.py` confere a assinatura e a idade (até 300 s). O modo `AUTH_MODE=legado` aceita o cabeçalho antigo (`X-Auth-Role`, sem assinatura); só
serviu na transição do gateway: **nunca** use em produção.

## Frontend

`frontend/index.html` + `js/app.js` (rotas por `#`, menu, recolher a barra, Sair) e uma
página por arquivo em `js/paginas/`. Sem framework e sem build no servidor: o Tailwind é
gerado no `Dockerfile` a partir de `input.css` e `tailwind.config.js` (cor `marca` =
azul da produção).

Antes de cada build: `node --check` em todo `.js` (copiado como `.mjs`). Depois:
`scripts/verificar_telas.py` (abre cada página num Chromium headless, precisa de um token
assinado em `INOVA_AUTH`) e `scripts/verificar_menu.py`.
