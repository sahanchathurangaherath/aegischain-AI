-- =============================================================================
-- Step 2.1: Fail-Closed FORCE ROW LEVEL SECURITY on all `cms.*` tables
-- Run as `cms_migrator` immediately after `manage.py migrate`
-- =============================================================================

DO $$
DECLARE tbl TEXT;
BEGIN
    FOREACH tbl IN ARRAY ARRAY[
        'fabric_rolls',
        'roll_inspections',
        'roll_ledger',
        'markers',
        'cut_orders',
        'lay_qc_inspections',
        'cut_panel_qc',
        'recut_requests',
        'cut_bundles',
        'outbox_events'
    ] LOOP
        EXECUTE format('ALTER TABLE cms.%I ENABLE ROW LEVEL SECURITY', tbl);
        EXECUTE format('ALTER TABLE cms.%I FORCE ROW LEVEL SECURITY', tbl);
        EXECUTE format('DROP POLICY IF EXISTS tenant_iso_%I ON cms.%I', tbl, tbl);
        EXECUTE format(
            'CREATE POLICY tenant_iso_%I ON cms.%I USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id())',
            tbl, tbl
        );
    END LOOP;
END $$;
