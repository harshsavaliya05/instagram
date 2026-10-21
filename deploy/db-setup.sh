#!/bin/sh
# One-shot Postgres role/bootstrap job for the Docker stack.
#
# Runs as the Postgres admin only long enough to:
#   * create a schema-owner role (insta_migrator) and an API role (insta_app),
#   * move existing tables/sequences to the schema owner,
#   * prepare an append-only audit trail for lock-row changes.
# The post-migration finalize step grants API DML (without DELETE/DDL on the
# lock tables) and installs the triggers, because those tables do not exist yet
# on a fresh volume.
#
# It is idempotent and safe to run on an existing db_data volume. The API
# container never receives the admin or migrator password.
set -eu

: "${POSTGRES_DB:?POSTGRES_DB is required}"
: "${POSTGRES_USER:?POSTGRES_USER is required}"
: "${POSTGRES_PASSWORD:?POSTGRES_PASSWORD is required}"
: "${DB_APP_PASSWORD:?DB_APP_PASSWORD is required}"
: "${DB_MIGRATOR_PASSWORD:?DB_MIGRATOR_PASSWORD is required}"

export PGPASSWORD="$POSTGRES_PASSWORD"
PGHOST="${PGHOST:-db}"

psql \
  --host "$PGHOST" \
  --username "$POSTGRES_USER" \
  --dbname "$POSTGRES_DB" \
  --set ON_ERROR_STOP=1 \
  --set app_pw="$DB_APP_PASSWORD" \
  --set migrator_pw="$DB_MIGRATOR_PASSWORD" <<'SQL'
-- Two login roles with deliberately different jobs:
--   insta_migrator owns the schema and runs migrations/seeding.
--   insta_app is the only credential the API container gets.
SELECT format('CREATE ROLE insta_migrator LOGIN PASSWORD %L', :'migrator_pw')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'insta_migrator') \gexec
SELECT format('CREATE ROLE insta_app LOGIN PASSWORD %L', :'app_pw')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'insta_app') \gexec

ALTER ROLE insta_migrator WITH LOGIN PASSWORD :'migrator_pw'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
ALTER ROLE insta_app WITH LOGIN PASSWORD :'app_pw'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;

SELECT format('GRANT CONNECT ON DATABASE %I TO insta_migrator, insta_app', current_database()) \gexec
GRANT USAGE, CREATE ON SCHEMA public TO insta_migrator;
GRANT USAGE ON SCHEMA public TO insta_app;

-- security_audit is written only by the SECURITY DEFINER trigger. The API
-- role gets no direct access, so a SQL-injection bug cannot rewrite history.
CREATE TABLE IF NOT EXISTS public.security_audit (
    id BIGSERIAL PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    table_name TEXT NOT NULL,
    action TEXT NOT NULL,
    row_key TEXT,
    actor TEXT NOT NULL DEFAULT current_user,
    detail JSONB
);
CREATE INDEX IF NOT EXISTS security_audit_created_idx
    ON public.security_audit (created_at);
CREATE INDEX IF NOT EXISTS security_audit_table_idx
    ON public.security_audit (table_name, created_at);

CREATE OR REPLACE FUNCTION public.audit_lock_change()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    payload jsonb;
BEGIN
    payload := CASE WHEN TG_OP = 'DELETE' THEN to_jsonb(OLD) ELSE to_jsonb(NEW) END;
    INSERT INTO public.security_audit (table_name, action, row_key, actor, detail)
    VALUES (
        TG_TABLE_NAME,
        TG_OP,
        COALESCE(payload ->> 'key', payload ->> 'ip'),
        session_user,
        payload
    );
    RETURN COALESCE(NEW, OLD);
END;
$$;

-- Move pre-existing tables to the migration owner. Existing deployments
-- upgrade in place; new tables are created by the migrate container as this
-- same owner, so the API role never needs DDL.
DO $$
DECLARE r record;
BEGIN
    FOR r IN
        SELECT tablename FROM pg_tables
        WHERE schemaname = 'public' AND tableowner <> 'insta_migrator'
    LOOP
        EXECUTE format('ALTER TABLE public.%I OWNER TO insta_migrator', r.tablename);
    END LOOP;
    FOR r IN
        SELECT sequencename FROM pg_sequences
        WHERE schemaname = 'public' AND sequenceowner <> 'insta_migrator'
    LOOP
        EXECUTE format('ALTER SEQUENCE public.%I OWNER TO insta_migrator', r.sequencename);
    END LOOP;
END $$;

ALTER TABLE public.security_audit OWNER TO insta_migrator;
ALTER SEQUENCE public.security_audit_id_seq OWNER TO insta_migrator;
ALTER FUNCTION public.audit_lock_change() OWNER TO insta_migrator;

-- Future tables created by the migrate role are usable by the API, but only
-- with DML (never ownership/DDL). The post-migration finalize step applies the
-- same grants to tables that already exist and installs the lock triggers.
ALTER DEFAULT PRIVILEGES FOR ROLE insta_migrator IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO insta_app;
ALTER DEFAULT PRIVILEGES FOR ROLE insta_migrator IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO insta_app;

SQL

echo "Database roles and lock-audit function are ready."
