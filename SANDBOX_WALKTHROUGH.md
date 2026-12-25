# Sandbox Walkthrough — Buyer, Seller, Admin (mock mode only)

This is a click-by-click hand walkthrough of the sandbox on this branch. It adds
no product features. Every URL below exists in the checked-in URLconfs; pages
that were deliberately **not built** are listed under "Not available" below.

- Mode: **`PAYMENT_MODE=mock`** only. The mock gateway, Dev Inbox and Demo
  Controls are registered only in mock mode; in live mode those URLs are 404.
- Money is in **rials** in the database and forms; the pages display **toman**
  (1 toman = 10 rials). Dates are Jalali, the UI is Persian/RTL.
- Use **fake data only**: fake phones such as `0900...` or `0912...`, fake
  legal name `Demo Test Seller`, fake national ID `0012345678`, fake
  structurally valid IBAN `IR850123456789012345678901`, and the mock-only demo
  password `DemoPass-2026!`.
- **Never show or commit secrets**: no `PAYOUT_ENCRYPTION_KEY` value, no
  `.env` contents, no real OTP/identity/IBAN/password, no database password.

All commands are Windows PowerShell, run from the repository root
(`G:\E-com pr`).

---

## 0. Start the sandbox

### 0.1 Check PostgreSQL

```powershell
Get-Service | Where-Object { $_.Name -like 'postgresql*' } | Select-Object Name,Status
psql --version
```

The service should be `Running`. Check the connection without printing the
password:

```powershell
$env:PGPASSWORD = ((Get-Content .env | Where-Object { $_ -match '^DB_PASSWORD=' }) -replace '^DB_PASSWORD=', '')
psql -h localhost -p 5432 -U postgres -d dorm_marketplace -c "SELECT current_database() AS database, current_user AS db_user;"
Remove-Item Env:\PGPASSWORD
```

If your `.env` uses a different database name/user/host/port, use those values.

### 0.2 Prepare `.env` (mock mode + payout encryption key)

The gitignored `.env` must contain:

```text
PAYMENT_MODE=mock
DEV_INBOX_ENABLED=true
PAYOUT_ENCRYPTION_KEY=<valid generated Fernet key>
```

Check the non-secret flags (prints only these two lines):

```powershell
Select-String -Path .env -Pattern '^(PAYMENT_MODE|DEV_INBOX_ENABLED)='
```

Generate a local Fernet key and put it into `.env` **without printing it**
(run only if the current value is missing or still the `change-me...`
placeholder; an existing valid key is left unchanged so already-stored demo
payout details stay readable):

```powershell
.venv\Scripts\python.exe -c "from pathlib import Path; from cryptography.fernet import Fernet; p=Path('.env'); lines=p.read_text(encoding='utf-8-sig').splitlines(); cur=next((l.split('=',1)[1].strip() for l in lines if l.startswith('PAYOUT_ENCRYPTION_KEY=')), ''); ok=bool(cur) and not cur.startswith('change-me') and len(cur) >= 32; lines=[l for l in lines if not l.startswith('PAYOUT_ENCRYPTION_KEY=')] if not ok else lines; lines.append('PAYOUT_ENCRYPTION_KEY='+Fernet.generate_key().decode()) if not ok else None; p.write_text('\n'.join(lines)+'\n', encoding='utf-8') if not ok else None; print('PAYOUT_ENCRYPTION_KEY updated' if not ok else 'PAYOUT_ENCRYPTION_KEY already set (left unchanged)')"
```

Without a valid key, payout details cannot be saved and the wallet/admin
payout pages show a clear warning; `manage.py check` reports only the expected
`core.W001` warning. Never commit `.env`.

### 0.3 Migrate and seed

```powershell
.venv\Scripts\python.exe manage.py migrate --noinput
.venv\Scripts\python.exe manage.py seed_demo
```

On a fresh mock-mode database the seed prints:

```text
Demo seed complete (PAYMENT_MODE=mock).
  users=8 categories=4 seller_profiles=3 stores=2 products=8
```

It also creates one real completed order for seller `09000000011` so that
seller has a ledger-derived available balance above 500,000 rials. In mock mode
only, every seeded user gets the obviously fake password `DemoPass-2026!`
(stored as a salted hash; the seed refuses non-mock mode); login is at
`/accounts/login/`. Running `seed_demo` again changes nothing
(`created this run: none`).

### 0.4 Run the web server and scheduler (two terminals)

Terminal 1 (blocks until `Ctrl+C`):

```powershell
.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

Terminal 2 (optional but needed for automatic timers/refunds; blocks):

```powershell
.venv\Scripts\python.exe manage.py run_scheduler
```

Expected first scheduler line:

```text
Scheduler started with 5 job(s): expire_reservations, reconcile_payments, enforce_seller_sla, auto_complete_orders, poll_refunds
```

Open `http://127.0.0.1:8000/`.

Optional sanity checks:

```powershell
.venv\Scripts\python.exe manage.py check
.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
```

With a valid `PAYOUT_ENCRYPTION_KEY`, `check` reports no issues (otherwise only
`core.W001`). `makemigrations --check --dry-run` prints `No changes detected`.

---

## 1. Demo accounts and phone + password login (OD-01 reversed 2026-12-22)

Seeded accounts (mock mode). Every seeded account uses the obviously fake demo
password **`DemoPass-2026!`** (hash stored only; never used in live mode):

| Role | Phone | Notes |
|---|---|---|
| Admin 1 | `09000000000` | Seeded admin (also buyer role). After login: `/manage/` pages, `/demo/controls/` |
| Admin 2 | `09000000009` | Second seeded admin |
| Buyer | `09000000001` (also `...02`, `...03`) | Completed seed order belongs to buyer 1 |
| Seller 1 | `09000000011` | Glow Room (approved, active store, seed wallet > 500,000 rials available) |
| Seller 2 | `09000000012` | Midnight Bites (approved) |
| Seller 3 | `09000000013` | Store `Pending Demo Store`, application pending admin review |

