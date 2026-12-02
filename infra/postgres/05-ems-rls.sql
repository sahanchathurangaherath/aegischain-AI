-- =============================================================================
-- Step 2.2: Fail-Closed FORCE ROW LEVEL SECURITY on all `ems.*` tables
-- Run as `ems_migrator` immediately after `manage.py migrate`
-- =============================================================================

DO $$
DECLARE tbl TEXT;
BEGIN
    FOREACH tbl IN ARRAY ARRAY[
        'ems_vendors',
        'emb_templates',
        'ems_developments',
        'sending_plans',
        'supplier_wip_bundles',
        'ems_mobile_scans',
        'receive_grns',
        'ems_qc_inspections',
        'outbox_events'
    ] LOOP
        EXECUTE format('ALTER TABLE ems.%I ENABLE ROW LEVEL SECURITY', tbl);
        EXECUTE format('ALTER TABLE ems.%I FORCE ROW LEVEL SECURITY', tbl);
        EXECUTE format('DROP POLICY IF EXISTS tenant_iso_%I ON ems.%I', tbl, tbl);
        EXECUTE format(
            'CREATE POLICY tenant_iso_%I ON ems.%I USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id())',
            tbl, tbl
        );
    END LOOP;
END $$;
