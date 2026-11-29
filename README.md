# DVRweb v2

Monitoramento web de DVRs **Hikvision** de uma rede de lojas: saúde dos aparelhos, câmeras,
gravações, mapas e mosaicos ao vivo para telas de inibição. Python (FastAPI, SQLAlchemy,
Alembic), PostgreSQL e páginas HTML/JS com Tailwind, tudo em Docker.

```bash
cp .env.example .env && scripts/gerar_segredos.sh /srv/dvrweb/secrets
docker network create dvrweb_tvsweb && docker compose up -d --build
```

Passo a passo, backup e atualização: [docs/OPERACAO.md](docs/OPERACAO.md).

O que faz:

- **Saúde dos DVRs:** coleta a cada 5 min se o DVR responde, o relógio, os HDDs (saúde,
  temperatura, espaço), as câmeras sem sinal e as que pararam de gravar. Cada problema abre
  um **incidente**, que fecha sozinho quando o problema some.
- **Câmeras descobertas sozinhas** pelo ISAPI (nome, canal, resolução, codec, fps e taxa do
  main/sub stream), com foto de referência e foto de campo.
- **Gravações:** buscar por câmera e horário, assistir, baixar e recortar um trecho.
  Todo download fica na auditoria.
- **Mapas das lojas** com as câmeras posicionadas (pinos).
- **Mosaicos** de até 4 câmeras (main stream) para as **telas de inibição**. Qual tela mostra
  qual mosaico é escolhido no TV'sWEB (aba Quiosques); o PC toca o vídeo direto do DVR
  (ver [Telas de inibição](#telas-de-inibição)).

Documentos: [arquitetura e desenvolvimento](docs/ARQUITETURA.md) ·
[operação, implantação e rollback](docs/OPERACAO.md).

## Ambientes

Sugestão: um clone de **teste** e um de **produção** no mesmo servidor, cada um com o seu
`.env` (`COMPOSE_PROJECT_NAME`, `API_PORT`, `SECRETS_DIR` diferentes). Mudança: testa no
clone de teste → `git commit` → na produção `git pull --ff-only` →
`docker compose build && docker compose up -d` (a migração roda sozinha no serviço `migrate`).
Nomes fixos de container, se quiser, num `docker-compose.override.yml` (fora do git).

## Páginas

| Menu | O que tem |
|---|---|
| Painel | resumo: DVRs online, câmeras sem sinal / sem gravação, HDDs, incidentes abertos |
| DVRs | lista, cadastro (Administrador/Diretor), detalhe com HDDs, relógio e "Coletar agora" |
| Câmeras | todas as câmeras com sinal, gravação, streams e fotos |
| Gravações | buscar, assistir, baixar e recortar |
| Mapas | planta da loja com os pinos das câmeras |
| Mosaicos | montar mosaicos de 1 ou 4 câmeras, com estimativa de banda por DVR |
| Incidentes | abertos e resolvidos; reconhecer e resolver |

Visual igual ao da produção antiga (barra lateral azul, que recolhe; botão Sair).
HTML + JS sem build, com Tailwind gerado na imagem.

## Segurança

- Postgres próprio, sem porta no host. Usuários: `dvrweb_migrations` (dono do schema,
  só migrações), `dvrweb_app` (dados), `dvrweb_leitura` (consultas). Nenhum é superusuário
  e nenhum conecta nos outros bancos.
- Segredos só em arquivos (`scripts/gerar_segredos.sh`), montados em `/run/secrets`;
  nunca em variável de ambiente nem no git.
- Senhas dos DVRs cifradas com chaveiro versionado (`fernet_keys`, linha `id:chave`; o
  texto cifrado guarda o id da chave, então dá para trocar a chave sem perder nada).
  Dois perfis por DVR: **monitoramento** (ISAPI) e **só visualização ao vivo** (players das
  telas de inibição). Senha em texto puro no banco é recusada.
- Login: o gateway assina usuário e nível (`X-Inova-Auth`, HMAC-SHA256 feito no njs, vale
  5 min) e a API só aceita isso (`AUTH_MODE=assinado`). Cabeçalho forjado pelo navegador
  não passa. Cadastro e exclusão de DVRs: Administrador e Diretor.
- Toda alteração e todo download de gravação vão para a tabela `auditoria`.
- API interna (`/internal/v1`, usada pelo TV'sWEB pela rede Docker): token próprio
  (`X-Internal-Token`) e recusada se vier pelo gateway (`404`).

## Horários das gravações

Os DVRs gravam com a hora LOCAL e marcam como UTC ("Z"). Busca e resultados de gravação
usam o relógio do próprio DVR (lido a cada coleta: `dvrs.fuso_min` e
`dvrs.relogio_desvio_s`). Por isso a verificação de "câmera gravando" compara com a hora do
DVR, não com a do servidor.

## Telas de inibição

1. **DVRweb → Mosaicos:** monte o mosaico (1x1 ou 2x2, main stream). A página mostra a
   banda que uma tela vai puxar de cada DVR.
2. **TV'sWEB → Quiosques:** escolha, no quiosque, a Aplicação "Mosaico de câmeras (ao vivo)"
   e, em **Mosaico do DVRweb v2**, o mosaico criado.
3. O PC (Inova Tech OS, mesma rede da loja) recebe as URLs RTSP com o usuário de
   visualização e toca **direto do DVR** com o `mpv` (VAAPI, atraso abaixo de 1 s).
4. Câmera que cai na tela por mais de 60 s: o player avisa o TV'sWEB, que repassa ao v2 e
   abre o incidente `stream_caido_tela` (fecha sozinho quando volta).

Editar o mosaico no DVRweb recarrega as telas que o usam (a versão do mosaico entra no
`config_version` do quiosque).

## Comandos úteis

```bash
docker compose logs -f api worker
docker compose run --rm migrate alembic current
docker compose exec api python -m app.scripts.diagnostico_isapi <dvr_id> <canal>   # o que o DVR responde (só leitura)
docker compose exec api python -m app.scripts.diagnostico_sinal <dvr_id>           # canais com/sem vídeo
docker compose exec api python -m app.scripts.testar_rtsp <camera_id>              # abre o RTSP (ffmpeg)
```

Renumerar DVR, backup e rollback: [docs/OPERACAO.md](docs/OPERACAO.md).

## Segurança

Encontrou uma falha? Não abra issue pública: escreva para o autor pelo perfil do GitHub.
Nunca publique `.env`, a pasta de segredos nem dumps do banco.

## Licença

[GNU AGPL-3.0](LICENSE). Você pode usar, estudar, modificar e redistribuir; quem oferecer uma
versão modificada como serviço na rede precisa publicar o código dessa versão sob a mesma
licença.

Autor: John Lucky (Inova Tech). Projeto criado para a operação de uma rede de supermercados;
nomes de empresa, lojas, DVRs e endereços nesta versão pública são exemplos.