Login (repeat for each role; use separate browsers/incognito or log out with
**خروج** from the nav bar):

1. Open `http://127.0.0.1:8000/accounts/login/`, enter the seeded fake phone
   number and the mock demo password `DemoPass-2026!`, then submit. On success
   you are redirected to `/`.
2. New users open `/accounts/signup/`, enter an Iranian mobile number plus a
   password and confirmation; signup creates a buyer and redirects to
   `/accounts/login/` with a generic message (identical for an already
   registered phone; existing passwords are never overwritten).
3. Optional phone verification in mock mode only: while signed in, open
   `/accounts/otp/request/` and submit your own phone; read the code from
   `/dev/inbox/`, then verify at `/accounts/otp/verify/?phone=<phone>`. This never
   creates an account or signs anyone in and is 404 outside mock mode.
4. Change password at `/accounts/password/change/` (current + new twice; other
   sessions are revoked). Forgot password: an admin opens `/manage/users/`,
   enters a reason and issues a one-time reset link; the user opens it to set a
   new password (30-minute expiry, single use, no SMS; works in live mode too).
5. Logout is a POST form button (**خروج**) in the nav bar; **خروج از همه
   دستگاه‌ها** posts to `/accounts/sessions/revoke/`.
6. **حساب من** (`/account/`) shows only your own profile; sellers also see their
   store, product count, wallet link and masked payout details; `/account/<other
   id>/` is 404.

Notes: generated passwords are salted Django hashes and never logged or shown;
login is rate-limited per IP and per phone and locks out after 5 wrong passwords
in 15 minutes; unknown phone and wrong password show the same Persian error;
password validators (min 8, not all digits, not common, not equal to phone) show
Persian errors next to the field.

---

## 2. Walkthrough A — new buyer: browse → cart → pay (S1) → track order

You will also need a seller and admin account below; you can do the buyer and
seller steps in separate browser windows.

1. **New buyer signup/login:** sign up at `/accounts/signup/` with a fresh fake
   phone such as `09120000001` and a fake password, then log in at
   `/accounts/login/` (section 1). You land on `/` (خانه — home page). The nav
   bar shows **سبد خرید**, **سفارش‌های من**, **حساب من**.
2. **Browse:** on `/`:
   - Categories link from `/` to `/categories/<category_id>/` (shows stores in
     that category).
   - Search form (`GET /search/?q=...`) for a product or store name.
   - Click a product to open `/products/<product_id>/`. It shows price in toman
     (and rials), stock label, description, images if any, and the add-to-cart
     form.
3. **Add to cart:** on `/products/<product_id>/`, set **تعداد** and click
   **افزودن به سبد خرید** (POST `/cart/items/add/`). The cart icon/link
   `/cart/` shows the item. Adding to the cart does **not** reserve stock yet.
4. **Cart:** open `/cart/`. Review the table and price summary. Click
   **ادامه به پرداخت** to open `/checkout/`. (Removing an item posts to
   `/cart/items/remove/`; changing quantity on a conflict uses `/cart/replace/`.)
5. **Checkout review:** `/checkout/` shows items, **جمع اقلام**, **مبلغ قابل
   پرداخت**, minimum order amount, rules summary, a link to `/rules/`, an
   optional **یادداشت تحویل** textarea, and the **پرداخت** button.
6. **Pay (creates order + reservation, redirects to mock gateway):** click
   **پرداخت** (POST `/checkout/start/`). You are redirected to the mock
   gateway's pay page `/mock-gateway/pay/<authority>` (no trailing slash). This
   page has **no card fields**; it only has scenario buttons. Click
   **پرداخت موفق (S1)** (or the default S1 button).
7. **Result:** the mock gateway redirects to the real callback
   `/payment/callback/?Authority=...&Status=OK`; the shop verifies
   server-to-server and shows **نتیجه پرداخت** with:
   `پرداخت با موفقیت انجام شد.` and the order number.
   The order is now `awaiting_seller` / payment `paid` / settlement `held`.
8. **Track order:** open `/orders/` (**سفارش‌های من**) and click the order
   number to open `/orders/<order_id>/`. It shows order status, payment status,
   settlement status, amount in toman, items, payment info (tracking code,
   gateway fee), and the status history timeline. Delivery instructions appear
   only after seller acceptance. Before payment/acceptance a buyer can cancel
   from `/orders/<order_id>/` (POST `/orders/<order_id>/cancel/`).

Failure scenarios available on the same mock pay page (optional):
`S2` failed payment → result page offers **تلاش مجدد پرداخت** (POST
`/checkout/retry/<order_id>/`); `S3` cancel; `S4` closes window without paying
(reservation expires after TTL — demo default 3 minutes — and the expiry job
releases stock); `S5` gateway pays but sends no callback (stays `initiated` /
`pending_payment` until reconciliation after 5 minutes + Run jobs now or the
scheduler); `S6` duplicate callback (must stay idempotent); `S10` forged
callback (rejected 404 with a fixed message, security event written).

---

## 3. Walkthrough B — new seller: register → admin approval → store/product with image

Use a second fresh fake phone, e.g. `09120000002`.

1. **Seller signup/login:** sign up at `/accounts/signup/` with `09120000002`
   and a fake password, then log in at `/accounts/login/`. The new account is a
   buyer; the seller role comes after admin approval.
