"""Phase 10 step 1: real backup/restore round-trip check (NFR-07).

The heavy lifting is in ``scripts/test_backup_restore.ps1``: it creates two
throw-away PostgreSQL databases, migrates + seeds the source through the real
commands, writes a custom-format ``pg_dump``, restores it into the target and
compares row counts, ledger invariants, report views, triggers, constraints,
encrypted payout details and backup hygiene. This test runs that real check
when PowerShell and the PostgreSQL tools are available on the machine; on
systems without them it is skipped rather than faked.
"""
import os
import re
import shutil
import subprocess
import unittest

from django.conf import settings


def _tool(name):
    return shutil.which(name) is not None


class BackupRestoreScriptSafetyTests(unittest.TestCase):
    def test_script_uses_real_dump_restore_and_no_truncate_cascade(self):
        script = (settings.BASE_DIR / 'scripts' / 'test_backup_restore.ps1').read_text(
            encoding='utf-8'
        )
        for needle in (
            'backup_db.ps1',
            'restore_db.ps1',
            'pg_dump',
            'pg_restore',
            'v_seller_wallet',
            'v_platform_summary',
            'ledger_entry',
            'check-ignore',
            'BACKUP_SCAN_KEY',
        ):
            self.assertIn(needle, script)
        self.assertIsNone(re.search(r'(?i)\bTRUNCATE\s+(TABLE\s+)?[A-Za-z_]', script))


@unittest.skipUnless(
    os.name == 'nt' and _tool('powershell') and _tool('pg_dump'),
    'real backup/restore round trip needs Windows PowerShell and pg_dump',
)
class BackupRestoreRoundTripTests(unittest.TestCase):
    def test_real_backup_restore_round_trip_deep_verification(self):
        script = settings.BASE_DIR / 'scripts' / 'test_backup_restore.ps1'
        result = subprocess.run(
            [
                'powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass',
                '-File', str(script),
            ],
            cwd=str(settings.BASE_DIR),
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        self.assertEqual(
            result.returncode,
            0,
            msg=f'stdout:\n{result.stdout}\nstderr:\n{result.stderr}',
        )
        self.assertIn('PASS: backup -> restore -> verify', result.stdout)
        self.assertIn('encrypted payout fixture', result.stdout)
