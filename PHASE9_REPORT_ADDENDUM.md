# Phase 9 verification addendum (2026-12-19)

This addendum records the **verification of the Phase 9 tip `8aa331a` on
`feat/phase9-reports-demo-tools`**, the Phase 8 STEP 0b evidence that Phase 9
depended on, the AC-09 line-by-line evidence, the fix loops that are actually
recorded, and the STEP 1 defects found and fixed on the Phase 9 branch before
Phase 10 started. It contains no secret values.

## 1. Phase 8 STEP 0b items (11/11) — real defect, fix, test, commit

Verified from `git log`/`git show`, the real runner, and the tests named below.
`PROGRESS.md` records the same rows in its Phase 8 STEP 0b work log.

| Item | Real defect found | Fix / evidence | Commit |
|---|---|---|---|
| 1 | Test counts in historical docs were misleading (`wallet/tests.py` collects 25, not 24; `core/tests_seed.py` collects 5, and `bf0b3e5` had 3) | Docs-only correction; historical snapshots labelled historical with the 3 → 5 (+2) note | `a1ac9c7` |
| 2 | AC-02 was only partly explicitly named | Added four `test_ac02_*` tests (pending/unapproved seller, no approved identity, invalid IBAN, change while open/re-approval audit) | `5b653f3` + style `bed924b` |
| 3 | T-20 lacked a named test with an open payout hold | Added two `test_t20_*` tests: Received and auto-complete release `S` once while a payout hold stays open; ledger sum matches | `86af380` |
| 4 | AC-09 had no line-by-line evidence file and one partly proven line | Added `AC09_EVIDENCE.md` and `wallet/tests_ac09.py`; the P1 `disputed` line stays unticked | `3e2a847` |
| 5 | A missing/invalid `PAYOUT_ENCRYPTION_KEY` could produce an unsafe/opaque failure | `wallet/crypto.py::encryption_key_status` (`ok`/`missing`/`invalid`), safe Persian UI messages, key-free startup warning and `core.W001`; tests `wallet/tests_missing_key.py` (8) | `1a720b0` |
| 6 | Simulated payout action was still visible/reachable in live mode | Hidden label and live-mode rejection of blank/`DEMO-` references; tests `wallet/tests_live_sim.py` (3) | `fb2935d` |
| 7 | Dead helper `wallet/services.py::_require_approved_seller` | Removed; existing unapproved/non-seller tests stay green | `05b03ff` |
| 8 | 12 tracked files had UTF-8 BOMs; no encoding gate | BOMs stripped, `scripts/check_encoding.py` and `core/tests_encoding.py` (2 tests) added | `60d9357` |
| 9 | Authenticated wrong-role requests wrote no AC-01 security event | `security.role_mismatch` Audit Log row in `accounts/permissions.py` with no personal data, same 404; `accounts/tests_role_mismatch.py` (5) | `98c721e` |
| 10 | SEC-11 alerts were unbuilt | Named design constants + `security.alert.*` rows and admin list; `core/tests_alerts.py` (5) | `7984825` |
| 11 | Further Phase 8 defects | **None found** beyond items 1–10; no P1/Phase 10 work built | — |

The exact STEP 0b test files were re-run together on 2026-12-19:

```text
.venv\Scripts\python.exe -m pytest -q -s wallet/tests_ac02.py wallet/tests_t20.py wallet/tests_ac09.py wallet/tests_missing_key.py wallet/tests_live_sim.py core/tests_encoding.py accounts/tests_role_mismatch.py core/tests_alerts.py
30 passed, 12 subtests passed
```

Commands used for the verification were exactly
`.venv\Scripts\python.exe -m pytest -q -s`, `.venv\Scripts\python.exe manage.py test`,
`.venv\Scripts\ruff.exe check .`, `.venv\Scripts\python.exe manage.py check` and
`.venv\Scripts\python.exe manage.py makemigrations --check --dry-run`.

## 2. AC-09 line-by-line evidence

Source: `AC09_EVIDENCE.md` (verified 2026-12-18; the cited tests were re-run
individually on 2026-12-19: **14 passed, 5 subtests passed**).