2. **Apply:** open `/sell/apply/` (**درخواست فروشندگی**). Fill:
   - **نام فروشگاه**: e.g. `Sandbox Demo Shop`
   - **توضیحات**: optional
   - **دسته‌بندی فعالیت**: choose an active category (e.g. `Handmade`)
   - **خوابگاه/ساختمان**: e.g. `خوابگاه نمایشی ۹`
   - check **پذیرش شرایط**
   Submit **ارسال درخواست**. You are redirected to `/sell/status/`
   (**وضعیت درخواست فروشندگی**) showing `pending_review`.
3. **Admin approves:** in an admin browser/incognito, log in at
   `/accounts/login/` as `09000000000` with `DemoPass-2026!`. Open
   `/manage/seller-applications/` (**درخواست‌های
   فروشندگی**). Find the new application row and use its review form: enter a
   non-empty reason and submit **تأیید** (POST
   `/manage/seller-applications/<user_id>/review/` with `action=approve`). On
   success you return to the applications list and the row is `approved`; the
   user gets the seller role.
4. **Seller creates store:** back as the new seller, open `/sell/store/`
   (**فروشگاه من**). Fill **نام فروشگاه**, optional **توضیحات**, choose
   **دسته‌بندی**, enter **دستورالعمل تحویل** (e.g. `تحویل در ورودی خوابگاه
   نمایشی ۹`) and optional **راه تماس تحویل**, then click **ایجاد** (POST
   `/sell/store/`). The store is created active; the page now shows the store
   and a link **مدیریت محصولات** to `/sell/products/`.
5. **Create product:** open `/sell/products/new/` (**افزودن محصول**). Fill:
   - **نام محصول**: e.g. `Sandbox Test Product`
   - **دسته‌بندی**: e.g. `Handmade`
   - **توضیحات**: optional
   - **قیمت (ریال)**: `600000` (rials = 60,000 toman; this gives seller net
     570,000 rials after the 5% commission, enough for the 500,000-rial minimum
     payout in Walkthrough D)
   - **موجودی فیزیکی**: e.g. `5`
   - keep **فعال** checked
   Click **ذخیره** (POST `/sell/products/new/`). You are redirected to
   `/sell/products/` where the product is listed.
6. **Add an image:** open `/sell/products/<product_id>/edit/`
   (**ویرایش محصول**). Under **تصاویر (حداکثر ۳)**, choose a small JPEG/PNG/WEBP
   file in **تصویر محصول** and click **بارگذاری تصویر** (multipart POST to
   `/sell/products/<product_id>/images/`). The image is validated/re-encoded,
   stored privately and shown on the edit page. Public storefront pages serve
   it at `/images/<image_id>/` only while the product is active and the store
   is active.

Notes: the product price field is in rials; pages show toman. Product images
max 3 per product. Existing seeded sellers are `09000000011` (Glow Room) and
`09000000012` (Midnight Bites) if you prefer to use them.

---

## 4. Walkthrough C — seller accepts / marks ready, buyer receives

