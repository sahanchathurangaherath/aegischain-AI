-- =============================================================================
-- Step 1.4: Fail-Closed FORCE ROW LEVEL SECURITY + Versioned Order Book Views
-- =============================================================================

-- 1. Enable fail-closed FORCE ROW LEVEL SECURITY on core.order_book_entries
ALTER TABLE core.order_book_entries ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.order_book_entries FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS tenant_isolation_order_book ON core.order_book_entries;
CREATE POLICY tenant_isolation_order_book ON core.order_book_entries
    USING (tenant_id = core.current_tenant_id())
    WITH CHECK (tenant_id = core.current_tenant_id());

-- 2. CMS read-only view (size_matrix + fabric_code; NO unit_fob_usd)
CREATE OR REPLACE VIEW core.v_order_book_cms_v1
WITH (security_invoker = true, security_barrier = true) AS
SELECT
    id, tenant_id, branch_id, sales_order_no, po_number,
    buyer_name, style_code, color_name, fabric_code,
    size_matrix, total_qty, ex_factory_date
FROM core.order_book_entries;

-- 3. EMS read-only view (has_graphic + total_qty; NO fabric_code, NO size_matrix, NO unit_fob_usd)
CREATE OR REPLACE VIEW core.v_order_book_ems_v1
WITH (security_invoker = true, security_barrier = true) AS
SELECT
    id, tenant_id, branch_id, sales_order_no, po_number,
    buyer_name, style_code, color_name,
    total_qty, has_graphic, ex_factory_date
FROM core.order_book_entries;

-- 4. Strict column-level privileges (blocks unit_fob_usd even on direct table queries!)
REVOKE ALL ON core.order_book_entries FROM cms_usr, ems_usr, ai_usr;

GRANT SELECT (
    id, tenant_id, branch_id, sales_order_no, po_number,
    buyer_name, style_code, color_name, fabric_code,
    size_matrix, total_qty, ex_factory_date
) ON core.order_book_entries TO cms_usr, ai_usr;

GRANT SELECT (
    id, tenant_id, branch_id, sales_order_no, po_number,
    buyer_name, style_code, color_name,
    total_qty, has_graphic, ex_factory_date
) ON core.order_book_entries TO ems_usr, ai_usr;

GRANT SELECT ON core.v_order_book_cms_v1 TO core_usr, cms_usr, ai_usr;
GRANT SELECT ON core.v_order_book_ems_v1 TO core_usr, cms_usr, ai_usr;
