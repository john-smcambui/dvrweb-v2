# DVRweb v2 — operação

## Implantação em produção (2026-11-29)

| O quê | Antes (v1) | Agora (v2) |
|---|---|---|
| `http://servidor/dvr/` | `127.0.0.1:8000` (`dvr_monitor_api`) | `127.0.0.1:8020` (`dvrweb_api`), login assinado |
| Coletor | `dvr_monitor_worker` | `dvrweb_worker` |
| Banco | `dvr_monitor_db` (superusuário) | `dvrweb_db` (próprio, 3 usuários limitados) |
| API interna do TV'sWEB | `http://dvr_monitor_api:8000` | `http://dvrweb_api:8000` (mesmas rotas, mesmos ids de DVR) |
| Teste | `/dvr/` em `:8088` = v1 staging | `/dvr/` em `:8088` = v2 teste (desde 2026-11-29 à tarde; antes `/dvr2/`, que agora redireciona); v1 staging desligado |

O que foi feito, na ordem:

1. `dvrweb-v2` commitado; clone `dvrweb/dvrweb-v2-producao` com `.env` e
   `docker-compose.override.yml` próprios; segredos novos em `secrets/dvrweb-v2-producao`.
2. Banco de produção criado (migrações Alembic) e dados importados do v1 de produção com
   `migrar_v1 --aplicar` (v1 só lido): 6 DVRs com os MESMOS ids (1,2,3,4,8,9), senhas
   recifradas com a chave nova, 61 incidentes, 92 mil leituras de HDD, 50 pinos, 1 foto.
3. TV'sWEB de produção: `DVRWEB_INTERNAL_URL/TOKEN` apontando para o v2
   (backup: `tvsweb/backups/.env.antes_dvrweb_v2_*`).
4. Gateway de produção: njs + chave, `/dvr/` → v2 (release `20261129_094553`;
   a anterior, com o v1, é `20261104_085750`).
5. v1 de produção e de teste: `docker compose stop api worker`. **Os bancos `dvr_monitor_db`
   e `dvr_staging_db` continuam ligados: hospedam os bancos do TV'sWEB.**
6. TV'sWEB de teste apontando para o v2 de teste; o DVR do DVR 74 foi renumerado para o
   id 5 no v2 de teste (`scripts/renumerar_dvr.sql`) para bater com os mosaicos do TV'sWEB.

## Rollback para o v1 (produção) — ~2 minutos

> Atenção: a release `20261104_085750` do gateway é anterior às rotas dos quiosques
> (publicadas em 2026-11-29, release `20261129_101259`). Voltar para ela desliga o pareamento
> e o mosaico das telas de inibição. Se os quiosques já estiverem em uso, em vez do passo 2
> troque só o bloco `/dvr/` do `new_config/nginx.conf` de volta para `127.0.0.1:8000` (sem
> `X-Inova-Auth`) e rode `./deploy.sh`.

```bash
# 1. v1 de volta
cd /srv/inova-tech/dvrweb/hikvision-dvr-monitor/backend && docker compose start api worker

# 2. gateway: volta o symlink para a release anterior e reinicia
cd /srv/inova-tech/gateway/gateway-nginx
ln -sfn releases/20261104_085750 current
docker compose -f current/docker-compose.yml up -d --force-recreate
cp /srv/inova-tech/dvrweb/dvrweb-v2-producao/docs/deploy.conf.producao.v1 deploy.conf

# 3. TV'sWEB de produção de volta para a API do v1
cd /srv/inova-tech/tvsweb
cp backups/.env.antes_dvrweb_v2_<data> .env && docker compose up -d tvsweb-api tvsweb-streamer

# 4. (opcional) parar o v2
cd /srv/inova-tech/dvrweb/dvrweb-v2-producao && docker compose stop api worker
```

O v1 não foi alterado: banco, código e `.env` estão como em 2026-11-04. O que mudou no
v2 depois da troca (cadastros, mosaicos, incidentes) não volta para o v1.

## Importar de novo do v1 (só se necessário)