Use the order created in Walkthrough A (for the new seller's product) or any
paid order. To create an order for the new product, log in as buyer
`09120000001`, open `/products/<new_product_id>/`, add to cart, checkout and
pay with S1 as in Walkthrough A.

1. **Seller:** log in (or switch) as the product's seller, open `/sell/orders/`
   (**سفارش‌های فروش**). Only paid orders of this seller's store are listed.
   Find the order card (shows order number, statuses, buyer display name, total,
   **سهم شما**, and SLA deadline).
   - Click **پذیرش سفارش** (POST `/sell/orders/<order_id>/accept/`). The order
     moves `awaiting_seller` → `accepted`. Buyer now sees delivery instructions
     and delivery contact on `/orders/<order_id>/`.
   - Click **آمادهٔ تحویل شد** (POST `/sell/orders/<order_id>/ready/`). The order
     moves `accepted` → `ready_for_handover`.
   - Alternative buttons on the same page: **رد سفارش** (requires a non-empty
     **دلیل رد**; starts rejection/refund — see Walkthrough E) and **لغو
     سفارش** (requires **دلیل لغو**, only after acceptance).
2. **Buyer:** log in as the buyer, open `/orders/` → `/orders/<order_id>/`.
   Confirm you can see **اطلاعات تحویل** (delivery instructions/contact) and
   the button **سفارش را دریافت کردم** (shown only in `ready_for_handover`).
   Click it (POST `/orders/<order_id>/received/`). The order moves to
   `completed`; payment stays `paid`; settlement becomes `credited`.
3. **Check ledger effect:** as the seller open `/sell/wallet/` (**کیف پول**,
   `/sell/wallet/`): **در انتظار تسویه** drops to 0, **قابل برداشت** increases
   by the seller net (`570,000` rials for the 600,000-rial product). The sales
   table shows buyer display name only (never phone), commission and net. As
   admin, `/manage/reports/` (**داشبورد مالی**) shows the figures derived from
   the ledger; `/manage/orders/` shows the order statuses/history.

---

## 5. Walkthrough D — wallet: payout details → admin approval → payout request → mark paid (simulated)

Use the seller from Walkthrough C (after the completed order gives at least
500,000 rials available), or the seeded seller `09000000011` (Glow Room), which
already has an available balance above 500,000 rials from the seed order.

1. **Seller submits fake payout details:** log in as the seller and open
   `/sell/wallet/` (**کیف پول و گزارش فروشنده**). In **اطلاعات هویتی و شماره
   شبا** enter:
   - **نام و نام خانوادگی قانونی**: `Demo Test Seller`
   - **شماره ملی (۱۰ رقم)**: `0012345678`
   - **شماره شبا (IR و ۲۴ رقم)**: `IR850123456789012345678901`
   Click **ثبت اطلاعات برای تأیید مدیر** (POST `/sell/wallet/payout-details/`).
   The details are stored encrypted and shown masked; **وضعیت** becomes pending
   admin approval. While a payout request is open, changing details is blocked.
2. **Admin approves details:** log in as admin `09000000000` and open
   `/manage/payouts/` (**صف پرداخت فروشندگان**). Under **تأیید اطلاعات هویتی و
   شماره شبا**, find the seller row (masked national ID/IBAN only), enter a
   non-empty **دلیل تأیید (الزامی)** and click **تأیید اطلاعات پرداخت** (POST
   `/manage/payouts/details/<seller_id>/approve/`).
3. **Seller requests payout:** back as the seller on `/sell/wallet/`, under
   **درخواست پرداخت** enter an amount in rials, e.g. `500000` (at least the
   minimum shown, `500,000` rials, and no more than **قابل برداشت**), then click
   **ثبت درخواست پرداخت** (POST `/sell/wallet/payouts/request/`). The wallet
   shows one open request with reference `PO-...`; **در حساب امانی پرداخت**
   (payout hold) increases by the amount and **قابل برداشت** decreases by the
   same amount. Only one open payout request per seller is allowed.
4. **Admin marks paid (simulated):** on `/manage/payouts/`, in the request row
   (under **درخواست‌های پرداخت**), leave **شماره پیگیری بانکی** empty to get the
   generated mock reference `DEMO-<payout_id>`, or type a fake reference, then
   click **ثبت به‌عنوان پرداخت‌شده (شبیه‌سازی)** (POST
   `/manage/payouts/<payout_id>/mark-paid/`). The payout becomes paid and the
   hold is reduced in the ledger.
5. **Verify:** as the seller on `/sell/wallet/`, confirm the payout row shows
   status paid and bank reference `DEMO-<payout_id>` (or your fake reference),
   **در حساب امانی پرداخت** is back to 0, **مجموع پرداخت‌شده تا امروز**
   increases by the amount, and the transactions table shows the ledger
   entries. The raw national ID and IBAN never appear on the page (masked only)
   and are never written to Audit Log.

Other admin payout buttons on the same page: **رد درخواست پرداخت** (requires a
reason; hold returns to available) and, after paid, **ثبت برگشت پرداخت از بانک**
(requires a reason; returns the amount to available). In live mode the
simulated label is hidden, a blank/`DEMO-` bank reference is refused, and a real
bank reference is required.

---

## 6. Walkthrough E — seller rejection, refund failure queue and `MOCK_REFUND_MODE=fail`

This demonstrates that a failed refund is never shown as refunded.

1. **Set refund mode to fail.** As admin open `/demo/controls/`
   (**کنترل‌های نمایش**; linked in nav for admins in mock mode). In the mock
   refund mode control choose **ناموفق (fail)** and submit. (Alternative: set
   environment variable `MOCK_REFUND_MODE=fail` before starting the server;
   environment values override the Demo Controls value in mock mode. To use the
   UI control, leave `MOCK_REFUND_MODE` unset in both the shell and `.env` and
   restart the server. If `MOCK_REFUND_MODE` is set to `success`, choosing fail
   in the UI will not take effect.)
2. **Buyer pays for an order with S1** (Walkthrough A) so the order is
   `awaiting_seller` / `paid` and the seller has taken payment. Use a product
   the target seller owns.
3. **Seller rejects with a reason.** As that order's seller on `/sell/orders/`,
   enter a non-empty **دلیل رد** and click **رد سفارش** (POST
   `/sell/orders/<order_id>/reject/`). The order becomes `rejected` and the
   payment moves to `refund_pending`; a refund request is queued.
4. **Trigger refund polling.** As admin on `/demo/controls/`, click **همین حالا
   کارها را اجرا کن (Run jobs now)** (POST `/demo/controls/run-jobs/`) — or
   wait for the scheduler's `poll_refunds` job (15 s in mock mode). Because the
   refund mode is `fail`, the gateway answers failed: the payment becomes
   `refund_failed`. The buyer order page says the refund did not happen and is
   under admin review (`بازپرداخت انجام نشد و برای بررسی به مدیر ارجاع شد؛ وجه
   شما هنوز بازنگشته است.`), never "refunded".
5. **Admin refund queue:** as admin open `/manage/refunds/` (**صف بازپرداخت‌های
   ناموفق**). The failed refund is listed with a mandatory reason field and
   **تلاش دوبارهٔ بازپرداخت** (POST `/manage/refunds/<refund_id>/retry/`).
   - While refund mode is still `fail`, resubmitting keeps it in the queue as
     failed.
   - In `/demo/controls/` switch refund mode to **موفق (success)**, then retry
     from `/manage/refunds/` with a reason. The gateway confirms; the payment
     becomes `refunded` and a balanced reverse ledger posting is recorded.
6. **Delayed mode (optional):** switch refund mode to **تأخیری (delayed)** and
   repeat a rejection. The gateway answers pending and sets the refund due
   about 60 seconds later; after the due time, Run jobs now (or the scheduler)
   asks the gateway via its real `inquire` path and only confirms `refunded`
   after the gateway answers success. Never claim success before that answer.
7. **Audit trail:** as admin open `/manage/audit/` (**تاریخچهٔ حسابرسی**) and
   search for the refund/payment actions to see the recorded events and masked
   details.

Admin cancellation on `/manage/orders/` (**لغو سفارش**) also requires a reason
and uses the same refund path. Demo Controls also has **بازنشانی داده‌های
نمایشی** (reset): requires typing exactly `RESET-DEMO` and a non-empty reason;
it restores the fresh seeded state inside one transaction and keeps append-only
ledger/audit triggers intact. It is mock-mode + admin only.

---

## 7. Not available (deliberately not built)

These are **NOT AVAILABLE** — do not try to demo them, and do not claim they
work:

| Item | Status |
|---|---|
| CSV export (reports) | NOT AVAILABLE (P1) |
| Notifications | NOT AVAILABLE (P1) |
| Disputes / admin dispute resolution | NOT AVAILABLE (P1) |
| Settings UI (including changing commission %) | NOT AVAILABLE (P1) |
| Buyer transaction-history page | NOT AVAILABLE (P1) |
| Data-health page | NOT AVAILABLE (P1) |
| Admin balance-adjustment UI (BR-36) | NOT AVAILABLE (P1) |
| Gateway scenarios S7, S8, S9, S11 | NOT AVAILABLE |
| Live payment gateway adapter | NOT AVAILABLE — mock only; live mode safely refuses mock config and mock/demo URLs return 404 |
| Real SMS delivery | NOT AVAILABLE — optional phone-verification OTP codes appear only in `/dev/inbox/` in mock mode; login itself uses phone + password |
| Real card entry / bank transfer | NOT AVAILABLE — mock pay page has no card fields; admin records a bank reference manually (`DEMO-<id>` in mock) |

---

## 7.1 Automated smoke script (helper)

To verify the same path without clicking (Django test client, CSRF checks
enabled, against a throw-away scratch PostgreSQL database that is created,
migrated, seeded and dropped automatically):

```powershell
.venv\Scripts\python.exe scripts\sandbox_smoke.py
```

It does not touch the normal demo database, uses a generated in-memory
`PAYOUT_ENCRYPTION_KEY` that is never printed, and uses fake values only. After
each step it prints the order statuses, seller wallet buckets and ledger sums
(balanced, entries sum, seller entries sum, transaction count). It ends with
`SANDBOX SMOKE: PASS` and exit code 0, or prints the failing step and exact
exception with exit code 1. The journey covers: new buyer signup + login with
phone + password → browse/search; new seller application → admin approval → store →
product → image upload → public image serve; buyer cart/checkout → S1 mock
payment + real callback; seller accept → ready → buyer Received; fake payout
details → admin approval → 500,000-rial payout request → admin mark paid
(`DEMO-<id>`); then a second paid order rejected by the seller, refund mode
`fail` leaving it in `/manage/refunds/`, switching to `success` and admin retry
refunding it.

## 8. What is real vs simulated

| Part | Real or simulated |
|---|---|
| Phone + password auth: salted Django password hashes, validators, lockout, rate limits, change-password, admin-issued one-time reset, sessions, roles, CSRF | **Real** application/DB logic |
| Optional phone-verification OTP: hashing, 2-minute expiry, attempt limit, cooldown, mock-only | **Real** application/DB logic (optional verification only, never login) |
| OTP delivery | **Simulated** — shown in mock-only `/dev/inbox/`; no SMS provider |
| Catalog, search, seller onboarding/approval, cart, stock reservation, product images | **Real** |
| Checkout, order/payment state machine, idempotency, callback verification, server-to-server verify/inquire/refund | **Real** server logic |
| Payment gateway provider | **Simulated mock gateway** (`/mock-gateway/`); no card data collected; no live adapter exists |
| Orders, fulfilment, SLA deadlines, auto-complete, cancellation, refunds | **Real** state machine and services |
| Double-entry ledger, wallet buckets, platform fees, append-only triggers | **Real** PostgreSQL data and ledger rules |
| Payout details encryption at rest (Fernet), admin approval, payout request/approve/reject/mark paid/mark failed bookkeeping | **Real** application and ledger logic |
| Bank transfer for a payout | **Simulated/manual external step** — admin records a bank reference; blank reference generates `DEMO-<id>` only in mock mode |
| Mock gateway fee | **Simulated** formula: `min(round(amount × 1%), 60000)` rials |
| Demo timer overrides (3/5/5 minutes) and refund modes | **Real** mock-only settings; refused in live mode |
| Reports, Audit Log, Demo Controls, reset | **Real** DB-backed logic; Demo Controls/reset exist only in mock mode |

Click-through limitations:

- The UI is Persian/RTL with Jalali dates and toman display; form inputs such as
  product price and payout amount are in **rials**.
- The mock pay page only offers scenario buttons (no card/expiry/CVV fields),
  and the page explicitly says no banking data is collected.
- The buyer cannot cancel an order after the seller has accepted it (the page
  tells the buyer to coordinate with the seller using the delivery contact).
- Refunds only move forward after the gateway's asynchronous answer is polled;
  a `refund_pending` or `refund_failed` order is never displayed as refunded.
- Scheduler jobs drive time-based transitions. Without `run_scheduler`, use
  **همین حالا کارها را اجرا کن** on `/demo/controls/` after the threshold
  (e.g. 5 minutes for S5 reconciliation, ~60 seconds for delayed refunds).
- Seeded admins are demo mock admins only; two-admin live bootstrap is not
  built. Never switch to `PAYMENT_MODE=live` for this sandbox demo.

## 9. Redesign, room consent and in-app notifications (2026-12-23)

All steps below were exercised on 2026-12-23 by unit tests, focused feature
tests and real-browser Playwright checks (desktop 1280px and phone 390px); the
screenshots are in `docs/design/screens/`.

### 9.1 What to look at on the new home page

- Open `/`: you see the cream/orange themed header with the DormBiz logo on the
  right (mascot only on narrow phones), search + real active-category chips in
  the middle, and account/bell/cart/seller-CTA on the left (anonymous visitors
  see login/signup instead). The hero, checkered divider, product cards with
  unit/badge/room labels, live feed, weekly best sellers and "خودت کسب‌وکار
  داری؟" card are all rendered from real data.
- The grid initially shows **one row of 4** active in-stock products. Click
  **نمایش بیشتر**: the next row is fetched from `/products/more/?page=1` without
  a page reload and the button disappears when no products remain. With
  JavaScript disabled the same button is a normal `?page=2` link.
- Product cards show the store's real completed-order count ("N سفارش", hidden
  at 0, no stars) and, only when that seller consented, the public room label.

