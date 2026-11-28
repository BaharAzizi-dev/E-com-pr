# End-to-end backup/restore check on a scratch database.
# It runs backup_db.ps1, restores into a temporary database with
# restore_db.ps1, compares a few row counts, then drops the scratch database.
#
# Usage:
#   .\scripts\test_restore.ps1
#   .\scripts\test_restore.ps1 -KeepDatabase -KeepBackup   # for inspection

[CmdletBinding()]
param(
    [string]$BackupDir = (Join-Path (Split-Path -Parent $PSScriptRoot) 'backups'),
    [string]$TargetDatabase = 'dorm_marketplace_restore_test',
    [switch]$KeepDatabase,
    [switch]$KeepBackup
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '_db_common.ps1')

$projectRoot = Split-Path -Parent $PSScriptRoot
$config = Get-DbConfig -ProjectRoot $projectRoot

if ($TargetDatabase -eq $config.Name) {
    throw 'The restore test needs a scratch database name, not the configured database.'
}
if ($TargetDatabase -notmatch '^[A-Za-z_][A-Za-z0-9_]*$') {
    throw "Unsafe database name: $TargetDatabase"
}

Assert-Command -Name 'psql'
Assert-Command -Name 'dropdb'

function Invoke-Scalar {
    param(
        [Parameter(Mandatory = $true)][string]$Database,
        [Parameter(Mandatory = $true)][string]$Sql
    )
    $value = & psql "--host=$($config.Host)" "--port=$($config.Port)" "--username=$($config.User)" `
        "--dbname=$Database" '--tuples-only' '--no-align' '--set=ON_ERROR_STOP=1' "--command=$Sql"
    if ($LASTEXITCODE -ne 0) {
        throw "psql query failed with exit code $LASTEXITCODE"
    }
    return ([string]$value).Trim()
}

$backupFile = & (Join-Path $PSScriptRoot 'backup_db.ps1') -OutputDir $BackupDir
if ($backupFile -is [array]) { $backupFile = $backupFile[-1] }
if (-not (Test-Path -LiteralPath $backupFile)) {
    throw "Backup did not produce a file: $backupFile"
}

$previousPassword = $env:PGPASSWORD
try {
    Set-PgPassword -Password $config.Password

    & (Join-Path $PSScriptRoot 'restore_db.ps1') `
        -BackupFile $backupFile `
        -TargetDatabase $TargetDatabase `
        -CreateDatabase `
        -Recreate

    $tableSql = "SELECT count(*) FROM information_schema.tables WHERE table_schema IN ('public','demo','mock_gateway');"
    $sourceTables = Invoke-Scalar -Database $config.Name -Sql $tableSql
    $restoredTables = Invoke-Scalar -Database $TargetDatabase -Sql $tableSql

    $settingsSql = 'SELECT count(*) FROM system_setting;'
    $sourceSettings = Invoke-Scalar -Database $config.Name -Sql $settingsSql
    $restoredSettings = Invoke-Scalar -Database $TargetDatabase -Sql $settingsSql

    if ([int]$sourceTables -ne [int]$restoredTables) {
        throw "Table count mismatch: source=$sourceTables restored=$restoredTables"
    }
    if ([int]$sourceSettings -ne [int]$restoredSettings) {
        throw "system_setting row count mismatch: source=$sourceSettings restored=$restoredSettings"
    }
    if ([int]$restoredTables -le 0) {
        throw 'The restored database has no tables.'
    }

    Write-Host "PASS: backup -> restore -> verify ($restoredTables tables, $restoredSettings system_setting rows)."
} finally {
    try {
        if (-not $KeepDatabase) {
            Set-PgPassword -Password $config.Password
            & dropdb --if-exists --force "--host=$($config.Host)" "--port=$($config.Port)" "--username=$($config.User)" $TargetDatabase
            if ($LASTEXITCODE -ne 0) {
                Write-Warning "dropdb failed with exit code $LASTEXITCODE; scratch database may remain."
            }
        }
    } finally {
        Restore-PgPassword -Previous $previousPassword
    }

    if (-not $KeepBackup -and (Test-Path -LiteralPath $backupFile)) {
        Remove-Item -LiteralPath $backupFile -Force
    }
}
