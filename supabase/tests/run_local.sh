#!/usr/bin/env bash
# Roda migrations + testes num Postgres local descartável.
# Uso: DB=postgres://... ./supabase/tests/run_local.sh   (padrão: banco local "shiftflow_test")
set -euo pipefail
cd "$(dirname "$0")/.."
DB_NAME=${DB_NAME:-shiftflow_test}
dropdb --if-exists "$DB_NAME" && createdb "$DB_NAME"
psql -q -v ON_ERROR_STOP=1 -d "$DB_NAME" -f tests/00_supabase_stub.sql
for f in migrations/*.sql; do psql -q -v ON_ERROR_STOP=1 -d "$DB_NAME" -f "$f"; done
psql -v ON_ERROR_STOP=1 -d "$DB_NAME" -f tests/10_rls_isolation_test.sql