### 9.2 Seller room-consent pop-up

1. Sign in as the seeded non-consenting seller `09000000012` (use the documented
   obviously fake mock demo password in `PRD.md` section 12.4) and open
   `/sell/products/`.
2. The first visit shows the keyboard-accessible modal: choose
   **باشه، نمایش بده** with a short label (e.g. `اتاق 909`) or **نه، ناشناس
   بمونم**. Pressing Escape or the close button records the default anonymous
   choice. Every change writes an audit row.
3. The choice is editable later on `/sell/store/` and its status is shown on
   `/account/` (`account-public-room-consent`). The private `dorm_building` field
   is still never shown publicly. Turning consent off hides the label immediately
   everywhere, including the cached live feed.

### 9.3 Notifications

- Sign in as a buyer/seller; the header bell **پیام‌ها** shows the unread count
  and links to `/notifications/`. The page lists only that user's notifications
  newest first, with **خواندم** (mark one read), **خواندن همه** (mark all read)
  and links to the relevant order/wallet page.
- Paying an order creates the real buyer/seller notifications; completing it
  adds the completion notices and updates the home live feed. Opening another
  user's notification URL returns 404. Notification wording lives only in
  `core/notification_messages.py`.
- Reminder (pending payment near expiry) and 75%-SLA-warning notifications are
  created by the existing scheduler job; run `run_scheduler` once (never two
  schedulers) or use **اجرای کارهای زمان‌بندی‌شده همین حالا** on `/demo/controls/`
  to see them in the demo.