| # | PRD AC-09 line | Exact test name(s) | Status |
|---|---|---|---|
| 1 | Payment → seller pending `+S`, available unchanged | `wallet/tests_ac09.py::Ac09LineEvidenceTests::test_ac09_payment_completion_fees_and_cancel_lines`; `wallet/tests.py::WalletDerivationMultiTransactionTests::test_ac09_seller_with_several_transactions_including_one_refunded` | PASS |
| 2 | Completion → `S` pending → available exactly once; fees move to earned | `wallet/tests_ac09.py::Ac09LineEvidenceTests::test_ac09_payment_completion_fees_and_cancel_lines`; `wallet/tests_t20.py::T20PayoutHoldReleaseTests::test_t20_received_releases_wallet_once_while_payout_hold_open`; `wallet/tests_t20.py::T20PayoutHoldReleaseTests::test_t20_auto_complete_releases_wallet_once_while_payout_hold_open`; `orders/tests_fulfilment.py::FulfilmentJobTests::test_t27_auto_complete_completes_exactly_once` | PASS |
| 3 | Cancel/reject before completion → pending `−S`, no commission earned | `wallet/tests_ac09.py::Ac09LineEvidenceTests::test_ac09_payment_completion_fees_and_cancel_lines`; `wallet/tests.py::WalletDerivationMultiTransactionTests::test_ac09_seller_with_several_transactions_including_one_refunded` | PASS |
| 4 | Payout `X ≤ available` and `≥ minimum` → available `−X`, hold `+X` atomically; `X > available` or a second open request rejected | `wallet/tests.py::PayoutPreconditionsAndT28Tests::test_t21_request_preconditions_minimum_available_and_open_request`; `wallet/tests.py::PayoutPreconditionsAndT28Tests::test_sequential_double_click_creates_one_request` | PASS |
| 5 | Two simultaneous payout requests → only one succeeds | `wallet/tests_concurrency.py::WalletPayoutConcurrencyTests::test_t21_two_simultaneous_payout_requests_create_exactly_one` | PASS |
| 6 | Marking a payout `paid` twice → hold decreases once | `wallet/tests.py::AdminProcessingTests::test_t22_mark_paid_records_demo_reference_and_second_click_changes_nothing`; `wallet/tests_concurrency.py::WalletPayoutConcurrencyTests::test_t22_two_simultaneous_mark_paid_clicks_record_paid_once` | PASS |
| 7 | Rejected or bank-returned payout → amount returns to available with an Audit Log entry | `wallet/tests.py::AdminProcessingTests::test_reject_payout_requires_reason_and_returns_x_to_available`; `wallet/tests.py::AdminProcessingTests::test_mark_failed_after_paid_returns_money_with_note`; `wallet/tests.py::AdminProcessingTests::test_every_payout_action_is_in_the_audit_log_with_reason` | PASS |
| 8 | `pending + available + hold` equals the sum of that seller's ledger entries | `wallet/tests_ac09.py::Ac09LineEvidenceTests::test_ac09_payment_completion_fees_and_cancel_lines`; `wallet/tests.py::WalletDerivationMultiTransactionTests::test_ac09_seller_with_several_transactions_including_one_refunded`; `wallet/tests.py::WalletDerivationMultiTransactionTests::test_wallet_buckets_are_derived_from_entries_not_editable_balances` | PASS |
| 9 | A `disputed` order's `S` stays pending until the admin decides *(P1)* | No test — P1 dispute feature (F-21) is deliberately **not built** | NOT PASS (P1, unticked) |

Reproduce the exact cited AC-09 set:

```powershell
.venv\Scripts\python.exe -m pytest -q -s `
  wallet/tests_ac09.py::Ac09LineEvidenceTests::test_ac09_payment_completion_fees_and_cancel_lines `
  wallet/tests.py::WalletDerivationMultiTransactionTests::test_ac09_seller_with_several_transactions_including_one_refunded `
  wallet/tests_t20.py::T20PayoutHoldReleaseTests::test_t20_received_releases_wallet_once_while_payout_hold_open `
  wallet/tests_t20.py::T20PayoutHoldReleaseTests::test_t20_auto_complete_releases_wallet_once_while_payout_hold_open `
  orders/tests_fulfilment.py::FulfilmentJobTests::test_t27_auto_complete_completes_exactly_once `
  wallet/tests.py::PayoutPreconditionsAndT28Tests::test_t21_request_preconditions_minimum_available_and_open_request `
  wallet/tests.py::PayoutPreconditionsAndT28Tests::test_sequential_double_click_creates_one_request `
  wallet/tests_concurrency.py::WalletPayoutConcurrencyTests::test_t21_two_simultaneous_payout_requests_create_exactly_one `
  wallet/tests.py::AdminProcessingTests::test_t22_mark_paid_records_demo_reference_and_second_click_changes_nothing `
  wallet/tests_concurrency.py::WalletPayoutConcurrencyTests::test_t22_two_simultaneous_mark_paid_clicks_record_paid_once `
  wallet/tests.py::AdminProcessingTests::test_reject_payout_requires_reason_and_returns_x_to_available `
  wallet/tests.py::AdminProcessingTests::test_mark_failed_after_paid_returns_money_with_note `
  wallet/tests.py::AdminProcessingTests::test_every_payout_action_is_in_the_audit_log_with_reason `
  wallet/tests.py::WalletDerivationMultiTransactionTests::test_wallet_buckets_are_derived_from_entries_not_editable_balances
```

