-- =============================================================================
-- AegisChain Central PostgreSQL 16 — Schema-per-Service Initialization
-- Mirrors ORIGIN ADR 0001: core, cms, ems, ai
-- =============================================================================

-- 1. Extensions
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- 2. Lock down default `public` schema
REVOKE CREATE ON SCHEMA public FROM PUBLIC;

-- 3. Create ORIGIN Service Schemas
CREATE SCHEMA IF NOT EXISTS core;
CREATE SCHEMA IF NOT EXISTS cms;
CREATE SCHEMA IF NOT EXISTS ems;
CREATE SCHEMA IF NOT EXISTS ai;

-- 4. Create migrator & least-privilege runtime roles idempotently
DO $$
DECLARE
    svc TEXT;
    services TEXT[] := ARRAY['core', 'cms', 'ems', 'ai'];
    rt_user TEXT;
    mig_user TEXT;
    rt_pass TEXT;
    mig_pass TEXT;
BEGIN
    FOREACH svc IN ARRAY services LOOP
        rt_user  := svc || '_usr';
        mig_user := svc || '_migrator';
        rt_pass  := svc || '_usr_dev_pass';
        mig_pass := svc || '_migrator_dev_pass';

        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = mig_user) THEN
            EXECUTE format('CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE', mig_user, mig_pass);
        END IF;

        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = rt_user) THEN
            EXECUTE format(
                'CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE CONNECTION LIMIT 30',
                rt_user, rt_pass
            );
        END IF;

        EXECUTE format('ALTER ROLE %I SET statement_timeout = ''10s''', rt_user);
        EXECUTE format('ALTER ROLE %I SET lock_timeout = ''2s''', mig_user);

        EXECUTE format('ALTER SCHEMA %I OWNER TO %I', svc, mig_user);
        EXECUTE format('GRANT CONNECT ON DATABASE aegis_db TO %I, %I', rt_user, mig_user);
        EXECUTE format('GRANT USAGE ON SCHEMA %I TO %I', svc, rt_user);

        EXECUTE format(
            'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA %I GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO %I',
            mig_user, svc, rt_user
        );
        EXECUTE format(
            'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA %I GRANT USAGE, SELECT ON SEQUENCES TO %I',
            mig_user, svc, rt_user
        );

        EXECUTE format('ALTER ROLE %I SET search_path = %I, public', rt_user, svc);
        EXECUTE format('ALTER ROLE %I SET search_path = %I, public', mig_user, svc);

        IF svc <> 'core' THEN
            EXECUTE format('GRANT USAGE ON SCHEMA core TO %I, %I', rt_user, mig_user);
        END IF;
    END LOOP;
END
$$;

-- 5. Fail-closed RLS helper functions (NULL if unset -> 0 rows matched)
CREATE OR REPLACE FUNCTION core.current_tenant_id() RETURNS uuid AS $$
BEGIN
    RETURN NULLIF(current_setting('app.tenant_id', true), '')::uuid;
EXCEPTION WHEN invalid_text_representation THEN
    RETURN NULL;
END;
$$ LANGUAGE plpgsql STABLE;

CREATE OR REPLACE FUNCTION core.current_branch_id() RETURNS uuid AS $$
BEGIN
    RETURN NULLIF(current_setting('app.branch_id', true), '')::uuid;
EXCEPTION WHEN invalid_text_representation THEN
    RETURN NULL;
END;
$$ LANGUAGE plpgsql STABLE;

GRANT EXECUTE ON FUNCTION core.current_tenant_id() TO PUBLIC;
GRANT EXECUTE ON FUNCTION core.current_branch_id() TO PUBLIC;
