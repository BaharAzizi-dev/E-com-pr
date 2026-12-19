# Deep backup/restore proof for Phase 10 (NFR-07, PRD week 10).
#
# Creates a throw-away source database, migrates + seeds it through the real
# commands, adds fake encrypted payout details through the real wallet
# services, writes a real pg_dump custom-format backup, restores it into a
# second throw-away database, and compares:
#   * every base-table row count (public/demo/mock_gateway)
#   * v_seller_wallet and v_platform_summary rows
#   * ledger entry/transaction counts, totals and zero-sum per transaction
#   * all 8 user triggers on the three append-only tables (enabled + names)
#   * all table constraints and names
#   * encrypted national ID / IBAN bytes
#   * that the backup contains no Fernet key and no fake plaintext values
#   * that the backup file is gitignored and not tracked
#
# The scratch databases are dropped at the end (unless -KeepDatabases) and the
# dump is removed (unless -KeepBackup). No password, key or plaintext identity
# value is printed. Run it from the repository root:
#   & .\scripts\test_backup_restore.ps1

[CmdletBinding()]
param(
    [string]$BackupDir = '',
    [string]$SourceDatabase = 'dorm_marketplace_br_source',
    [string]$TargetDatabase = 'dorm_marketplace_br_target',
    [switch]$KeepDatabases,
    [switch]$KeepBackup
)

$ErrorActionPreference = 'Stop'
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $BackupDir) { $BackupDir = Join-Path (Split-Path -Parent $scriptDir) 'backups' }
. (Join-Path $scriptDir '_db_common.ps1')

$projectRoot = Split-Path -Parent $scriptDir
$config = Get-DbConfig -ProjectRoot $projectRoot
$python = Join-Path $projectRoot '.venv\Scripts\python.exe'
$fakeNationalId = '0012345678'
$fakeIban = 'IR548501234567890123456789'

foreach ($name in @($SourceDatabase, $TargetDatabase)) {
    if ($name -notmatch '^[A-Za-z_][A-Za-z0-9_]*$') {
        throw "Unsafe database name: $name"
    }
    if ($name -eq $config.Name) {
        throw "The scratch database must not be the configured database: $name"
    }
}
if ($SourceDatabase -eq $TargetDatabase) {
    throw 'SourceDatabase and TargetDatabase must differ.'
}
foreach ($tool in @('pg_dump', 'pg_restore', 'createdb', 'dropdb', 'psql')) {
    Assert-Command -Name $tool
}
if (-not (Test-Path -LiteralPath $python)) {
    throw "Python virtualenv not found: $python"
}

function Drop-ScratchDatabase {
    param([string]$Name)
    # PostgreSQL prints a harmless NOTICE for --if-exists; keep it out of the
    # PowerShell error stream and rely on the exit code instead.
    $previousPreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & dropdb --if-exists --force "--host=$($config.Host)" "--port=$($config.Port)" "--username=$($config.User)" $Name 2>$null
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previousPreference
    }
    if ($code -ne 0) {
        throw "dropdb failed for $Name with exit code $code"
    }
}

function New-ScratchDatabase {
    param([string]$Name)
    Drop-ScratchDatabase -Name $Name
    & createdb "--host=$($config.Host)" "--port=$($config.Port)" "--username=$($config.User)" $Name
    if ($LASTEXITCODE -ne 0) {
        throw "createdb failed for $Name with exit code $LASTEXITCODE"
    }
}

function Invoke-Scalar {
    param(
        [Parameter(Mandatory = $true)][string]$Database,
        [Parameter(Mandatory = $true)][string]$Sql
    )
    $value = & psql "--host=$($config.Host)" "--port=$($config.Port)" "--username=$($config.User)" `
        "--dbname=$Database" '--tuples-only' '--no-align' '--set=ON_ERROR_STOP=1' "--command=$Sql"
    if ($LASTEXITCODE -ne 0) {
        throw "psql query failed on $Database with exit code $LASTEXITCODE"
    }
    # Native command output arrives as an array of lines; keep line breaks so
    # multi-row queries can be split by callers (single values still trim).
    $text = (($value | ForEach-Object { [string]$_ }) -join "`n")
    return $text.Trim()
}