The AC-12 scenario matrix was also re-run by file:
`.venv\Scripts\python.exe -m pytest -q -s payments/tests_ac12.py` → **5 passed**.

## 3. Fix loops per Phase 9 build step

The Phase 9 git history has one commit per build step (feat + docs pairs, plus
the named-test commit). The **only fix loop recorded in git history or
`PROGRESS.md`** is the step 8 test-reliability fix:

- **Step 8 fix loop (recorded):** the no-card-field scans searched the whole
  HTML, including the random hidden CSRF-token value, which can randomly
  contain `cvv`. The scans in `payments/tests_ac12.py`,
  `payments/tests_mock_gateway.py`, `payments/tests_callback.py`,
  `orders/tests_checkout.py` and `core/tests_demo_walkthrough.py` now strip
  only `<input ... name="csrfmiddlewaretoken" ...>` before checking
  `NO_CARD_MARKERS`; no assertion was weakened. Recorded in `PROGRESS.md`
  step 8 and in commit `a31c623`.
- **Steps 1–7:** no fix-loop entry exists in the commits or `PROGRESS.md`
  beyond the final passing five checks. I **could not verify** any additional
  fix loop from the repository record, so none is claimed here.
- **Phase 8 STEP 0b item 2** had a style follow-up (`ruff` nested `with`)
  recorded as `bed924b`.

## 4. STEP 1 verification of the Phase 9 branch (before Phase 10)

STEP 1 checked the Phase 9 small-defect list. Real findings:

1. **Duplicate action name (real defect, fixed).**
   `core/tests_demo_controls.py::AccessControlTests::test_mock_controls_page_is_admin_only_and_404_for_every_non_admin`
   listed `'demo_reset'` twice. Removed; the remaining list still covers every
   Demo Controls action. Fixed in commit `2d5e4c3`.
2. **T-36 test-order dependency (real defect, fixed).**
   `test_t36_live_mode_all_mock_and_demo_routes_404_even_with_enabling_inputs`
   failed when run alone: `@override_settings(PAYMENT_MODE='live')` applies
   before `config/urls.py` is imported, so the mock-only demo routes were never
   registered and `reverse('demo_set_scenario')` raised `NoReverseMatch`.
   The test now resolves the URLconf in mock mode first and then enters
   `self.settings(PAYMENT_MODE='live')`. The same pattern in
   `test_live_mode_is_404_for_admin_and_every_action_with_no_side_effects` was
   fixed at the same time. Both now pass alone:

   ```text
   .venv\Scripts\python.exe -m pytest -q -s core/tests_demo_controls.py::AccessControlTests
   5 passed, 58 subtests passed
   ```

   Fixed in commit `2d5e4c3`.
3. **CSRF-token false positive in the no-card scan (cosmetic test robustness,
   fixed).** `core/tests_demo_controls.py` previously asserted
   `NotContains(pay_page, 'type="password"')` without stripping the random
   CSRF input. It now strips that one input and additionally checks that `cvv`
   is absent from the rest of the pay page. Fixed in commit `2d5e4c3`.
4. **Run jobs now display (verified, no defect).** `run_jobs_now()` calls all
   five real `run_scheduler.JOBS` functions, catches each failure separately,
   writes `demo.jobs_run` with each real result and the view renders one
   success/error message per job. Test:
   `core/tests_demo_controls.py::RunJobsNowTests::test_run_jobs_now_calls_all_five_real_jobs_and_completes_a_due_order`
   (passes).
