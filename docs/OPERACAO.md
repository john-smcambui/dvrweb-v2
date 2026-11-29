# DVRweb — instalação e operação

## Requisitos

- Linux com Docker e o plugin `docker compose`.
- Acesso de rede do servidor aos DVRs Hikvision (HTTP/ISAPI e RTSP).
- Um proxy/gateway na frente que faça o login e **assine** usuário e nível (ver
  [ARQUITETURA.md](ARQUITETURA.md#login-assinado)). Sem ele a API responde `401` a tudo.

## Instalar

```bash
git clone <este repositório> dvrweb && cd dvrweb
cp .env.example .env && chmod 600 .env          # ajuste portas e pastas
scripts/gerar_segredos.sh /srv/dvrweb/secrets    # o mesmo caminho de SECRETS_DIR
docker network create dvrweb_tvsweb              # rede do TV'sWEB (ou o nome que estiver no .env)
docker compose build
docker compose up -d                             # o serviço migrate cria/atualiza o banco
docker compose ps                                # api e worker "Up", migrate "Exited (0)"
```

Segredos criados (um arquivo cada, nunca no git nem em variável de ambiente):

| Arquivo | Para quê |
|---|---|
| `pg_superuser_password`, `pg_migrations_password`, `pg_app_password`, `pg_readonly_password` | Postgres e os três usuários limitados |
| `fernet_keys` | chaveiro das senhas dos DVRs (`id:chave` por linha; a primeira cifra) |
| `gateway_hmac_key` | chave do login assinado (o gateway usa o mesmo arquivo) |
| `internal_api_token` | token da API interna (`X-Internal-Token`), usado pelo TV'sWEB |

**Guarde uma cópia dos segredos fora do servidor.** Sem o `fernet_keys` as senhas dos DVRs
cadastradas não podem ser lidas de novo.

## Atualizar

```bash
git pull --ff-only
docker tag dvrweb:local dvrweb:anterior          # imagem para voltar, se precisar
docker compose build && docker compose up -d     # migrações rodam sozinhas
```

## Backup

```bash
docker compose exec db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB"' > dvrweb_$(date +%Y%m%d_%H%M).sql
```

Junto com o dump, guarde a pasta de segredos (principalmente `fernet_keys`).

## Voltar uma atualização

1. `docker tag dvrweb:anterior dvrweb:local && docker compose up -d`
2. Se a atualização tinha migração de banco: restaure o dump feito antes
   (`psql ... < dump.sql` num banco vazio) ou rode `alembic downgrade <revisão>` no serviço
   `migrate`.

## Trocar a chave das senhas dos DVRs

1. Acrescente uma linha nova **no topo** de `fernet_keys` (`2:<chave nova>`; a chave sai de
   `openssl rand -base64 32 | tr '+/' '-_'`).
2. `docker compose up -d --force-recreate api worker`. Senhas novas usam a chave 2; as antigas
   continuam legíveis pela 1.
3. Para recifrar tudo, salve cada DVR de novo no cadastro. Depois a linha 1 pode sair.

## Problemas comuns

| Sintoma | Causa provável |
|---|---|
| Todas as câmeras "sem gravação" | relógio do DVR muito diferente: veja o desvio no detalhe do DVR |
| DVR "erro de autenticação" | usuário/senha do monitoramento errados, ou o DVR bloqueou o IP por tentativas |
| API responde `401` em tudo | o gateway não está assinando (`X-Inova-Auth`) ou a chave HMAC é diferente |
| Mosaico sem imagem na tela | o PC da tela não alcança o DVR na porta RTSP, ou o usuário de visualização não tem permissão de ao vivo |

Diagnóstico de um DVR, sem alterar nada:

```bash
docker compose exec api python -m app.scripts.diagnostico_isapi <dvr_id> <canal>
docker compose exec api python -m app.scripts.diagnostico_sinal <dvr_id>
docker compose exec api python -m app.scripts.testar_rtsp <camera_id>
```

`scripts/renumerar_dvr.sql` troca o id de um DVR (útil para alinhar ids entre ambientes):
`psql -v de=<id> -v para=<id> -f scripts/renumerar_dvr.sql`.
