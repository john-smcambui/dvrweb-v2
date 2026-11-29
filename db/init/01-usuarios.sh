#!/bin/sh
# Roda UMA vez, na criação do volume do banco (docker-entrypoint-initdb.d).
# Cria os três usuários do DVRweb v2 e o schema "dvrweb". Nenhum deles é superusuário.
#
#   dvrweb_migrations  dono do schema: só ele cria/altera tabelas (Alembic)
#   dvrweb_app         a aplicação: lê e grava dados, não altera estrutura
#   dvrweb_leitura     relatórios/consultas: só SELECT
#
# A senha do superusuário "postgres" só existe dentro deste container.
set -eu

ler() { tr -d '\n' < "/run/secrets/$1"; }
MIG_PASS="$(ler pg_migrations_password)"
APP_PASS="$(ler pg_app_password)"
RO_PASS="$(ler pg_readonly_password)"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v mig_pass="$MIG_PASS" -v app_pass="$APP_PASS" -v ro_pass="$RO_PASS" <<'SQL'
CREATE ROLE dvrweb_migrations LOGIN PASSWORD :'mig_pass' NOSUPERUSER NOCREATEDB NOCREATEROLE;
CREATE ROLE dvrweb_app        LOGIN PASSWORD :'app_pass' NOSUPERUSER NOCREATEDB NOCREATEROLE;
CREATE ROLE dvrweb_leitura    LOGIN PASSWORD :'ro_pass'  NOSUPERUSER NOCREATEDB NOCREATEROLE;

-- Ninguém além dos três (e do superusuário) conecta neste banco.
REVOKE ALL ON DATABASE dvrweb FROM PUBLIC;
GRANT CONNECT ON DATABASE dvrweb TO dvrweb_migrations, dvrweb_app, dvrweb_leitura;

-- Os bancos padrão do Postgres também ficam fechados para os usuários da aplicação.
REVOKE CONNECT ON DATABASE postgres FROM PUBLIC;
REVOKE CONNECT ON DATABASE template1 FROM PUBLIC;

-- O schema "public" fica inutilizável: tudo mora em "dvrweb".
REVOKE ALL ON SCHEMA public FROM PUBLIC;

CREATE SCHEMA dvrweb AUTHORIZATION dvrweb_migrations;
GRANT USAGE ON SCHEMA dvrweb TO dvrweb_app, dvrweb_leitura;

-- Permissões das tabelas que o dvrweb_migrations criar daqui pra frente.
ALTER DEFAULT PRIVILEGES FOR ROLE dvrweb_migrations IN SCHEMA dvrweb
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO dvrweb_app;
ALTER DEFAULT PRIVILEGES FOR ROLE dvrweb_migrations IN SCHEMA dvrweb
  GRANT USAGE, SELECT ON SEQUENCES TO dvrweb_app;
ALTER DEFAULT PRIVILEGES FOR ROLE dvrweb_migrations IN SCHEMA dvrweb
  GRANT SELECT ON TABLES TO dvrweb_leitura;

ALTER ROLE dvrweb_migrations SET search_path = dvrweb;
ALTER ROLE dvrweb_app        SET search_path = dvrweb;
ALTER ROLE dvrweb_leitura    SET search_path = dvrweb;
SQL
