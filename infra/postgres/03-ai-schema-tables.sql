-- =============================================================================
-- Step 1.5: AI Schema Tables (`ai.*`) with Fail-Closed FORCE ROW LEVEL SECURITY
-- Safe in both `/docker-entrypoint-initdb.d/` (as aegis_admin) and manual runs
-- =============================================================================

SET ROLE ai_migrator;

CREATE TABLE IF NOT EXISTS ai.processed_events (
    event_id UUID PRIMARY KEY,
    event_type VARCHAR(128) NOT NULL,
    processed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS ai.assessments (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL,
    branch_id UUID,
    event_id UUID NOT NULL,
    agent_name VARCHAR(64) NOT NULL,
    risk_level VARCHAR(16) NOT NULL,
    escalated BOOLEAN NOT NULL DEFAULT FALSE,
    findings JSONB NOT NULL DEFAULT '{}'::jsonb,
    recommendations JSONB NOT NULL DEFAULT '[]'::jsonb,
    model_version VARCHAR(64) NOT NULL DEFAULT 'reflex-v1',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS ai.deliberations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL,
    branch_id UUID,
    user_id UUID,
    question TEXT NOT NULL,
    conclusion TEXT NOT NULL,
    citations JSONB NOT NULL DEFAULT '[]'::jsonb,
    model_name VARCHAR(64) NOT NULL DEFAULT 'local-reflex',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS ai.approval_requests (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL,
    branch_id UUID,
    deliberation_id UUID REFERENCES ai.deliberations(id) ON DELETE CASCADE,
    target_service VARCHAR(64) NOT NULL,
    proposed_action JSONB NOT NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'pending',
    decided_by UUID,
    decided_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE ai.approval_requests ADD COLUMN IF NOT EXISTS agent_name VARCHAR(64) NOT NULL DEFAULT 'aegis_supervisor';
ALTER TABLE ai.approval_requests ADD COLUMN IF NOT EXISTS severity VARCHAR(16) NOT NULL DEFAULT 'MEDIUM';
ALTER TABLE ai.approval_requests ADD COLUMN IF NOT EXISTS target_resource_id VARCHAR(128);
ALTER TABLE ai.approval_requests ADD COLUMN IF NOT EXISTS target_resource_version INTEGER;
ALTER TABLE ai.approval_requests ADD COLUMN IF NOT EXISTS required_approver_role VARCHAR(64) NOT NULL DEFAULT 'cutting_supervisor';
ALTER TABLE ai.approval_requests ADD COLUMN IF NOT EXISTS decision_notes TEXT NOT NULL DEFAULT '';

CREATE TABLE IF NOT EXISTS ai.llm_usage_ledger (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL,
    branch_id UUID,
    user_id UUID,
    model_name VARCHAR(64) NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    correlation_id VARCHAR(128),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS ai.doc_chunks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL,
    source_name VARCHAR(255) NOT NULL,
    chunk_text TEXT NOT NULL,
    embedding vector(384),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

DO $$
DECLARE tbl TEXT;
BEGIN
    FOREACH tbl IN ARRAY ARRAY['assessments', 'deliberations', 'approval_requests', 'llm_usage_ledger', 'doc_chunks'] LOOP
        EXECUTE format('ALTER TABLE ai.%I ENABLE ROW LEVEL SECURITY', tbl);
        EXECUTE format('ALTER TABLE ai.%I FORCE ROW LEVEL SECURITY', tbl);
        EXECUTE format('DROP POLICY IF EXISTS tenant_iso_%I ON ai.%I', tbl, tbl);
        EXECUTE format(
            'CREATE POLICY tenant_iso_%I ON ai.%I USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id())',
            tbl, tbl
        );
    END LOOP;
END $$;

RESET ROLE;
