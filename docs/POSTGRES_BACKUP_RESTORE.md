# Postgres backup and restore (local Docker)

## Why this is needed

A project ZIP can include the whole repo root: code, migrations, templates, `media/`, and often `.env`. It does **not** include your Postgres data.

With Docker Compose, Postgres stores files in a **named volume** (`pgdata`), not in the project folder. On another machine, `docker compose up` creates a **new empty** database unless you restore a dump.

Companion expects Postgres in Docker when developing with Compose. SQLite (`db.sqlite3`) is only a fallback when `DATABASE_URL` is unset.

## Connection string

In `.env` (inside containers):

```env
DATABASE_URL=postgres://utas:utas@db:5432/utascompanion
```

Credentials match `docker-compose.yml` (`POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB`).

---

## Create a backup (sender)

From the project root, with the stack running.

**Windows PowerShell (recommended on this machine):**

```powershell
.\scripts\backup_postgres_db.ps1
```

**Git Bash / WSL / Linux / macOS:**

```bash
bash scripts/backup_postgres_db.sh
```

This writes:

- `backups/postgres/utascompanion_postgres_backup_<timestamp>.sql`
- `backups/postgres/utascompanion_postgres_backup_latest.sql` (copy of the latest run)

**Send the SQL file together with the project ZIP** (e.g. USB, secure file share). Do not commit dumps to git (`backups/` and `*.sql` are ignored).

Requirements:

- Docker Compose running
- `db` service up with your current data

---

## Restore on another machine (receiver)

### 1. Extract the project ZIP

Use the same layout as the sender (repo root with `docker-compose.yml`, `.env`, `media/`, etc.).

### 2. Place the SQL dump

Put the received file anywhere convenient, for example:

`backups/postgres/utascompanion_postgres_backup_latest.sql`

### 3. Confirm `.env`

Ensure `.env` includes:

```env
DATABASE_URL=postgres://utas:utas@db:5432/utascompanion
```

### 4. Run restore

From the project root.

**Windows PowerShell:**

```powershell
.\scripts\restore_postgres_db.ps1 backups\postgres\utascompanion_postgres_backup_latest.sql
```

**Git Bash / WSL / Linux / macOS:**

```bash
bash scripts/restore_postgres_db.sh backups/postgres/utascompanion_postgres_backup_latest.sql
```

The script will:

1. Warn that local Postgres data will be replaced
2. Require typing `yes` to continue
3. Run `docker compose down -v` (removes the old `pgdata` volume)
4. Start `db` and `redis`, wait for Postgres, import the SQL file
5. Start the full stack, run `manage.py check` and `migrate`

### 5. Verify

```bash
docker compose exec db psql -U utas -d utascompanion -c "SELECT count(*) FROM information_schema.tables WHERE table_schema='public';"
docker compose exec web python manage.py shell -c "from django.contrib.auth import get_user_model; print(get_user_model().objects.count())"
```

Open http://localhost:8000 and log in with accounts from the restored database.

---

## Notes

- Dumps may contain **real staff data**. Share only with trusted developers; treat like production-adjacent data.
- `media/` is separate from Postgres. If uploads matter for review, include `media/` in the ZIP (as you already do).
- Restore uses `docker compose down -v`, which deletes **all** local Docker volumes for this project on that machine. Only run on a dev copy you intend to overwrite.
