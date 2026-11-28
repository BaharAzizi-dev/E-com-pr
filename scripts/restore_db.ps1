# Restore a custom-format PostgreSQL backup made by backup_db.ps1.
# Usage (safe scratch restore):
#   .\scripts\restore_db.ps1 -BackupFile .\backups\file.dump `
#       -TargetDatabase dorm_marketplace_restore_test -CreateDatabase -Recreate
#
# Restoring over the configured database is refused unless -Force is passed.
# The password is passed through PGPASSWORD and is never printed.

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$BackupFile,
    [Parameter(Mandatory = $true)][string]$TargetDatabase,
    [switch]$CreateDatabase,
    [switch]$Recreate,
    [switch]$Force,
    [string]$HostName = '',
    [string]$Port = '',
    [string]$User = ''
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '_db_common.ps1')

$projectRoot = Split-Path -Parent $PSScriptRoot
$config = Get-DbConfig -ProjectRoot $projectRoot

if (-not $HostName) { $HostName = $config.Host }
if (-not $Port) { $Port = $config.Port }
if (-not $User) { $User = $config.User }

if (-not (Test-Path -LiteralPath $BackupFile)) {
    throw "Backup file not found: $BackupFile"
}
if ($TargetDatabase -notmatch '^[A-Za-z_][A-Za-z0-9_]*$') {
    throw "Unsafe database name: $TargetDatabase"
}
if ($TargetDatabase -eq $config.Name -and -not $Force) {
    throw "Refusing to restore over the configured database '$($config.Name)' without -Force. Use -TargetDatabase for a scratch database."
}

Assert-Command -Name 'pg_restore'
if ($CreateDatabase) {
    Assert-Command -Name 'createdb'
    if ($Recreate) { Assert-Command -Name 'dropdb' }
}

$previousPassword = $env:PGPASSWORD
try {
    Set-PgPassword -Password $config.Password

    if ($CreateDatabase) {
        if ($Recreate) {
            & dropdb --if-exists --force "--host=$HostName" "--port=$Port" "--username=$User" $TargetDatabase
            if ($LASTEXITCODE -ne 0) {
                throw "dropdb failed with exit code $LASTEXITCODE"
            }
        }
        & createdb "--host=$HostName" "--port=$Port" "--username=$User" $TargetDatabase
        if ($LASTEXITCODE -ne 0) {
            throw "createdb failed with exit code $LASTEXITCODE"
        }
    }

    $restoreArgs = @(
        '--clean',
        '--if-exists',
        '--no-owner',
        '--no-privileges',
        "--host=$HostName",
        "--port=$Port",
        "--username=$User",
        "--dbname=$TargetDatabase",
        $BackupFile
    )
    & pg_restore @restoreArgs
    if ($LASTEXITCODE -ne 0) {
        throw "pg_restore failed with exit code $LASTEXITCODE"
    }
} finally {
    Restore-PgPassword -Previous $previousPassword
}

Write-Host "Restore completed into database: $TargetDatabase"