### 9.4 Exact restart commands (PowerShell, from the repo root)

Stop any old `runserver` and `run_scheduler` processes first (Ctrl+C in their
terminals, or stop the old Python processes for this repo). Then:

```powershell
.venv\Scripts\python.exe manage.py migrate
.venv\Scripts\python.exe manage.py seed_demo
# terminal 1:
.venv\Scripts\python.exe manage.py runserver
# terminal 2 (separate terminal, one scheduler only):
.venv\Scripts\python.exe manage.py run_scheduler
```

Then open `http://127.0.0.1:8000/` to see the new home page. For the pop-up use
seller `09000000012` at `/sell/products/`; for notifications sign in as any
seeded buyer/seller and open `/notifications/` (or click the bell).

### 9.5 Automated checks for this change

- `scripts/sandbox_smoke.py` now also proves the home show-more button/link and
  fragment headers, the seller consent pop-up + saved label on `/account/`,
  product unit/badge display, buyer/seller notifications after payment and
  completion, and the consent-gated live feed, and ended with
  `SANDBOX SMOKE: PASS` on 2026-12-23.
- `core/browser_checks.py` has a dedicated redesign test that saves the
  desktop/phone screenshots into `docs/design/screens/` and checks the consent
  modal's Escape-to-anonymous behavior, header bell/unread count, login page and
  My account; the existing five browser checks also pass.

## 10. UX usability fixes Phase A–E (2026-12-24)

### 10.1 What to click

1. **Header/menu:** sign in as buyer, seller or admin. The header shows the
   logo, search, category chips (now Persian: آرایشی و بهداشتی، خوراکی و
   شیرینی، پوشاک، صنایع دستی، سایر), bell, cart (buyer/seller only) and one
   «حساب من» dropdown. The dropdown contains «حساب کاربری من» and the one
   «خروج» button; «خروج از همه دستگاه‌ها» is on `/account/#account-security`.
2. **Role panels:** approved seller opens `/sell/` (پنل فروشنده) for new-order
   and product counts, wallet balance, add-product button and «تاریخچه فروش».
   Admin opens `/manage/` (پنل مدیریت) for «کارهای امروز» counts and all admin
   links. The menu links to both resolve for the right role.
3. **Room pop-up:** a seller with no stored choice sees the modal on `/sell/...`
   with «باشه، نمایش بده», «نه، ناشناس بمونم» and «دیگه نشون نده»; any choice,
   Escape or close persists and it does not reappear.
4. **Product images:** `/sell/products/new/` and product edit accept up to 5
   images (6 rejected before saving). Edit supports move up/down and delete;
   first image is the cover. Product detail has a slideshow (main image,
   thumbnails, prev/next, ArrowLeft/ArrowRight, touch swipe, placeholder if no
   image). `seed_demo` adds one fake demo card image per demo product.
5. **Order progress and help:** buyer `/orders/<id>/` and seller `/sell/orders/`
   show the 5-step progress bar (current step highlighted), «حالا چه کار کنم؟»
   guidance, live countdowns for pending-payment expiry and seller SLA, and
   explicit alert text/badges for cancelled, rejected, refund and disputed
   states. Buyer/seller order lists use colored status badges.
6. **Seller sales history:** `/sell/sales/` shows only the signed-in seller's
   orders, 20 per page, with status filter, Jalali date, product × quantity,
   buyer display name only, amount, commission, net and colored status. Buyer
   phone, Telegram ID and private note never appear; another seller's orders
   never appear. Buyers/anonymous users get 404/redirect. The old
   `/sell/wallet/#sales-history` anchor still exists.
7. **Admin notifications and user contact:** seller application submit,
   payout-details submit, payout request, failed refund and unknown payment each
   create one admin notification per active admin (no sensitive values). A user
   may optionally save a Telegram ID on `/account/` with the privacy sentence.
   Admin `/manage/users/<id>/` shows phone/Telegram/roles/status/store/
   application/recent orders and writes `admin.user_contact_viewed` on each open.
8. **Honest wording:** home hero says «پرداخت آزمایشی با درگاه نمایشی (بدون پول
   واقعی)», checkout says «پرداخت آزمایشی» and explains no real money moves, and
   `/rules/` explains mock payment/refund/payout, hashed-password sign-in,
   display-name-only seller reports and Telegram privacy.

### 10.2 Exact restart commands (PowerShell, from the repo root)