```bash
S=/srv/inova-tech/secrets/dvrweb-v2-producao
docker run --rm --network dvrweb-v2-producao_interna --network backend_default \
  -e DB_HOST=dvrweb_db -e DB_USER=dvrweb_migrations -e DB_PASSWORD_FILE=/run/secrets/pg \
  -e FERNET_KEYS_FILE=/run/secrets/fernet_keys \
  -v $S/pg_migrations_password:/run/secrets/pg:ro -v $S/fernet_keys:/run/secrets/fernet_keys:ro \
  -v /srv/inova-tech/dvrweb/hikvision-dvr-monitor/backend/.env:/run/v1/.env:ro \
  --user "$(id -u):$(id -g)" dvrweb-v2:producao \
  python -m app.scripts.migrar_v1 --v1-host dvr_monitor_db --v1-env /run/v1/.env   # + --aplicar
```
DVR já existente (mesmo IP+porta) é pulado.

## Pendências

- Cadastrar em cada DVR um usuário **só de visualização ao vivo** e preencher na edição do DVR.
- Todos os DVRs usam o usuário `admin` para monitoramento: trocar por um usuário próprio.
- Gateway em HTTP: passar para HTTPS (certificado da Tailscale ou CA interna).
- TV'sWEB/gateway de teste: as mudanças da integração (quiosques → mosaicos do v2, player
  1.1.1, njs) não foram commitadas; estão misturadas com alterações pendentes de outras pessoas.
- Senhas do v1 antigas continuam no histórico do git do v1 (já trocadas em 2026-11-04).

## TV'sWEB em produção com quiosques (2026-11-29)

- Código: tvsweb 93ee8ec -> 2c0a068 (git pull --ff-only). `.env` ganhou DVRWEB2_INTERNAL_URL/TOKEN (token = secrets/dvrweb-v2-producao/internal_api_token).
- Banco: coluna quiosques.dvrweb2_mosaico_id e tabelas de quiosque criadas na subida.
- Gateway de produção: commit 2b1e6ca (rotas do agente em /tv/api/v1/kiosk/...).
- Backup: tvsweb/backups/pre_quiosques_20261129_101103 (tvsweb.dump, env.anterior, commit_anterior.txt) e imagem tvsweb-api:pre-quiosques-20261129_101103.

Rollback:
1. `cd tvsweb && git reset --hard $(cat backups/pre_quiosques_20261129_101103/commit_anterior.txt) && cp backups/pre_quiosques_20261129_101103/env.anterior .env`
2. `docker tag tvsweb-api:pre-quiosques-20261129_101103 tvsweb-api && docker compose up -d tvsweb-api tvsweb-streamer`
3. Banco só se necessário: `docker exec -i dvr_monitor_db pg_restore -U dvr_admin -d tvsweb --clean < backups/pre_quiosques_20261129_101103/tvsweb.dump`
4. Gateway: `cd gateway/gateway-nginx && git revert 2b1e6ca && ./deploy.sh` (ou religar a release anterior em releases/).

## Câmeras ao vivo no navegador (teste, 04/12/2026)

Menu **Ao vivo** (`#/aovivo`, ou `#/aovivo/<id>` para abrir uma câmera): grade de 1, 4 ou 9 câmeras, filtro por loja e qualidade (sub stream por padrão; main stream só para uma câmera). Atalhos: "Ao vivo" na lista de câmeras e "Vídeo ao vivo" no mapa da loja.

- Endpoint `GET /api/v1/gravacoes/ao-vivo?camera_id=&principal=false` — usa o perfil **ao vivo** do DVR (cai no de monitoramento se não houver), sonda o canal antes (canal fora do ar → 502) e entrega MP4 fragmentado via ffmpeg, sem disco (`isapi.stream_live_pipe`, o mesmo código do v1).
- Cada câmera aberta é um ffmpeg no container da API; fechar a tela ou trocar a câmera encerra o processo.
- Conferir: `docker logs dvrweb2_api | grep "codec ao vivo"`.

## Visual INOVA-SO (teste, 04/12/2026)

`frontend/inova.css` (barra marinho, topo com linha em degradê) e `/_portal/inova-apps.css` do gateway. A logo do INOVA-SO é o botão de recolher, o perfil fica no rodapé e o Sair volta aos aplicativos. Detalhes no documento do INOVA-SO.
