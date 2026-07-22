# DEV-POSTGRES-BACKUP-H1 — Export local Docker Postgres (Windows PowerShell).
$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$BackupDir = Join-Path $ProjectRoot "backups\postgres"
$Timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$DumpFile = Join-Path $BackupDir "utascompanion_postgres_backup_$Timestamp.sql"
$LatestFile = Join-Path $BackupDir "utascompanion_postgres_backup_latest.sql"

New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null
Set-Location $ProjectRoot

$null = docker compose exec -T db pg_isready -U utas -d utascompanion 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Error "Postgres service 'db' is not ready. Start it with: docker compose up -d db"
}

Write-Host "Creating Postgres dump..."
docker compose exec -T db pg_dump `
    -U utas `
    -d utascompanion `
    --clean `
    --if-exists `
    --no-owner `
    --no-privileges `
    | Out-File -FilePath $DumpFile -Encoding ascii

Copy-Item -Path $DumpFile -Destination $LatestFile -Force

Write-Host ""
Write-Host "Backup complete."
Write-Host "  Timestamped: $DumpFile"
Write-Host "  Latest copy: $LatestFile"
Write-Host ""
Write-Host "Send this SQL file together with the project ZIP."