Same as 9.4; migrations are already applied by `migrate`:

```powershell
.venv\Scripts\python.exe manage.py migrate
.venv\Scripts\python.exe manage.py seed_demo
# terminal 1:
.venv\Scripts\python.exe manage.py runserver
# terminal 2 (separate terminal, one scheduler only):
.venv\Scripts\python.exe manage.py run_scheduler
```

Then open `http://127.0.0.1:8000/`; use `/sell/`, `/manage/`, `/sell/sales/`,
`/orders/`, `/account/`, `/rules/` as above.

### 10.3 Automated checks and screenshots

- `scripts/sandbox_smoke.py` now also asserts the slideshow hook, seller
  progress/countdown before accept, completed and rejected buyer progress/alerts,
  `/sell/` and `/manage/` panels, `/sell/sales/` isolation (no buyer phone) and
  honest home/rules wording; run on 2026-12-24 printed `SANDBOX SMOKE: PASS`.
- `core/browser_checks.py` has a new real-Chrome test for buyer/seller/admin
  account menus, panels, slideshow, order progress with ticking countdown, and
  sales history at desktop and 390px phone; full file result **7 passed in
  114.49s**. Screenshots are in `docs/design/screens/`:
  `desktop-`/`phone-` + `account-menu-buyer.png`, `account-menu-seller.png`,
  `account-menu-admin.png`, `seller-panel.png`, `admin-panel.png`,
  `product-slideshow.png`, `buyer-order-progress.png`,
  `seller-order-progress.png`, `sales-history.png`, plus refreshed
  `home`, `home-more`, `login`, `account`, `account-seller`, `notifications`,
  `room-popup`.
- Five checks on the final tree: `pytest -q -s` **544 passed, 1 warning, 494
  subtests passed in 194.48s**; `manage.py test --noinput` **Ran 544 tests in
  184.037s, OK**; `ruff check .` **All checks passed!**; `manage.py check`
  **System check identified no issues (0 silenced).**;
  `makemigrations --check --dry-run` **No changes detected**.
- Excluded/unmodified content: reports escrow labels pinned by
  `reports/tests.py`, admin audit-log/refund/payout queue wording, mock
  gateway/dev-inbox internals and live-mode-only pages; no URL removed and no
  payment/ledger/refund/wallet/reservation/order-state/auth logic changed.

## 11. Seller store settings, permanent delete, strict stock/price and the full journey (2026-12-25)

Everything in this section is on branch `feat/seller-store-settings` and uses
generic fake data only (the phone numbers and passwords below are invented for
the sandbox). It was exercised by unit tests, real-Chrome browser checks
(desktop 1280×800 and phone ~390×844) and the two-account journey described in
11.6. Screenshots are in `docs/design/screens/` and
`docs/design/screens/journey/`.

### 11.1 Store settings and visibility

1. Sign in as a seller and open `/sell/store/` (or «حساب من → فروشگاه من»).
   The page shows the store name/status, the edit form, the visibility panel
   «وضعیت فروشگاه», room-label consent and «حذف دائمی فروشگاه».
2. Edit the name/description/category/delivery fields and press «ذخیرهٔ
   اطلاعات فروشگاه». Store names are not unique across sellers; a seller can
   still have only one store, so creating a second store returns an error.
3. Under «وضعیت فروشگاه» open «غیرفعال کردن فروشگاه» and press «تأیید
   غیرفعال‌سازی فروشگاه». An inactive store and its products disappear from the
   home page, categories, search and product detail (buyers get 404); new
   purchases are blocked in the cart, on checkout and on the server. Paid
   orders placed before deactivation can still be accepted, marked ready and
   received. «فعال‌سازی دوبارهٔ فروشگاه» brings the store back.
4. A seller with no store yet and an approved account sees the real «ایجاد
   فروشگاه» form on `/sell/store/` right after the room-consent pop-up.

### 11.2 Permanent soft delete

1. On `/sell/store/` open «حذف دائمی فروشگاه». Read the short Persian
   explanation (what disappears, what stays, that it cannot be undone).
2. If any blocker exists, the page lists it in `#store-delete-blockers`
   (unfinished order including pending payment, open refund, open payout
   request, positive wallet balance, active stock reservation) and only lets
   you type the store name after they are resolved.
3. Otherwise type the **exact** store name in «نام دقیق فروشگاه را بنویس» and
   press «حذف دائمی فروشگاه». The server also requires the explicit
   `confirm=1` field, so a hand-crafted POST without it is rejected.
4. After deletion the store row stays with `status='deleted'` and `deleted_at`
   set; products are hidden everywhere and deactivated in the same transaction.
   `/sell/store/` becomes read-only with the notice «این فروشگاه به‌صورت دائمی
   حذف شده و فقط خواندنی است…»; orders, wallet and sales history remain
   available, and the same account cannot create a new store.

### 11.3 Stock and price validation

- `/sell/products/new/` and product edit: «موجودی فیزیکی» accepts only
  non-negative whole numbers (empty, decimals, negatives and mixed text such as
  `5 بسته` are rejected; Persian digits such as `۸` are accepted and stored as
  `8`). The unit goes in «واحد». «قیمت (ریال)» must be a positive whole
  number. The same rules run on the server; the browser check shows the inline
  Persian errors and the saved values.
- When editing a product with reserved stock (`stock_reserved > 0`), the form
  shows the reserved-stock note with the reserved number, and trying to set
  stock below the reserved amount fails with a Persian error naming that
  number.

### 11.4 The full manual journey (buyer → seller → admin)

Use separate browser profiles/incognito windows for buyer A and seller B; admin
can be a third window. Seeded accounts in `PRD.md` section 12.4 still work.