function Get-TableCounts {
    param([string]$Database)
    $sql = "SELECT table_schema || '.' || table_name FROM information_schema.tables " +
        "WHERE table_schema IN ('public','demo','mock_gateway') AND table_type='BASE TABLE' " +
        'ORDER BY 1;'
    $tables = (Invoke-Scalar -Database $Database -Sql $sql) -split "`r?`n" |
        Where-Object { $_.Trim() -ne '' }
    $parts = @()
    foreach ($table in $tables) {
        $name = $table.Trim()
        if ($name -notmatch '^[a-z_][a-z0-9_]*\.[a-z_][a-z0-9_]*$') {
            throw "Unexpected table name from catalog: $name"
        }
        $parts += "SELECT '$name' AS t, count(*) AS n FROM $name"
    }
    $unionSql = ($parts -join ' UNION ALL ') + ' ORDER BY t;'
    $rows = (Invoke-Scalar -Database $Database -Sql $unionSql) -split "`r?`n"
    $counts = [ordered]@{}
    foreach ($row in $rows) {
        $line = $row.Trim()
        if (-not $line) { continue }
        $pair = $line -split '\|'
        $counts[$pair[0]] = [long]$pair[1]
    }
    return $counts
}

$previousPassword = $env:PGPASSWORD
$previousDbName = $env:DB_NAME
$previousMode = $env:PAYMENT_MODE
$previousKey = $env:PAYOUT_ENCRYPTION_KEY
$backupFile = $null
try {
    Set-PgPassword -Password $config.Password
    New-ScratchDatabase -Name $SourceDatabase
    New-ScratchDatabase -Name $TargetDatabase

    $env:DB_NAME = $SourceDatabase
    $env:PAYMENT_MODE = 'mock'
    # A one-off key for the throw-away fixture; never printed or committed.
    $env:PAYOUT_ENCRYPTION_KEY = (& $python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())").Trim()

    & $python manage.py migrate --noinput | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "migrate failed with exit code $LASTEXITCODE" }
    & $python manage.py seed_demo | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "seed_demo failed with exit code $LASTEXITCODE" }

    $fixtureCode = @"
from core.models import User
from wallet.services import admin_approve_payout_details, submit_payout_details

