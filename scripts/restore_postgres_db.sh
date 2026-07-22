#!/usr/bin/env bash
# DEV-POSTGRES-BACKUP-H1 — Restore local Docker Postgres from a SQL dump file.
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 <path-to-backup.sql>" >&2
  echo "Example: $0 backups/postgres/utascompanion_postgres_backup_latest.sql" >&2
  exit 1
fi

SQL_FILE="$1"
if [[ ! -f "${SQL_FILE}" ]]; then
  echo "Error: SQL file not found: ${SQL_FILE}" >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

cd "${PROJECT_ROOT}"

SQL_FILE="$(cd "$(dirname "${SQL_FILE}")" && pwd)/$(basename "${SQL_FILE}")"

echo "WARNING: This will replace ALL data in the local Docker Postgres volume (pgdata)."
echo "  SQL file: ${SQL_FILE}"
echo ""
read -r -p "Type 'yes' to continue: " CONFIRM
if [[ "${CONFIRM}" != "yes" ]]; then
  echo "Restore cancelled."
  exit 1
fi

echo "Stopping stack and removing volumes..."
docker compose down -v

echo "Starting database and Redis..."
docker compose up -d db redis

echo "Waiting for Postgres to accept connections..."
TRIES=0
until docker compose exec -T db pg_isready -U utas -d utascompanion >/dev/null 2>&1; do
  TRIES=$((TRIES + 1))
  if [[ ${TRIES} -gt 60 ]]; then
    echo "Error: Postgres did not become ready in time." >&2
    exit 1
  fi
  sleep 1
done

echo "Restoring SQL dump..."
docker compose exec -T db psql -U utas -d utascompanion < "${SQL_FILE}"

echo "Starting full stack..."
docker compose up -d --build

echo "Running Django check and migrate..."
docker compose exec web python manage.py check
docker compose exec web python manage.py migrate

echo ""
echo "Restore complete."
echo ""
echo "Verify with:"
echo "  docker compose exec db psql -U utas -d utascompanion -c \"SELECT count(*) FROM information_schema.tables WHERE table_schema='public';\""
echo "  docker compose exec web python manage.py shell -c \"from django.contrib.auth import get_user_model; print(get_user_model().objects.count())\""