5. **Forged callback / timer / refund-mode live isolation (verified, no
   defect).** The mock-only routes are POST-only + mock + admin, re-check
   `PAYMENT_MODE` in every view, and `core/settings_reader.py` ignores
   `demo.setting` outside mock mode. Tests:
   `test_invalid_timer_values_rejected_and_env_or_live_cannot_be_bypassed`,
   `test_refund_mode_switch_changes_real_mock_refund_outcome`,
   `test_t36_live_mode_all_mock_and_demo_routes_404_even_with_enabling_inputs`
   (all pass).
6. **Reset re-arms all user triggers on the three append-only tables (verified,
   no defect).** The schema has **six** append-only triggers
   (`*_immutable` and `*_no_truncate` on `ledger_entry`,
   `ledger_transaction`, `audit_log`) plus **two** deferred constraint triggers
   (`ledger_entry_balanced`, `ledger_transaction_has_entries`) — **eight user
   triggers** in total on those tables. `core/tests_demo_reset.py` asserts
   `len(rows) >= 8`, every `tgenabled == 'O'`, and the six named append-only
   triggers, after a normal reset, after refusal paths, and after a forced
   `seed_failure` rollback. The reset uses only
   `ALTER TABLE ... DISABLE/ENABLE TRIGGER USER` inside the mock-only
   transaction; it never drops or redefines a trigger. Tests all pass.

Final five checks on the Phase 9 branch after STEP 1 (2026-12-19, sequential,
logs under `%TEMP%\phase9_fix_final`), all exit 0:

| Command | Result |
|---|---|
| `.venv\Scripts\python.exe -m pytest -q -s` | **417 passed, 1 warning, 434 subtests passed in 77.41s** |
| `.venv\Scripts\python.exe manage.py test` | **Found 417 / Ran 417, OK**; `T-02 result: 100/100`; `AC-03 result: 20/20` |
| `.venv\Scripts\ruff.exe check .` | **All checks passed!** |
| `.venv\Scripts\python.exe manage.py check` | exit 0; only the intentional `core.W001` missing-key warning in this operator shell |
| `.venv\Scripts\python.exe manage.py makemigrations --check --dry-run` | **No changes detected** |

## 5. Commands, URLs and environment-variable names used (no values)

Commands (PowerShell, repository root): `.venv\Scripts\python.exe -m pytest -q -s`;
`.venv\Scripts\python.exe manage.py test`;
`.venv\Scripts\ruff.exe check .`;
`.venv\Scripts\python.exe manage.py check`;
`.venv\Scripts\python.exe manage.py makemigrations --check --dry-run`;
`.venv\Scripts\python.exe manage.py migrate --noinput`;
`.venv\Scripts\python.exe manage.py seed_demo`;
`.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000`;
`.venv\Scripts\python.exe manage.py run_scheduler`.

Main demo URLs: `/`, `/accounts/otp/request/`,
`/accounts/otp/verify/?phone=...`, `/dev/inbox/`, `/mock-gateway/`,
`/mock-gateway/pay/<authority>`, `/payment/callback/`, `/cart/`,
`/checkout/`, `/sell/orders/`, `/sell/wallet/`, `/manage/orders/`,
`/manage/payments/<id>/reconcile/`, `/manage/payouts/`, `/manage/refunds/`,
`/manage/reports/`, `/manage/audit/`, `/demo/controls/`,
`/demo/controls/run-jobs/`, `/demo/controls/forged-callback/`,
`/demo/controls/reset/` and `/admin/` (Django admin, not part of the demo
flow).

Environment-variable names referenced in this verification (values intentionally
not recorded): `PAYMENT_MODE`, `DEV_INBOX_ENABLED`,
`MOCK_PAYMENT_GATEWAY_ENABLED`, `MOCK_REFUND_MODE`,
`DEMO_RESERVATION_TTL_MIN`, `DEMO_SELLER_SLA_MIN`,
`DEMO_AUTO_COMPLETE_MIN`, `REFUND_POLL_THRESHOLD_SECONDS`,
`PAYOUT_ENCRYPTION_KEY`, `DJANGO_SECRET_KEY`, `DJANGO_DEBUG`,
`DJANGO_ALLOWED_HOSTS`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`,
`DB_PORT`, `PGPASSWORD`.

No secret, real IBAN or national ID is printed, logged or committed by this
addendum. The only IBAN-like strings in the repo are obviously fake test/doc
values. The repo has no git remote and no `gh`, so nothing was pushed and no PR
was opened.
