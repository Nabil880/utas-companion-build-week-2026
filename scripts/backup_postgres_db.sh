#!/usr/bin/env bash
# DEV-POSTGRES-BACKUP-H1 — Export local Docker Postgres to a shareable SQL file.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
BACKUP_DIR="${PROJECT_ROOT}/backups/postgres"
TIMESTAMP="$(date +%Y%m%d_%H%M%S)"
DUMP_FILE="${BACKUP_DIR}/utascompanion_postgres_backup_${TIMESTAMP}.sql"
LATEST_FILE="${BACKUP_DIR}/utascompanion_postgres_backup_latest.sql"

mkdir -p "${BACKUP_DIR}"

cd "${PROJECT_ROOT}"

if ! docker compose exec -T db pg_isready -U utas -d utascompanion >/dev/null 2>&1; then
  echo "Error: Postgres service 'db' is not ready. Start it with: docker compose up -d db" >&2
  exit 1
fi

echo "Creating Postgres dump..."
docker compose exec -T db pg_dump \
  -U utas \
  -d utascompanion \
  --clean \
  --if-exists \
  --no-owner \
  --no-privileges \
  > "${DUMP_FILE}"

cp "${DUMP_FILE}" "${LATEST_FILE}"

echo ""
echo "Backup complete."
echo "  Timestamped: ${DUMP_FILE}"
echo "  Latest copy: ${LATEST_FILE}"
echo ""
echo "Send this SQL file together with the project ZIP."
