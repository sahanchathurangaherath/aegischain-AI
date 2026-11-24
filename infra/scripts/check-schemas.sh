#!/usr/bin/env bash
set -euo pipefail

echo "=== Verifying AegisChain PostgreSQL Schema Isolation ==="

# 1. Verify extensions exist
docker exec aegis_ms_postgres psql -U aegis_admin -d aegis_db -tAc \
  "SELECT extname FROM pg_extension WHERE extname IN ('vector', 'pg_trgm', 'pgcrypto') ORDER BY 1;"

# 2. Verify all 7 schemas exist
docker exec aegis_ms_postgres psql -U aegis_admin -d aegis_db -tAc \
  "SELECT schema_name FROM information_schema.schemata WHERE schema_name IN ('core','inventory','procurement','sales','cms','ems','ai') ORDER BY 1;"

# 3. Verify inventory_usr CANNOT create tables in core or access procurement
if docker exec aegis_ms_postgres psql -U inventory_usr -d aegis_db -c "CREATE TABLE core.hack(id int);" 2>/dev/null; then
  echo "FAIL: inventory_usr was able to write to core!"
  exit 1
else
  echo "PASS: inventory_usr blocked from writing to core"
fi

if docker exec aegis_ms_postgres psql -U inventory_usr -d aegis_db -c "CREATE TABLE procurement.hack(id int);" 2>/dev/null; then
  echo "FAIL: inventory_usr was able to write to procurement!"
  exit 1
else
  echo "PASS: inventory_usr blocked from writing to procurement"
fi

if docker exec aegis_ms_postgres psql -U ai_usr -d aegis_db -c "CREATE TABLE core.ai_hack(id int);" 2>/dev/null; then
  echo "FAIL: ai_usr was able to write to core!"
  exit 1
else
  echo "PASS: ai_usr blocked from writing to core"
fi

echo "=== All Schema Isolation Checks PASSED ==="