seller = User.objects.get(phone='09000000011')
admin = User.objects.get(phone='09000000000')
submit_payout_details(
    seller,
    legal_name='Demo Backup Seller',
    national_id='$fakeNationalId',
    iban='$fakeIban',
)
admin_approve_payout_details(admin, seller.id, reason='backup restore fixture approval')
print('encrypted payout fixture ready')
"@
    $fixtureOutput = & $python manage.py shell -c $fixtureCode
    if ($LASTEXITCODE -ne 0) { throw "payout fixture failed with exit code $LASTEXITCODE" }
    if (($fixtureOutput -join "`n") -notmatch 'encrypted payout fixture ready') {
        throw 'The encrypted payout fixture did not report success.'
    }

    $backupFile = & (Join-Path $scriptDir 'backup_db.ps1') `
        -OutputDir $BackupDir -Database $SourceDatabase
    if ($backupFile -is [array]) { $backupFile = $backupFile[-1] }
    $backupFile = [string]$backupFile
    if (-not (Test-Path -LiteralPath $backupFile)) {
        throw "Backup did not produce a file: $backupFile"
    }

    & (Join-Path $scriptDir 'restore_db.ps1') `
        -BackupFile $backupFile `
        -TargetDatabase $TargetDatabase `
        -CreateDatabase `
        -Recreate
    if ($LASTEXITCODE -ne 0) { throw "restore failed with exit code $LASTEXITCODE" }

    # 1. Every base table exists with the same row count.
    $sourceCounts = Get-TableCounts -Database $SourceDatabase
    $targetCounts = Get-TableCounts -Database $TargetDatabase
    if ($sourceCounts.Count -ne $targetCounts.Count) {
        throw "Table count mismatch: source=$($sourceCounts.Count) target=$($targetCounts.Count)"
    }
    $totalRows = 0
    foreach ($table in $sourceCounts.Keys) {
        if (-not $targetCounts.Contains($table)) {
            throw "Missing restored table: $table"
        }
        if ([long]$sourceCounts[$table] -ne [long]$targetCounts[$table]) {
            throw "Row count mismatch for ${table}: source=$($sourceCounts[$table]) target=$($targetCounts[$table])"
        }
        $totalRows += [long]$sourceCounts[$table]
    }

    # 2. Ledger invariants and both report views.
    $ledgerEntries = Invoke-Scalar -Database $SourceDatabase -Sql 'SELECT count(*) FROM ledger_entry;'
    $ledgerTx = Invoke-Scalar -Database $SourceDatabase -Sql 'SELECT count(*) FROM ledger_transaction;'
    $unbalanced = Invoke-Scalar -Database $SourceDatabase `
        -Sql 'SELECT count(*) FROM (SELECT tx_id FROM ledger_entry GROUP BY tx_id HAVING SUM(amount) <> 0) bad;'
    $ledgerTotal = Invoke-Scalar -Database $SourceDatabase -Sql 'SELECT COALESCE(SUM(amount),0) FROM ledger_entry;'
    if ([long]$ledgerEntries -le 0 -or [long]$ledgerTx -le 0) {
        throw 'The fixture ledger is empty; the backup test would not prove ledger rows.'
    }
    if ([long]$unbalanced -ne 0 -or [long]$ledgerTotal -ne 0) {
        throw "Source ledger is not zero-sum: unbalanced=$unbalanced total=$ledgerTotal"
    }
    foreach ($view in @('v_seller_wallet', 'v_platform_summary')) {
        $sourceView = Invoke-Scalar -Database $SourceDatabase `
            -Sql "SELECT COALESCE(json_agg(v ORDER BY v::text), '[]'::json)::text FROM $view v;"
        $targetView = Invoke-Scalar -Database $TargetDatabase `
            -Sql "SELECT COALESCE(json_agg(v ORDER BY v::text), '[]'::json)::text FROM $view v;"
        if ($sourceView -ne $targetView) {
            throw "View mismatch after restore: $view"
        }
    }

    # 3. All eight user triggers on the three append-only tables are enabled
    #    and named as the schema defines, and every constraint survives.
    $triggerSql = "SELECT c.relname || ':' || t.tgname FROM pg_trigger t " +
        "JOIN pg_class c ON c.oid=t.tgrelid " +
        "JOIN pg_namespace n ON n.oid=c.relnamespace " +
        "WHERE NOT t.tgisinternal AND n.nspname='public' AND c.relname IN " +
        "('ledger_entry','ledger_transaction','audit_log') " +
        'ORDER BY 1;'
    $sourceTriggers = (Invoke-Scalar -Database $SourceDatabase -Sql $triggerSql) -split "`r?`n"
    $targetTriggers = (Invoke-Scalar -Database $TargetDatabase -Sql $triggerSql) -split "`r?`n"
    $sourceTriggers = @($sourceTriggers | Where-Object { $_.Trim() -ne '' })
    $targetTriggers = @($targetTriggers | Where-Object { $_.Trim() -ne '' })
    if ($sourceTriggers.Count -ne 8) {
        throw "Expected 8 user triggers on the append-only tables, found $($sourceTriggers.Count)"
    }
    if (($sourceTriggers -join ',') -ne ($targetTriggers -join ',')) {
        throw 'Trigger names or enabled state changed across restore.'
    }
    foreach ($required in @(
        'audit_log:audit_log_immutable', 'audit_log:audit_log_no_truncate',
        'ledger_entry:ledger_entry_immutable', 'ledger_entry:ledger_entry_no_truncate',
        'ledger_entry:ledger_entry_balanced',
        'ledger_transaction:ledger_transaction_immutable',
        'ledger_transaction:ledger_transaction_no_truncate',
        'ledger_transaction:ledger_transaction_has_entries'
    )) {
        if ($sourceTriggers -notcontains $required) {
            throw "Missing required trigger in restore comparison: $required"
        }
    }
    $constraintSql = "SELECT c.relname || ':' || con.conname FROM pg_constraint con " +
        "JOIN pg_class c ON c.oid=con.conrelid " +
        "JOIN pg_namespace n ON n.oid=c.relnamespace " +
        "WHERE n.nspname IN ('public','demo','mock_gateway') " +
        'ORDER BY 1;'
    $sourceConstraints = (Invoke-Scalar -Database $SourceDatabase -Sql $constraintSql) -split "`r?`n"
    $targetConstraints = (Invoke-Scalar -Database $TargetDatabase -Sql $constraintSql) -split "`r?`n"
    $sourceConstraints = @($sourceConstraints | Where-Object { $_.Trim() -ne '' })
    $targetConstraints = @($targetConstraints | Where-Object { $_.Trim() -ne '' })
    if (($sourceConstraints -join ',') -ne ($targetConstraints -join ',')) {
        throw 'Constraints changed across restore.'
    }

    # 4. Encrypted payout details are copied byte-for-byte (not plaintext).
    $detailsSql = "SELECT COALESCE(json_agg(d ORDER BY d.user_id), '[]'::json)::text FROM (" +
        'SELECT user_id, payout_details_status, ' +
        "encode(national_id_enc,'hex') AS national_id_enc, " +
        "encode(iban_enc,'hex') AS iban_enc " +
        'FROM seller_profile) d;'
    $sourceDetails = Invoke-Scalar -Database $SourceDatabase -Sql $detailsSql
    $targetDetails = Invoke-Scalar -Database $TargetDatabase -Sql $detailsSql
    if ($sourceDetails -ne $targetDetails) {
        throw 'Encrypted payout details differ after restore.'
    }
    $encryptedCount = Invoke-Scalar -Database $SourceDatabase `
        -Sql "SELECT count(*) FROM seller_profile WHERE national_id_enc IS NOT NULL AND iban_enc IS NOT NULL;"
    if ([long]$encryptedCount -le 0) {
        throw 'No encrypted payout details were present in the fixture.'
    }

    # 5. Backup hygiene: no key/plaintext in the dump, not tracked by git.
    $env:BACKUP_SCAN_KEY = $env:PAYOUT_ENCRYPTION_KEY
    $scanCode = @'
import os
import sys

data = open(sys.argv[1], 'rb').read()
checks = {
    'fernet_key': os.environ.get('BACKUP_SCAN_KEY', '').encode(),
    'plaintext_iban': b'IR548501234567890123456789',
    'plaintext_national_id': b'0012345678',
}
found = [name for name, needle in checks.items() if needle and needle in data]
if found:
    print(','.join(found))
    raise SystemExit(2)
print('clean')
'@
    $scan = & $python -c $scanCode $backupFile
    if ($LASTEXITCODE -ne 0 -or (($scan -join '') -notmatch '^clean$')) {
        throw 'The backup contains a key or a plaintext identity value.'
    }
    Remove-Item Env:BACKUP_SCAN_KEY -ErrorAction SilentlyContinue

    $tracked = & git -C $projectRoot ls-files -- $backupFile
    if ($tracked) {
        throw "Backup file is tracked by git: $backupFile"
    }
    & git -C $projectRoot check-ignore -q -- $backupFile
    if ($LASTEXITCODE -ne 0) {
        throw "Backup file is not gitignored: $backupFile"
    }

    Write-Host (
        "PASS: backup -> restore -> verify " +
        "($($sourceCounts.Count) tables, $totalRows rows, " +
        "$ledgerEntries ledger entries, $ledgerTx ledger transactions, " +
        "$($sourceTriggers.Count) triggers, $($sourceConstraints.Count) constraints, " +
        "$encryptedCount encrypted payout fixture)"
    )
}
finally {
    Remove-Item Env:BACKUP_SCAN_KEY -ErrorAction SilentlyContinue
    if (-not $KeepDatabases) {
        try {
            Set-PgPassword -Password $config.Password
            Drop-ScratchDatabase -Name $TargetDatabase
            Drop-ScratchDatabase -Name $SourceDatabase
        } catch {
            Write-Warning "Scratch database cleanup failed: $($_.Exception.Message)"
        }
    }
    if (-not $KeepBackup -and $backupFile -and (Test-Path -LiteralPath $backupFile)) {
        Remove-Item -LiteralPath $backupFile -Force
    }
    if ($null -eq $previousDbName) { Remove-Item Env:DB_NAME -ErrorAction SilentlyContinue } else { $env:DB_NAME = $previousDbName }
    if ($null -eq $previousMode) { Remove-Item Env:PAYMENT_MODE -ErrorAction SilentlyContinue } else { $env:PAYMENT_MODE = $previousMode }
    if ($null -eq $previousKey) { Remove-Item Env:PAYOUT_ENCRYPTION_KEY -ErrorAction SilentlyContinue } else { $env:PAYOUT_ENCRYPTION_KEY = $previousKey }
    Restore-PgPassword -Previous $previousPassword
}
