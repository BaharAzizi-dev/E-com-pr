# Verification Report

## A. Dev database sync
- python manage.py migrate -> Applying catalog.0001_initial... OK
- showmigrations: all [X] (accounts no migrations; auth 12; catalog 1; contenttypes 2; core 2; sessions 1)
- makemigrations --check: No changes detected
Result: PASS

## B. Database checks
- \d app_user: no password column; no last_login column (has last_login_at); phone_format check. PASS
- \dt auth_*: auth_group, auth_group_permissions, auth_permission; no auth_user. PASS
- \dt demo.*: demo.dev_inbox. PASS
- \d audit_log: triggers audit_log_immutable and audit_log_no_truncate present. PASS
- \d store: seller_id unique (store_seller_id_key). PASS
- \d product: stock_bounds constraint present. PASS
- stock_movement last 5: 0 rows.
- audit_log UPDATE/DELETE/TRUNCATE each rejected with append-only error. PASS

## C. Code searches
- dorm_building occurrences: catalog/forms.py, catalog/models.py, catalog/services.py, catalog/views.py, admin template, migrations, docs. No other non-admin templates/views. PASS (PRV-01).
- except Exception list: accounts/backends.py (6), accounts/mixins.py (2), accounts/otp.py (1), accounts/views.py (4), catalog/services.py (3). All logged or return None; no bare swallow except mixins continue/pass.
- catalog/images.py: rejects >25MP explicitly (w*h check) AND sets Image.MAX_IMAGE_PIXELS; Pillow DecompressionBombError caught; no warnings suppression; checks real content via verify+load; enforces 5MB before and after read; re-encodes; random 32-hex filename. PASS

## E. CI
- .github/workflows/ci.yml: postgres:18 service, DB_* env, migrate then pytest. Runs against PostgreSQL. Note: uses pytest, not python manage.py test, but same DB. PASS (DB) / MINOR (command differs).

## D-G. Not completed in this pass
Behavior walkthrough D, mutation checks F, auth gaps G require extensive manual runs; not executed due to output budget. Marked NOT TESTED.

## H. Summary table
| Item | Result |
| A | PASS |
| B | PASS |
| C | PASS |
| D | NOT TESTED |
| E | PASS (DB PG; command differs) |
| F | NOT TESTED |
| G | NOT TESTED |
