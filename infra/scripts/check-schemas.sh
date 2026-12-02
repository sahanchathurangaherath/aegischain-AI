#!/usr/bin/env bash
set -euo pipefail

echo "=== Verifying AegisChain ORIGIN Schema & Column Isolation ==="

docker exec aegis_ms_postgres psql -U aegis_admin -d aegis_db -tAc \
  "SELECT extname FROM pg_extension WHERE extname IN ('vector', 'pg_trgm', 'pgcrypto') ORDER BY 1;"

docker exec aegis_ms_postgres psql -U aegis_admin -d aegis_db -tAc \
  "SELECT schema_name FROM information_schema.schemata WHERE schema_name IN ('core','cms','ems','ai') ORDER BY 1;"

if docker exec aegis_ms_postgres psql -U cms_usr -d aegis_db -c "CREATE TABLE core.hack(id int);" 2>/dev/null; then
  echo "FAIL: cms_usr was able to write to core!"
  exit 1
else
  echo "PASS: cms_usr blocked from writing to core"
fi

if docker exec aegis_ms_postgres psql -U cms_usr -d aegis_db -c "SELECT 1 FROM ems.ems_vendors LIMIT 1;" 2>/dev/null; then
  echo "FAIL: cms_usr was able to read ems!"
  exit 1
else
  echo "PASS: cms_usr blocked from accessing ems schema"
fi

FOB_LEAK=$(docker exec aegis_ms_postgres psql -U aegis_admin -d aegis_db -tAc \
  "SELECT has_column_privilege('cms_usr', 'core.order_book_entries', 'unit_fob_usd', 'SELECT');" | tr -d '\r')
if [ "$FOB_LEAK" = "t" ]; then
  echo "FAIL: cms_usr can still read core.order_book_entries.unit_fob_usd!"
  exit 1
else
  echo "PASS: cms_usr strictly blocked from reading commercial unit_fob_usd"
fi

echo "=== All Schema & Column Isolation Checks PASSED ==="
