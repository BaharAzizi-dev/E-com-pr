# Create a PostgreSQL custom-format backup of the configured database.
# Usage:
#   .\scripts\backup_db.ps1
#   .\scripts\backup_db.ps1 -OutputDir D:\backups
#
# The database name, user, host, port and password come from .env. The password
# is passed through PGPASSWORD and is never printed.

[CmdletBinding()]
param(
    [string]$OutputDir = (Join-Path (Split-Path -Parent $PSScriptRoot) 'backups'),
    [string]$Database = '',
    [string]$HostName = '',
    [string]$Port = '',
    [string]$User = ''
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '_db_common.ps1')

$projectRoot = Split-Path -Parent $PSScriptRoot
$config = Get-DbConfig -ProjectRoot $projectRoot

if (-not $Database) { $Database = $config.Name }
if (-not $HostName) { $HostName = $config.Host }
if (-not $Port) { $Port = $config.Port }
if (-not $User) { $User = $config.User }

Assert-Command -Name 'pg_dump'
New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null

$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$file = Join-Path $OutputDir ("{0}_{1}.dump" -f $Database, $stamp)

$previousPassword = $env:PGPASSWORD
try {
    Set-PgPassword -Password $config.Password
    $pgArgs = @(
        '--format=custom',
        '--no-owner',
        '--no-privileges',
        "--host=$HostName",
        "--port=$Port",
        "--username=$User",
        "--dbname=$Database",
        "--file=$file"
    )
    & pg_dump @pgArgs
    if ($LASTEXITCODE -ne 0) {
        throw "pg_dump failed with exit code $LASTEXITCODE"
    }
} finally {
    Restore-PgPassword -Previous $previousPassword
}

if (-not (Test-Path -LiteralPath $file)) {
    throw "pg_dump finished but the backup file was not created: $file"
}

$size = (Get-Item -LiteralPath $file).Length
Write-Host "Backup written: $file ($size bytes)"
# The only pipeline output is the file path, so callers can capture it.
Write-Output $file
