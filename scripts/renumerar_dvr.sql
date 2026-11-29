-- Renumera um DVR (e tudo que aponta para ele) numa transação só.
-- Uso: psql -v de=2 -v para=5 -f renumerar_dvr.sql   (como superusuário, banco dvrweb)
-- Motivo: o TV'sWEB guarda dvr_id nos mosaicos; o v2 precisa do mesmo id do v1.
\set ON_ERROR_STOP on
BEGIN;
SELECT set_config('renumerar.de', :'de', true), set_config('renumerar.para', :'para', true);
DO $$
DECLARE
    de int := current_setting('renumerar.de')::int;
    para int := current_setting('renumerar.para')::int;
    cols text;
    ip_original text;
BEGIN
    IF EXISTS (SELECT 1 FROM dvrweb.dvrs WHERE id = para) THEN
        RAISE EXCEPTION 'já existe DVR com id %', para;
    END IF;
    SELECT ip INTO ip_original FROM dvrweb.dvrs WHERE id = de;
    IF ip_original IS NULL THEN
        RAISE EXCEPTION 'DVR % não existe', de;
    END IF;
    SELECT string_agg(quote_ident(column_name), ',') INTO cols
      FROM information_schema.columns
     WHERE table_schema = 'dvrweb' AND table_name = 'dvrs' AND column_name NOT IN ('id', 'ip');
    -- cópia com ip provisório (ip+porta é único), filhos passam para a cópia, apaga o antigo
    EXECUTE format('INSERT INTO dvrweb.dvrs (id, ip, %s) SELECT %s, %L, %s FROM dvrweb.dvrs WHERE id = %s',
                   cols, para, 'renumerando', cols, de);
    UPDATE dvrweb.cameras      SET dvr_id = para WHERE dvr_id = de;
    UPDATE dvrweb.hdds         SET dvr_id = para WHERE dvr_id = de;
    UPDATE dvrweb.hdd_leituras SET dvr_id = para WHERE dvr_id = de;
    UPDATE dvrweb.incidentes   SET dvr_id = para WHERE dvr_id = de;
    DELETE FROM dvrweb.dvrs WHERE id = de;
    UPDATE dvrweb.dvrs SET ip = ip_original WHERE id = para;
    PERFORM setval(pg_get_serial_sequence('dvrweb.dvrs', 'id'), GREATEST((SELECT max(id) FROM dvrweb.dvrs), 1));
    RAISE NOTICE 'DVR % renumerado para %', de, para;
END $$;
COMMIT;