1. **Buyer A:** sign up `09121110001` / `JourneyPass-A-2026!`, log in, set a
   display name (`سارا خریدار آزمایشی`), buy a seeded Glow Room product from
   the home page with scenario S1. The result page says «پرداخت با موفقیت
   انجام شد.» and the order is «در انتظار فروشنده».
2. **Seller B:** sign up `09121110002` / `JourneyPass-B-2026!`, set display
   name `رضا فروشنده آزمایشی`, «حساب من → شروع فروشندگی», fill the application
   (store name `کافهٔ شبانه`, category `سایر`) and submit; `/sell/status/`
   shows «در انتظار بررسی».
3. **Admin:** sign in `09000000000`, open the bell — see the seller-application
   notification — then «حساب من → پنل مدیریت» → «کارهای امروز» → seller
   applications, fill the required reason and approve B.
4. **Seller B:** open the approval notification, click «فروشگاه من», in the
   room-consent pop-up choose «باشه، نمایش بده» with `اتاق ۲۰۵`, then create the
   store (category «خوراکی و شیرینی»), and on `/sell/products/new/` add a
   product with price `4000000`, unit `بسته`, badge `تازه`, stock `۸` and three
   fake images. `/sell/products/` says «محصول ذخیره شد.».
5. **Public surfaces:** home, `/categories/<id>/`, `/search/?q=...` and the
   product page show the store name, `📍 اتاق 205`, the badge and a working
   three-image slideshow.
6. **Happy order:** A buys B's product (S1). The order page shows the current
   step «در انتظار فروشنده», «حالا چه کار کنم؟» guidance and a ticking
   countdown. B gets the new-order notification, accepts and marks ready on
   `/sell/orders/`. A sees «اطلاعات تحویل» + B's delivery instructions and
   presses «سفارش را دریافت کردم». B's wallet moves the seller net from pending
   to available.
7. **Payout:** B submits fake legal name `Demo Test Seller`, fake national ID
   `0012345678`, fake IBAN `IR850123456789012345678901` on `/sell/wallet/`
   (masked on the page). Admin approves on `/manage/payouts/`, B requests the
   full available amount, admin marks it paid with a fake bank reference; the
   wallet shows the payout reference and masked IBAN only.
8. **Failure flows:**
   - *Seller rejects:* new S1 order → B rejects with reason `ناموجود شد` → A
     sees «فروشنده سفارش را رد کرد و مبلغ به‌طور کامل بازپرداخت شد.» after the
     admin runs jobs from `/demo/controls/`.
   - *Buyer abandons payment:* on the mock gateway choose «بستن پنجره پرداخت»
     (S4); the order stays «در انتظار پرداخت» with a ticking countdown and the
     guidance «هنوز پرداختی انجام نشده است…».
   - *Seller misses SLA:* admin sets `seller_sla_min` to `1` on
     `/demo/controls/` (restoring it to `5` afterwards). After the deadline
     (in the automated journey the test backdates only that order's
     `sla_deadline_at` in the DB) running jobs cancels and fully refunds the
     order; A sees «این سفارش لغو شد و مبلغ به‌طور کامل بازپرداخت شد.».
   - *Store deactivated midway:* A adds the product to the cart again and B
     deactivates the store. Cart shows «ناموجود یا موجودی ناکافی» and the alert
     «یک یا چند قلم سبد خرید دیگر قابل خرید نیست…»; checkout shows the block
     alert and `#pay-btn` returns the server error «یکی از اقلام دیگر در دسترس
     نیست؛ سبد را بررسی کنید.» without creating an order. The earlier paid
     order still goes accept → ready → received and its net reaches B's wallet.
9. **Screenshots:** all 31 steps above are saved as
   `docs/design/screens/journey/01-…png` … `31-seller-wallet-final.png`.

### 11.5 Exact restart commands (PowerShell, from the repo root)

This branch adds migration `core/migrations/0009_store_deleted_at.py`, so run
`migrate` before starting:

```powershell
.venv\Scripts\python.exe manage.py migrate
.venv\Scripts\python.exe manage.py seed_demo
# terminal 1:
.venv\Scripts\python.exe manage.py runserver
# terminal 2 (separate terminal, one scheduler only):
.venv\Scripts\python.exe manage.py run_scheduler
```

Then open `http://127.0.0.1:8000/`.

### 11.6 Automated checks and screenshots

- `core/tests_store_settings.py` covers store edit/visibility, soft delete and
  blockers, delete permissions, hidden products, whole-number stock/price
  parsing (Persian digits too), reserved-stock note/error and uniqueness rules.
- `core/browser_checks.py` now also has:
  `test_store_settings_and_product_form_real_browser` (store edit, validation,
  reserved note/error, delete panel/blockers, deleted read-only store at
  desktop + phone) and
  `test_store_soft_delete_and_room_consent_modal_real_browser` (real Chrome
  soft-delete + room-consent modal);

  `test_two_account_buyer_seller_admin_journey_real_browser` (desktop
  1280×800): the full buyer → seller → admin journey including all failure
  flows above. The only non-UI step is the test-only ORM backdating of one
  order's seller SLA deadline after the timer was set through Demo Controls;
  everything else clicks real visible links/buttons.
- Screenshots in `docs/design/screens/`:
  `desktop-`/`phone-` + `seller-store.png`, `seller-store-validation.png`,
  `seller-store-delete-panel.png`, `seller-store-blockers.png`,
  `store-deleted.png`, `store-room-consent-modal.png`, `product-form.png`,
  `product-form-validation.png`, `product-reserved-note.png`,
  `product-reserved-error.png`; plus journey screenshots in
  `docs/design/screens/journey/`.
- Final five checks and exact counts are recorded in `PROGRESS.md` under the
  2026-12-25 entry (pytest, `manage.py test`, `ruff check .`, `manage.py
  check`, `makemigrations --check --dry-run`, run one at a time).
