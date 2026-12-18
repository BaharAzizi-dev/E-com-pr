# AC-09 line-by-line evidence (PRD AC-09)

Verified 2026-12-18 on branch `feat/phase9-reports-demo-tools` (base Phase 8 tip
`d02f102`). Every line is listed exactly as in PRD AC-09. Status is based on real
test runs, not inspection alone; the Phase 8 cited tests were individually re-run
in STEP 0 and the new `wallet/tests_ac09.py` test passed on 2026-12-18.

| # | PRD AC-09 line | Exact test name(s) | Status |
|---|---|---|---|
| 1 | Payment ⇒ seller pending +`S`, available unchanged. | `wallet/tests_ac09.py::Ac09LineEvidenceTests::test_ac09_payment_completion_fees_and_cancel_lines`; `wallet/tests.py::WalletDerivationMultiTransactionTests::test_ac09_seller_with_several_transactions_including_one_refunded` | PASS |
| 2 | Completion ⇒ `S` moves pending → available exactly once; fees move to earned. | `wallet/tests_ac09.py::Ac09LineEvidenceTests::test_ac09_payment_completion_fees_and_cancel_lines`; `wallet/tests_t20.py::T20PayoutHoldReleaseTests::test_t20_received_releases_wallet_once_while_payout_hold_open`; `wallet/tests_t20.py::T20PayoutHoldReleaseTests::test_t20_auto_complete_releases_wallet_once_while_payout_hold_open`; `orders/tests_fulfilment.py::FulfilmentJobTests::test_t27_auto_complete_completes_exactly_once` | PASS |
| 3 | Cancel/reject before completion ⇒ pending −`S`, no commission earned. | `wallet/tests_ac09.py::Ac09LineEvidenceTests::test_ac09_payment_completion_fees_and_cancel_lines`; `wallet/tests.py::WalletDerivationMultiTransactionTests::test_ac09_seller_with_several_transactions_including_one_refunded` | PASS |
| 4 | Payout `X ≤ available` and ≥ minimum ⇒ available −`X`, hold +`X` atomically; `X > available` or a second open request ⇒ rejected. | `wallet/tests.py::PayoutPreconditionsAndT28Tests::test_t21_request_preconditions_minimum_available_and_open_request`; `wallet/tests.py::PayoutPreconditionsAndT28Tests::test_sequential_double_click_creates_one_request` | PASS |
| 5 | Two simultaneous payout requests ⇒ only one succeeds. | `wallet/tests_concurrency.py::WalletPayoutConcurrencyTests::test_t21_two_simultaneous_payout_requests_create_exactly_one` | PASS |
| 6 | Marking a payout `paid` twice ⇒ hold decreases once. | `wallet/tests.py::AdminProcessingTests::test_t22_mark_paid_records_demo_reference_and_second_click_changes_nothing`; `wallet/tests_concurrency.py::WalletPayoutConcurrencyTests::test_t22_two_simultaneous_mark_paid_clicks_record_paid_once` | PASS |
| 7 | Rejected or bank-returned payout ⇒ amount returns to available with an Audit Log entry. | `wallet/tests.py::AdminProcessingTests::test_reject_payout_requires_reason_and_returns_x_to_available`; `wallet/tests.py::AdminProcessingTests::test_mark_failed_after_paid_returns_money_with_note`; `wallet/tests.py::AdminProcessingTests::test_every_payout_action_is_in_the_audit_log_with_reason` | PASS |
| 8 | `pending + available + hold` equals the sum of that seller's ledger entries. | `wallet/tests_ac09.py::Ac09LineEvidenceTests::test_ac09_payment_completion_fees_and_cancel_lines`; `wallet/tests.py::WalletDerivationMultiTransactionTests::test_ac09_seller_with_several_transactions_including_one_refunded`; `wallet/tests.py::WalletDerivationMultiTransactionTests::test_wallet_buckets_are_derived_from_entries_not_editable_balances` | PASS |
| 9 | A `disputed` order's `S` stays pending until the admin decides *(P1)*. | No test — P1 dispute feature (F-21) is deliberately **not built** | NOT PASS (P1, unticked) |
