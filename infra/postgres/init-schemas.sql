-- =============================================================================
-- AegisChain Central PostgreSQL 16 — Schema-per-Service Initialization
-- Mirrors ORIGIN ADR 0001:
--   * One central database (`aegis_db`) with strict logical schema isolation.
--   * Separate least-privilege runtime users (`*_usr`) and migration users (`*_migrator`).
--   * No runtime user can write to `core` (except `core_usr`) or touch another module's schema.
--   * Shared `core` views (created in Phase 1) MUST use `security_invoker = true, security_barrier = true`
--     with `FORCE ROW LEVEL SECURITY` on underlying tables.
-- =============================================================================

-- 1. Extensions
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- 2. Lock down default `public` schema
REVOKE CREATE ON SCHEMA public FROM PUBLIC;

-- 3. Create Service Schemas
CREATE SCHEMA IF NOT EXISTS core;
CREATE SCHEMA IF NOT EXISTS inventory;
CREATE SCHEMA IF NOT EXISTS procurement;
CREATE SCHEMA IF NOT EXISTS sales;
CREATE SCHEMA IF NOT EXISTS cms;
CREATE SCHEMA IF NOT EXISTS ems;
CREATE SCHEMA IF NOT EXISTS ai;

-- 4. Helper DO block to create migrator & runtime roles idempotently
DO $$
DECLARE
    svc TEXT;
    services TEXT[] := ARRAY['core', 'inventory', 'procurement', 'sales', 'cms', 'ems', 'ai'];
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

        -- Migration user (owns schema, runs DDL / Django or Alembic migrations)
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = mig_user) THEN
            EXECUTE format('CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE', mig_user, mig_pass);
        END IF;

        -- Runtime user (DML only, connection cap, 10s statement timeout)
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = rt_user) THEN
            EXECUTE format(
                'CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE CONNECTION LIMIT 30',
                rt_user, rt_pass
            );
        END IF;

        EXECUTE format('ALTER ROLE %I SET statement_timeout = ''10s''', rt_user);
        EXECUTE format('ALTER ROLE %I SET lock_timeout = ''2s''', mig_user);

        -- Assign schema ownership to migrator
        EXECUTE format('ALTER SCHEMA %I OWNER TO %I', svc, mig_user);

        -- Allow runtime user to connect to the database and use ONLY its own schema
        EXECUTE format('GRANT CONNECT ON DATABASE aegis_db TO %I, %I', rt_user, mig_user);
        EXECUTE format('GRANT USAGE ON SCHEMA %I TO %I', svc, rt_user);

        -- Default privileges: future tables/sequences created by migrator are DML-accessible by runtime user
        EXECUTE format(
            'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA %I GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO %I',
            mig_user, svc, rt_user
        );
        EXECUTE format(
            'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA %I GRANT USAGE, SELECT ON SEQUENCES TO %I',
            mig_user, svc, rt_user
        );

        -- Keep search_path strictly on the service's own schema (never include `core`!)
        -- so Django never resolves `core.django_migrations` when migrating a new service.
        -- Shared views & RLS helpers are always explicitly schema-qualified (`"core"."v_..."`).
        EXECUTE format('ALTER ROLE %I SET search_path = %I, public', rt_user, svc);
        EXECUTE format('ALTER ROLE %I SET search_path = %I, public', mig_user, svc);
        IF svc <> 'core' THEN
            -- Grant USAGE on `core` so runtime users can read approved versioned views (granted per-view in Phase 1)
            -- and migrators can reference `core.current_tenant_id()` in RLS policies.
            -- NOTE: No table-level grants on `core` are given here — zero cross-schema table access by default!
            EXECUTE format('GRANT USAGE ON SCHEMA core TO %I, %I', rt_user, mig_user);
        END IF;
    END LOOP;
END
$$;

-- 5. Helper function for fail-closed RLS policies (returns NULL if not set -> 0 rows matched)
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
