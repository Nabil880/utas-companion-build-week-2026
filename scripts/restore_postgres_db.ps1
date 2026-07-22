# DEV-POSTGRES-BACKUP-H1 — Restore local Docker Postgres (Windows PowerShell).
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [string]$SqlFile
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path -LiteralPath $SqlFile)) {
    Write-Error "SQL file not found: $SqlFile"
}

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$SqlFile = (Resolve-Path -LiteralPath $SqlFile).Path

Set-Location $ProjectRoot

Write-Host "WARNING: This will replace ALL data in the local Docker Postgres volume (pgdata)."
Write-Host "  SQL file: $SqlFile"
Write-Host ""
$Confirm = Read-Host "Type 'yes' to continue"
if ($Confirm -ne "yes") {
    Write-Host "Restore cancelled."
    exit 1
}

Write-Host "Stopping stack and removing volumes..."
docker compose down -v

Write-Host "Starting database and Redis..."
docker compose up -d db redis

Write-Host "Waiting for Postgres to accept connections..."
$Ready = $false
for ($i = 0; $i -lt 60; $i++) {
    $null = docker compose exec -T db pg_isready -U utas -d utascompanion 2>$null
    if ($LASTEXITCODE -eq 0) {
        $Ready = $true
        break
    }
    Start-Sleep -Seconds 1
}
if (-not $Ready) {
    Write-Error "Postgres did not become ready in time."
}

Write-Host "Restoring SQL dump..."
Get-Content -LiteralPath $SqlFile -Raw | docker compose exec -T db psql -U utas -d utascompanion

Write-Host "Starting full stack..."
docker compose up -d --build

Write-Host "Running Django check and migrate..."
docker compose exec web python manage.py check
docker compose exec web python manage.py migrate

Write-Host ""
Write-Host "Restore complete."
Write-Host ""
Write-Host "Verify with:"
Write-Host '  docker compose exec db psql -U utas -d utascompanion -c "SELECT count(*) FROM information_schema.tables WHERE table_schema=''public'';"'
Write-Host '  docker compose exec web python manage.py shell -c "from django.contrib.auth import get_user_model; print(get_user_model().objects.count())"'
