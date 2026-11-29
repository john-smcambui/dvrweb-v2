from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, text

from app import models  # noqa: F401 — registra as tabelas no metadata
from app.core.config import settings
from app.db.sessao import SCHEMA, Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def include_name(name, type_, parent_names):
    if type_ == "schema":
        return name == SCHEMA
    return True


def run_migrations_online() -> None:
    # search_path=public na conexão: o SQLAlchemy guarda o schema padrão ao conectar. Com
    # "dvrweb" como padrão (configuração do usuário no banco) o autogenerate não casa as
    # tabelas dvrweb.* do modelo com as do banco e acha que elas não existem.
    engine = create_engine(settings.database_url, connect_args={"options": "-csearch_path=public"})
    with engine.connect() as conn:
        # Uma migração por vez, mesmo que dois containers subam juntos.
        conn.execute(text("SELECT pg_advisory_lock(hashtext('dvrweb_alembic'))"))
        context.configure(
            connection=conn,
            target_metadata=target_metadata,
            include_schemas=True,
            include_name=include_name,
            version_table_schema=SCHEMA,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()
        conn.execute(text("SELECT pg_advisory_unlock(hashtext('dvrweb_alembic'))"))
        conn.commit()


run_migrations_online()
