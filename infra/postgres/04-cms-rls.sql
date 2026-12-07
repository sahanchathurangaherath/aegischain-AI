-- =============================================================================
-- Fail-Closed FORCE ROW LEVEL SECURITY on all `cms.*` tables
-- Run as `cms_migrator` immediately after `manage.py migrate`
-- =============================================================================

DO $$
DECLARE tbl TEXT;
BEGIN
    FOREACH tbl IN ARRAY ARRAY[
        'fabric_pools',
        'fabric_allocations',
        'fabric_rolls',
        'roll_inspections',
        'roll_ledger',
        'markers',
        'marker_points',
        'marker_ratios',
        'mini_markers',
        'cutting_tables',
        'plant_holidays',
        'table_day_overrides',
        'order_clubs',
        'order_club_members',
        'cut_orders',
        'cuts',
        'cut_dockets',
        'cut_docket_segments',
        'lay_sheets',
        'lay_sheet_roll_lines',
        'cost_comparisons',
        'lay_qc_inspections',
        'lay_executions',
        'variance_records',
        'reoptimization_runs',
        'cut_batches',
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
