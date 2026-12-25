# ConnectHive HRMS — Employee Mobile App API Guide (Flutter)

Audience: Flutter developers building the **employee self-service** app.
Source of truth: the live OpenAPI schema at `GET /openapi.json` (and Swagger at `/docs` in non-production).
Generated from the backend code as of 2026-12-14. Field lists below are copied from the real schemas; when this
guide and `/openapi.json` disagree, trust `/openapi.json`.

---

## 1. Basics

### 1.1 Base URL — one host per company

The backend is **multi-tenant by hostname**. The company is chosen by the `Host` the request is sent to, not by a
header or a field:

```
https://<company-slug>.<base-domain>/api/v1/...      e.g. https://acme.hrms.example.com/api/v1/auth/login
https://<custom-domain>/api/v1/...                    if the company has a verified custom domain
```

So the app must know the company host **before** sign-in. Typical flow:

1. User types the company code (slug) or the app reads it from a deep link / QR.
2. App builds `https://<slug>.<base-domain>` and calls `GET /api/v1/auth/host` (public) to confirm it exists and
   to get the name, logo and the sign-in methods offered.
3. Persist the host; every later call goes to it.

`GET /api/v1/auth/host` → `200`

```json
{
  "kind": "tenant_subdomain",
  "hostname": "acme.hrms.example.com",
  "tenant_name": "Acme Pvt Ltd",
  "tenant_status": "active",
  "tenant_logo_url": null,
  "sso": false,
  "sso_name": null,
  "otp": true
}
```

`kind` is `apex | platform | tenant_subdomain | custom_domain`. Only `tenant_subdomain` and `custom_domain` are
valid for the employee app. An unknown company returns `404 {"error":{"code":"unknown_tenant",...}}`; a suspended
one returns `403 tenant_inactive`.

**Local development.** An emulator cannot resolve `acme.localhost`. Point Dio at the dev machine
(`http://10.0.2.2:8000` for the Android emulator, or the LAN IP) and set the `Host` header explicitly to
`acme.localhost` (works on dart:io; not on Flutter web). The dev server must list `localhost` in
`TENANT_BASE_DOMAINS` (the default).

### 1.2 Request conventions

| Item | Rule |
|---|---|
| Content type | `application/json` unless the endpoint says multipart |
| Auth | `Authorization: Bearer <access_token>` on every call except the public auth ones |
| IDs | UUID strings (notifications and punches use integer ids) |
| Dates | `YYYY-MM-DD`; timestamps are ISO-8601 with offset (UTC) |
| Money / decimals | **strings** (`"12500.00"`, leave days `"1.5"`). Parse with `Decimal`, never `double` |
| Optimistic locking | Records with `version` must send the `version` you read; a stale one gets `409 conflict` |
| Request id | Optional `X-Request-ID` (≤ 64 chars). Every response echoes `X-Request-ID` — log it for support |
| Caching | API responses carry `Cache-Control: no-store`; don't cache sensitive data on disk |

### 1.3 Pagination

Paged lists return:

```json
{ "items": [ ... ], "total": 42, "page": 1, "page_size": 25, "pages": 2 }
```

Query: `page` (≥ 1), `page_size` (1–200 on most lists; some cap at 100 or 50). Some endpoints return a plain JSON
array instead (noted below). `GET /me/timeline` uses `has_more` instead of `total/pages`.

### 1.4 Errors

Every error has the same envelope:

```json
{
  "error": {
    "code": "validation_failed",
    "message": "Request validation failed",
    "details": [{ "field": "end_date", "message": "Input should be a valid date" }],
    "request_id": "6f1c0e..."
  }
}
```

| HTTP | `code` | App behaviour |
|---|---|---|
| 400 | `bad_request` (or a specific code) | Show `message` |
| 401 | `unauthenticated` | Try refresh once (§2.4); if that fails → sign-in screen |
| 403 | `forbidden` | Hide/disable the feature; the role lacks the permission |
| 403 | `entitlement_denied` | Feature not in the company's plan — hide the module |
| 403 | `email_not_verified`, `tenant_inactive` | Show message, block |
| 404 | `not_found`, `unknown_tenant` | — |
| 409 | `conflict` | Reload the record (stale `version` or duplicate) |
| 413 | `payload_too_large` | File too big |
| 422 | `validation_failed` | Map `details[].field` to form fields |
| 423 | `account_locked` | Too many failed sign-ins; show message |
| 429 | `rate_limited` | Wait `Retry-After` seconds, then retry |
| 500 | `internal_error` | Generic message + `request_id` |

Rate limits: ~1200 requests/minute per client for the general API; sign-in, forgot-password and OTP have much
lower limits. Always honour `Retry-After`.

---

## 2. Authentication

### 2.1 Tokens

* **Access token** — JWT, `expires_in` = 900 s (15 min). Sent as `Authorization: Bearer`.
* **Refresh token** — sent by the server **only as a cookie**: `hrms_refresh`, `HttpOnly`, `Path=/api/v1/auth`,
  host-only, `Secure` in production, valid 7 days, **rotated on every refresh**.

There is no refresh token in the JSON body. A Flutter app must therefore keep a **persistent cookie jar** for the
company host (`dio_cookie_manager` + `cookie_jar`'s `PersistCookieJar`, stored in app-private storage). Keep the
access token in memory (or `flutter_secure_storage`). Never log either.

### 2.2 Sign-in methods

`GET /api/v1/auth/login-methods` (public) → `{"password": true, "sso": false, "sso_name": null, "otp": true}`

SSO is a browser redirect flow; it is out of scope for this guide (use password or OTP in the app).

### 2.3 Password sign-in (+ MFA)

`POST /api/v1/auth/login`

```json
{ "email": "priya@acme.com", "password": "••••••••" }
```

**Response A — signed in** (`200`, sets the `hrms_refresh` cookie):

```json
{
  "access_token": "eyJhbGciOi...",
  "token_type": "bearer",
  "expires_in": 900,
  "user": {
    "id": "3b1c...", "email": "priya@acme.com", "full_name": "Priya Shah", "email_verified": true,
    "scope": "tenant",
    "role": { "code": "employee", "name": "Employee" },
    "permissions": ["attendance:punch", "leave:request", "payslips:read:self", "..."],
    "tenant": { "id": "...", "name": "Acme Pvt Ltd", "slug": "acme", "status": "active",
                "hostname": "acme.hrms.example.com", "timezone": "Asia/Kolkata", "default_currency": "INR" },
    "employee": { "id": "9d2e...", "employee_code": "EMP-0012", "full_name": "Priya Shah",
                  "department": "Engineering", "designation": "Software Engineer" }
  }
}
```

**Response B — second factor needed** (`200`, no cookie yet):

```json
{ "mfa_required": true, "kind": "verify", "challenge_token": "<opaque>", "expires_in": 300 }
```

Tell the two apart with `json['mfa_required'] == true`.

* `kind: "verify"` → ask for the 6-digit authenticator code (or a recovery code) and call
  `POST /api/v1/auth/mfa/verify` with `{"challenge_token": "...", "code": "123456"}` → `TokenResponse`.
* `kind: "setup"` → the company requires MFA and the user has none yet:
  1. `POST /api/v1/auth/mfa/setup` `{"challenge_token": "..."}` → `{"secret", "otpauth_uri", "qr_svg"}`.
     Show the QR (`flutter_svg` for `qr_svg`) or offer "open in authenticator" with `otpauth_uri`.
     Do not store or log `secret`.
  2. `POST /api/v1/auth/mfa/setup/confirm` `{"challenge_token": "...", "code": "123456"}` →
     `{"recovery_codes": ["..."], "session": TokenResponse}`. Show the recovery codes **once** and ask the user to
     save them; then sign in with `session`.

`code` accepts 6–20 characters (TOTP or recovery code). The challenge expires after `expires_in` seconds.

### 2.4 Refresh

`POST /api/v1/auth/refresh` — no body. **Required header: `X-Requested-With: XMLHttpRequest`**, plus the
`hrms_refresh` cookie from the jar. Returns a new `TokenResponse` and rotates the cookie.

Rules:

* Refresh on `401`, once, then replay the original request. If refresh itself returns 401 → sign out locally.
* Serialise refreshes (one in flight at a time); the old cookie stops working as soon as it is rotated, so two
  parallel refreshes would log the user out.
* Optionally refresh proactively when `expires_in` is nearly used up.
* `GET /api/v1/auth/me` returns the same `user` object (`MeOut`) — use it on app start after a refresh.

### 2.5 OTP (phone) sign-in

Only when `login-methods.otp` is true and the user has a verified phone.

1. `POST /api/v1/auth/otp/request` `{"phone": "+919876543210"}` → `202`
   `{"challenge_id": "...", "expires_in": 300, "resend_after": 60, "message": "..."}` (same answer whether or not
   the number is known).
2. `POST /api/v1/auth/otp/verify` `{"challenge_id": "...", "code": "123456"}` → `TokenResponse` **or**
   `MfaRequiredResponse` (continue as §2.3).

### 2.6 Logout, passwords

| Call | Body | Result |
|---|---|---|
| `POST /auth/logout` (header `X-Requested-With: XMLHttpRequest`) | — | `204`, revokes this session's refresh token and clears the cookie. Also clear the jar + access token locally. |
| `POST /auth/forgot-password` | `{"email"}` | `202 {"message"}` (always generic) |
| `POST /auth/reset-password` | `{"token","new_password"}` | `200 {"message"}` — token comes from the e-mail link |
| `POST /auth/change-password` | `{"current_password","new_password"}` | `204` |

### 2.7 Managing my MFA and phone (account screen)

| Call | Body | Response |
|---|---|---|
| `GET /me/mfa` | — | `{enabled, enabled_at, recovery_codes_remaining, policy, required, setup_pending}` |
| `POST /me/mfa/setup` | — | `{secret, otpauth_uri, qr_svg}` |
| `POST /me/mfa/enable` | `{"code"}` | `{recovery_codes, session}` — replace your access token with `session` |
| `POST /me/mfa/recovery-codes` | `{"code","password"}` | `{recovery_codes}` (new set; old ones die) |
| `POST /me/mfa/disable` | `{"code","password"}` | `TokenResponse` (refused when `required` is true) |
| `GET /me/sign-in/phone` | — | `{phone, verified, otp_available}` |
| `POST /me/sign-in/phone/code` | `{"phone"}` | `202 OtpChallengeOut` |
| `POST /me/sign-in/phone/verify` | `{"challenge_id","code"}` | `PhoneStatus` |
| `DELETE /me/sign-in/phone` | — | `PhoneStatus` |

---

## 3. Home & profile

### 3.1 Home dashboard — one call

`GET /api/v1/me/dashboard` — everything for the home screen. Each section has `available` and, when false, a
`reason`: `not_in_plan | no_permission | no_employee_record | not_configured`. Hide sections that are not available.

```json
{
  "has_employee_record": true,
  "welcome": { "full_name": "Priya Shah", "employee_code": "EMP-0012", "designation": "Software Engineer",
               "department": "Engineering", "manager": {"id": "...", "employee_code": "EMP-0003", "full_name": "R. Iyer"},
               "date_of_joining": "2024-04-01", "has_photo": false, "profile_completion": 80, "missing": ["phone"] },
  "attendance": { "available": true, "work_date": "2026-12-14", "status": "present", "day_type": "working",
                  "first_in": "2026-12-14T03:32:10Z", "last_out": null, "worked_minutes": 214,
                  "clocked_in": true, "can_clock_in": false, "can_clock_out": true, "time_zone": "Asia/Kolkata" },
  "leave": { "available": true, "balances": [{"leave_type": "Casual Leave", "available": "6.5", "pending": "1"}],
             "pending_requests": 1,
             "upcoming": [{"id": "...", "leave_type": "Casual Leave", "start_date": "2026-12-24", "end_date": "2026-12-24", "days": "1"}] },
  "payroll": { "available": true, "payslip_id": "...", "period_name": "November 2026", "pay_date": "2026-11-30",
               "net": "84500.00", "currency": "INR", "payment_status": "paid", "payslip_count": 8 },
  "documents": { "available": true, "total": 4, "recent": [], "required_total": 3, "required_done": 2, "missing_required": ["PAN Card"] },
  "requests": { "attendance_corrections": 0, "leave": 1, "overtime": 0, "expenses": 1, "profile_corrections": 0, "open_tasks": 2 },
  "notifications": { "available": true, "unread": 3, "recent": [{"id": 101, "title": "Leave approved", "link": "/leave", "read_at": null, "created_at": "..."}] },
  "announcements": { "available": true, "unread": 1, "recent": [{"id": "...", "title": "Holiday list 2027", "published_at": "...", "read": false}] },
  "generated_at": "2026-12-14T07:05:00Z"
}
```

### 3.2 Profile

| Call | Notes |
|---|---|
| `GET /me/profile` | Own `EmployeeOut` without compensation |
| `GET /me/profile/policy` | `{can_edit_display_name, editable_fields[], correctable_fields[]}` — drive the edit form from this |
| `PATCH /me/profile` | `{"version": 7, "display_name"?, "preferred_language"?, "personal_email"?, "phone"?, "address"?}` |
| `GET /me/profile/correction-requests` | Array of my correction requests |
| `POST /me/profile/correction-requests` | `{"field": "date_of_birth", "requested_value": "1995-02-11", "reason": "Typo in records"}` → `201` |
| `POST /me/profile/correction-requests/{id}/cancel` | — |
| `GET /me/timeline?type=leave&type=document&page=1` | `{employee_id, items[{id,type,title,detail,occurred_at,actor,link}], page, page_size, has_more, types[]}` |

`EmployeeOut` key fields: `id, employee_code, first_name, middle_name, last_name, full_name, display_name,
work_email, personal_email, phone, work_phone, address, date_of_birth, gender, status, employment_type,
date_of_joining, department{id,name}, designation{id,name}, location{id,name}, manager{id,employee_code,full_name},
preferred_language, has_photo, version, can_edit`.

Correctable `field` values: `first_name, middle_name, last_name, date_of_birth, gender, work_phone, date_of_joining,
employment_type, department_id, designation_id, location_id, manager_id` (HR approves).

---

## 4. Attendance

### 4.1 Today and simple punch

| Call | Body | Response |
|---|---|---|
| `GET /attendance/today` | — | `TodayStatus` |
| `POST /attendance/clock-in` | `{"source": "mobile"}` | `TodayStatus` |
| `POST /attendance/clock-out` | `{"source": "mobile"}` | `TodayStatus` |

Always send `"source": "mobile"`. Drive the button from `can_clock_in` / `can_clock_out`, not from local state.

```json
{
  "work_date": "2026-12-14",
  "clocked_in": true, "can_clock_in": false, "can_clock_out": true,
  "time_zone": "Asia/Kolkata",
  "summary": { "id": "...", "work_date": "2026-12-14", "status": "present", "is_working_day": true,
               "scheduled_start": "2026-12-14T03:30:00Z", "scheduled_end": "2026-12-14T12:30:00Z",
               "scheduled_minutes": 540, "first_in": "2026-12-14T03:32:10Z", "last_out": null, "is_open": true,
               "worked_minutes": 214, "break_minutes": 0, "late_minutes": 2, "early_departure_minutes": 0,
               "overtime_eligible_minutes": 0, "leave_days": "0", "has_correction": false, "shift_name": "General" },
  "punches": [{ "id": 5531, "kind": "in", "occurred_at": "2026-12-14T03:32:10Z", "work_date": "2026-12-14",
                "source": "mobile", "voided_at": null, "correction_request_id": null }],
  "schedule": { "work_date": "2026-12-14", "is_working_day": true, "day_type": "working", "shift_name": "General",
                "scheduled_start": "...", "scheduled_end": "...", "scheduled_minutes": 540, "holiday_name": null }
}
```

### 4.2 Verified punch (selfie / location)

Some companies require a selfie and/or GPS at clock-in. Check first:

`GET /attendance/verification/mine` →

```json
{ "selfie_mode": "required", "location_mode": "optional", "purpose_text": "We record ...",
  "consent_version": 2, "selfie_consent": false, "location_consent": true, "exempt": false,
  "outside_action": "flag", "max_accuracy_m": 100, "selfie_retention_days": 30,
  "location_retention_days": 90, "verified_punch_required": true }
```

* Modes: `off | optional | required`. If `verified_punch_required` is true, the plain clock-in/out endpoints will
  be refused — use the verified endpoint.
* Consent: show `purpose_text`, then `POST /attendance/verification/consent` `{"kind": "selfie", "version": 2}`.
  Withdraw with `DELETE /attendance/verification/consent/selfie`.
* Optional pre-check (nothing stored): `POST /attendance/location-check`
  `{"latitude": 19.07, "longitude": 72.87, "accuracy_m": 15}` →
  `{"result", "geofence", "distance_m", "max_accuracy_m", "accepted"}`.

`POST /attendance/verified-punch/{in|out}` — **multipart/form-data**:

| Field | Type | Notes |
|---|---|---|
| `latitude`, `longitude` | number | omit when unavailable |
| `accuracy_m` | int | from the GPS reading |
| `location_error` | `permission_denied \| unavailable \| timeout \| unsupported` | send instead of coordinates when you could not get a fix |
| `selfie` | file (JPEG/PNG/WebP) | front camera image |
| `selfie_error` | string | reason when the camera is unavailable |
| `source` | `mobile` | |

Response: `TodayStatus`.

### 4.3 History, schedule, corrections

| Call | Notes |
|---|---|
| `GET /attendance/records?start=2026-12-01&end=2026-12-31&page=1&page_size=31` | Own days (`Page<DailyAttendanceOut>`) — employees only see their own |
| `GET /attendance/records/{employee_id}/{work_date}` | `{summary, punches[], corrections[]}` — pass your own `employee.id` |
| `GET /attendance/schedule?start=...&end=...` | Array of `ScheduleDay` |
| `GET /rosters/me?start=...&end=...` | Roster shifts (if the company uses rosters) |
| `POST /attendance/corrections` | `{"work_date": "2026-12-10", "requested_in": "2026-12-10T03:30:00Z", "requested_out": "2026-12-10T12:30:00Z", "reason": "Forgot to clock out"}` → `201` |
| `GET /attendance/corrections?mine=true&status=pending` | Paged |
| `POST /attendance/corrections/{id}/cancel` | — |
| `GET /attendance/corrections/{id}/history` | Array of `{action, actor_user_id, comment, data, created_at}` |

---

## 5. Leave

| Call | Notes |
|---|---|
| `GET /leave/types` | Array of `{id, name, code, description, is_paid, allow_half_day, color, status, current_policy}` |
| `GET /leave/balances` | Array of `{leave_type{id,name,code,color,is_paid}, balance, pending, available, taken_this_year, allow_negative}` |
| `POST /leave/requests/preview` | Same body as create → `{days, working_days[], excluded[], balance_before, balance_after, problems[]}`. Show `problems` before submitting |
| `POST /leave/requests` | Create → `201 LeaveRequestOut` |
| `GET /leave/requests?mine=true&status=pending&page=1` | Paged |
| `GET /leave/requests/{id}` | — |
| `POST /leave/requests/{id}/cancel` | `{"comment": "Plans changed"}` |
| `POST /leave/requests/{id}/attachment` | multipart `file` — PDF/PNG/JPEG/WebP ≤ 5 MB, own pending request (needed when `attachment_required`) |
| `GET /leave/requests/{id}/attachment` | File bytes |
| `GET /leave/requests/{id}/history` | Approval trail |
| `GET /leave/calendar?start=...&end=...` | `{start, end, entries[], holidays[]}` — team calendar as the user may see it |

Create body:

```json
{
  "leave_type_id": "0f6b...",
  "start_date": "2026-12-24",
  "end_date": "2026-12-26",
  "start_session": "full",
  "end_session": "first_half",
  "reason": "Family function"
}
```

Sessions: `full | first_half | second_half` (half days only if the type has `allow_half_day`). Do not send
`employee_id` from the employee app.

`LeaveRequestOut`: `id, leave_type, start_date, end_date, start_session, end_session, days, reason, status,
reviewed_at, review_comment, cancelled_at, created_at, has_attachment, attachment_required`.

**Comp-off** (if enabled): `GET /comp-off/eligible-days` → `{items[], checked_days}`;
`POST /comp-off/requests` `{"work_date", "days": "1", "reason"}`; `GET /comp-off/requests?scope=mine`
(`{items, total, page, page_size}`); `POST /comp-off/requests/{id}/cancel`; `GET /comp-off/balance` →
`{enabled, leave_type_id, balance, credits[], usage[]}`. These responses are untyped in OpenAPI; the request item
has `id, work_date, day_type, worked_minutes, extra_minutes, days, reason, status, review_comment, reviewed_at,
expires_on, expired_days, created_at`.

---

## 6. Payslips

| Call | Notes |
|---|---|
| `GET /payslips/mine?year=2026` | Array of `{id, number, employee, period_name, pay_date, currency, net, issued_at, payment_status}` |
| `GET /payslips/{id}` | `{id, number, employee, issued_at, content{...}, statutory_note, payment_status}` — `content` is the frozen payslip (earnings, deductions, totals) |
| `GET /payslips/{id}/pdf` | `application/pdf` bytes, with Bearer auth |

PDF download in Dart:

```dart
final res = await dio.get<List<int>>(
  '/payslips/$id/pdf',
  options: Options(responseType: ResponseType.bytes),
);
final file = File('${(await getTemporaryDirectory()).path}/payslip_$id.pdf');
await file.writeAsBytes(res.data!, flush: true);
await OpenFilex.open(file.path); // or share_plus
```

Store payslips in the temporary or app-private directory, not public storage; delete them after viewing.

**Tax declaration (India):**
`GET /tax-declarations/windows` (open periods), `GET /tax-declarations/items` (what can be declared),
`GET /tax-declarations/mine?financial_year=2026-27` (`DeclarationOut` or `null`), and
`PUT /tax-declarations/mine` with:

```json
{
  "financial_year": "2026-27", "regime": "old", "submit": false,
  "lines": [{"item_id": "...", "amount": "150000", "note": "PPF + ELSS"}],
  "rent": [{"from": "2026-04", "to": "2027-03", "monthly_rent": "25000", "metro": true, "landlord_name": "...", "landlord_pan": "..."}],
  "home_loan": null,
  "previous_employer": null
}
```

`submit: true` sends it for review.

---

## 7. Expenses

Flow: create a claim (draft), add items, attach receipts, submit.

| Call | Body / notes |
|---|---|
| `GET /expenses/categories` | Array of `{id, name, code, description, max_amount, receipt_required_above, status}` |
| `POST /expenses/claims` | `{"title": "Client visit Pune"}` → `201 ClaimOut` |
| `GET /expenses/claims?mine=true&status=draft` | Paged |
| `GET /expenses/claims/{id}` | `ClaimOut` with `items[]` and `problems[]` |
| `PATCH /expenses/claims/{id}` | `{"title"}` |
| `POST /expenses/claims/{id}/items` | `{"category_id", "expense_date": "2026-12-10", "description": "Cab", "merchant": "Uber", "amount": "640.00"}` → `201 ClaimOut` |
| `DELETE /expenses/claims/{id}/items/{item_id}` | → `ClaimOut` |
| `POST /expenses/claims/{id}/items/{item_id}/receipt` | multipart `file`: PDF/PNG/JPEG/WebP ≤ 5 MB |
| `GET /expenses/claims/{id}/items/{item_id}/receipt` | File bytes |
| `POST /expenses/claims/{id}/submit` | Check `problems[]` is empty first |
| `POST /expenses/claims/{id}/cancel` | — |
| `GET /expenses/claims/{id}/history` | Approval trail |

`ClaimOut`: `id, number, title, currency, total_amount, status, submitted_at, reviewed_at, review_comment,
reimburse_via_payroll, reimbursement_reference, reimbursed_at, created_at, version, items[{id, category_id,
category_name, expense_date, description, merchant, amount, has_receipt, receipt_name}], problems[]`.

**Receipt scan (OCR) first, item later** (optional feature):

1. `POST /expenses/receipts` multipart `file` → `201 {id, status, verified:false, extracted, merchant, receipt_date,
   amount, currency, tax_amount, duplicate_reason, ...}`. Extracted values are **unverified**: show them for the user
   to check.
2. `POST /expenses/receipts/{id}/confirm` `{"merchant", "receipt_date", "amount", "currency": "INR", "tax_amount"?}`.
3. `POST /expenses/receipts/{id}/expense` `{"claim_id", "category_id", "description"}` → creates the item.
   `GET /expenses/receipts` lists my scans; `DELETE /expenses/receipts/{id}` discards one.

**Mileage** (if enabled): `GET /expenses/mileage/rates`; `POST /expenses/claims/{id}/trips` with
`{"trip_date", "purpose", "start_location", "end_location", "distance_km": "42.5", "round_trip": false,
"vehicle_type": "car", "vehicle_registration"?, "notes"?}`; `GET /expenses/claims/{id}/trips`;
`DELETE .../trips/{trip_id}`; `POST .../trips/{trip_id}/evidence` (multipart `file`).

---

## 8. Notifications & announcements

| Call | Notes |
|---|---|
| `GET /notifications/unread-count` | `{"unread": 3}` — cheap, use for the badge |
| `GET /notifications?read=unread&page=1&page_size=25` | Paged `{id, type, title, body, resource_type, resource_id, link, read_at, created_at}`; `read` = `all \| unread \| read`; optional `module` |
| `POST /notifications/read-all` | → `{"unread": 0}` |
| `GET /me/notification-preferences` / `PATCH` | `{"items": [{"category": "leave", "in_app": true, "email": false}]}`; categories: `attendance, leave, payroll, expenses, documents, onboarding, announcements` |
| `GET /me/notification-digest` / `PUT` | `{"frequency": "off" \| "daily" \| "weekly"}` |
| `GET /announcements?page=1` | Paged `AnnouncementOut` (`id, title, body, published_at, read`) |
| `POST /announcements/{id}/read` | Mark read |
| `GET /policies` | Company policies, with `current_version`, `body`, `my_acknowledged_at` |
| `POST /policies/{id}/acknowledge` | `{"version": current_version}` |

`link` is a **web app route** (e.g. `/leave`, `/expenses/claims/<id>`). Map the known prefixes to Flutter routes and
fall back to the notifications list. `resource_type` + `resource_id` are the more stable way to deep-link.

> **Push notifications — current limitation.** The backend supports **Web Push (VAPID) only**:
> `GET /me/push`, `POST /me/push/subscriptions`, `POST /me/push/unsubscribe` take a browser `PushSubscription`
> (`endpoint` + `keys.p256dh` + `keys.auth`). There is **no FCM/APNs device-token endpoint** yet. Until one is
> added, the app should poll `GET /notifications/unread-count` on resume/foreground (and e.g. every 60 s while
> open). Native push would need a backend change.

---

## 9. Helpdesk

| Call | Body / notes |
|---|---|
| `GET /helpdesk/categories` | Active categories (`id, name, description, confidential, first_response_hours, resolution_hours`) |
| `POST /helpdesk/tickets` | `{"category_id", "subject", "description", "priority": "normal"}` (`low\|normal\|high\|urgent`) → `201` ticket |
| `GET /helpdesk/tickets/mine?page=1` | Tickets I raised |
| `GET /helpdesk/tickets/{id}` | Detail with `messages[]` (internal notes are never returned to the requester) |
| `POST /helpdesk/tickets/{id}/messages` | `{"body": "..."}` — don't send `internal` |
| `POST /helpdesk/tickets/{id}/attachments` | multipart `file` |
| `GET /helpdesk/tickets/{id}/messages/{message_id}/file` | Attachment bytes |
| `POST /helpdesk/tickets/{id}/transition` | Requester can: withdraw an open ticket `{"to": "closed"}`; close a resolved one and rate it `{"to": "closed", "satisfaction": 5, "comment": "Thanks"}`; reopen a resolved one within 7 days (`can_reopen`) with `{"to": "in_progress", "note": "Still broken"}` (note required) |

Ticket fields (untyped in OpenAPI): `id, number, subject, category_id, category, priority, status
(open|in_progress|waiting|resolved|closed), confidential, requester, assignee, created_at, updated_at,
first_responded_at, resolved_at, closed_at, satisfaction, first_response_due_at, resolution_due_at,
first_response_breached, resolution_breached`; detail adds `description, role, can_reopen,
messages[{id, kind, body, author, mine, created_at, file{id, name, available}}]`.

---

## 10. Documents, letters, assets, tasks

| Call | Notes |
|---|---|
| `GET /documents/categories` | `{id, name, code, description, is_sensitive, is_required, status}` |
| `GET /employees/{myEmployeeId}/documents` | Array of `DocumentOut` (use `user.employee.id`) |
| `POST /employees/{myEmployeeId}/documents` | multipart: `file`, `category_id`, `title?` — PDF/PNG/JPEG/WebP/DOCX/XLSX ≤ 10 MB; needs the self-upload permission |
| `GET /documents/{id}` | `DocumentOut` (`title, category, content_type, size_bytes, review_status, scan_status, expires_on, uploaded_at, ...`) |
| `POST /documents/{id}/download` | `{"url": "https://.../api/v1/documents/download/<token>", "expires_at": "..."}` — open `url` **without** the Bearer header within a few minutes |
| `POST /letters/requests` | `{"template_id", "purpose"?, "addressee"?}` — e.g. experience/address-proof letter |
| `GET /assets/mine` | Laptops etc. assigned to me |
| `GET /me/onboarding` | My onboarding/offboarding checklists |
| `PATCH /me/onboarding/{kind}/tasks/{task_id}` | `{"status": "completed"}` or `"pending"` |
| `GET /tasks/mine?include_done=false` | Tasks assigned to me |
| `GET /surveys/mine` | Open surveys |

`scan_status` reflects virus scanning; a file that isn't clean is not downloadable.

---

## 11. Timesheets (if enabled)

| Call | Notes |
|---|---|
| `GET /timesheets/tasks?q=api` | Tasks I can log time against |
| `GET /timesheets/week?week_start=2026-12-14` | **Monday only**. `{id, week_start, week_end, status, total_minutes, billable_minutes, per_day{"2026-12-14": 480,...}, entries[], version, editable, ...}` |
| `POST /timesheets/entries` | `{"task_id", "work_date", "minutes": 120, "note"?, "billable"?}` |
| `PATCH /timesheets/entries/{id}` | `{"minutes"?, "note"?, "billable"?}` |
| `DELETE /timesheets/entries/{id}` | — |
| `POST /timesheets/submit` | `{"week_start": "2026-12-14", "version": 3}` |

---

## 12. Feature gating — what to show

Use `user.permissions` from `TokenResponse.user` / `GET /auth/me`, and `me/dashboard` section `available` flags.
Modules the company has not bought return `403 entitlement_denied`; hide them and don't retry. Common employee
permissions: `attendance:punch`, `leave:request`, `payslips:read:self`, `expenses:submit`, `documents:upload:self`.
Read the exact strings from a real `/auth/me` response; don't hard-code a fixed list.

---

## 13. Dart client sketch

`pubspec.yaml`: `dio`, `dio_cookie_manager`, `cookie_jar`, `path_provider`, `flutter_secure_storage`.

```dart
import 'package:cookie_jar/cookie_jar.dart';
import 'package:dio/dio.dart';
import 'package:dio_cookie_manager/dio_cookie_manager.dart';
import 'package:path_provider/path_provider.dart';

class ApiException implements Exception {
  ApiException(this.status, this.code, this.message, this.details, this.requestId);
  final int status;
  final String code;
  final String message;
  final List<dynamic> details;
  final String? requestId;

  factory ApiException.from(DioException e) {
    final data = e.response?.data;
    final err = (data is Map && data['error'] is Map) ? data['error'] as Map : const {};
    return ApiException(
      e.response?.statusCode ?? 0,
      (err['code'] ?? 'network_error') as String,
      (err['message'] ?? 'Network error') as String,
      (err['details'] ?? const []) as List,
      err['request_id'] as String?,
    );
  }
}

class HrmsApi {
  HrmsApi._(this.dio, this._refreshDio);
  final Dio dio;
  final Dio _refreshDio; // same base + cookie jar, no auth interceptor
  String? _accessToken;
  Future<void>? _refreshing;

  static Future<HrmsApi> create(String companyOrigin) async {
    // companyOrigin like "https://acme.hrms.example.com"
    final dir = await getApplicationSupportDirectory();
    final jar = PersistCookieJar(storage: FileStorage('${dir.path}/cookies'));
    BaseOptions opts() => BaseOptions(
          baseUrl: '$companyOrigin/api/v1',
          connectTimeout: const Duration(seconds: 15),
          receiveTimeout: const Duration(seconds: 30),
          headers: {'Accept': 'application/json'},
        );
    final dio = Dio(opts())..interceptors.add(CookieManager(jar));
    final refreshDio = Dio(opts())..interceptors.add(CookieManager(jar));
    final api = HrmsApi._(dio, refreshDio);
    dio.interceptors.add(api._authInterceptor());
    return api;
  }

  void setSession(Map<String, dynamic> tokenResponse) {
    _accessToken = tokenResponse['access_token'] as String;
  }

  Future<void> refresh() {
    // One refresh at a time: the cookie rotates, so a second parallel call would fail.
    return _refreshing ??= _refreshDio
        .post('/auth/refresh', options: Options(headers: {'X-Requested-With': 'XMLHttpRequest'}))
        .then((r) => setSession(r.data as Map<String, dynamic>))
        .whenComplete(() => _refreshing = null);
  }

  InterceptorsWrapper _authInterceptor() => InterceptorsWrapper(
        onRequest: (o, h) {
          if (_accessToken != null) o.headers['Authorization'] = 'Bearer $_accessToken';
          h.next(o);
        },
        onError: (e, h) async {
          final req = e.requestOptions;
          final isAuthCall = req.path.startsWith('/auth/');
          if (e.response?.statusCode == 401 && !isAuthCall && req.extra['retried'] != true) {
            try {
              await refresh();
              req.extra['retried'] = true;
              req.headers['Authorization'] = 'Bearer $_accessToken';
              return h.resolve(await dio.fetch(req));
            } catch (_) {
              _accessToken = null; // → app shows sign-in
            }
          }
          h.next(e);
        },
      );

  /// Returns either a session (signed in) or an MFA challenge.
  Future<Map<String, dynamic>> login(String email, String password) async {
    final r = await dio.post('/auth/login', data: {'email': email, 'password': password});
    final body = r.data as Map<String, dynamic>;
    if (body['mfa_required'] != true) setSession(body);
    return body;
  }

  Future<void> verifyMfa(String challengeToken, String code) async {
    final r = await dio.post('/auth/mfa/verify', data: {'challenge_token': challengeToken, 'code': code});
    setSession(r.data as Map<String, dynamic>);
  }

  Future<Map<String, dynamic>> clockIn() async =>
      (await dio.post('/attendance/clock-in', data: {'source': 'mobile'})).data;

  Future<Map<String, dynamic>> verifiedPunch(String kind, {double? lat, double? lng, int? accuracy,
      String? locationError, String? selfiePath}) async {
    final form = FormData.fromMap({
      'source': 'mobile',
      if (lat != null) 'latitude': lat,
      if (lng != null) 'longitude': lng,
      if (accuracy != null) 'accuracy_m': accuracy,
      if (locationError != null) 'location_error': locationError,
      if (selfiePath != null) 'selfie': await MultipartFile.fromFile(selfiePath, filename: 'selfie.jpg'),
    });
    return (await dio.post('/attendance/verified-punch/$kind', data: form)).data;
  }

  Future<void> logout() async {
    try {
      await _refreshDio.post('/auth/logout', options: Options(headers: {'X-Requested-With': 'XMLHttpRequest'}));
    } finally {
      _accessToken = null;
    }
  }
}
```

Model tips:

* Use `json_serializable` / `freezed`; mark every field documented as `| null` nullable.
* Decimal strings → `Decimal.parse` (package `decimal`); dates → `DateTime.parse(...).toLocal()`, but show
  attendance times in `TodayStatus.time_zone` / `user.tenant.timezone` (package `timezone`), not the phone's zone.
* Ignore unknown JSON keys; the API adds fields over time without a version bump.
* Treat enum strings (`status`, `day_type`, …) as open sets: keep an `unknown` fallback.

---

## 14. Security checklist for the app

* HTTPS only in production (the refresh cookie is `Secure`; it won't be sent over HTTP).
* Never log tokens, cookies, MFA secrets, OTPs, recovery codes or payslip content (disable Dio `LogInterceptor`
  bodies in release builds).
* Keep the cookie jar in app-private storage; clear it and the access token on logout and on "switch company".
* Don't store downloaded payslips/documents in shared storage.
* Selfie and location are personal data: request OS permissions only after showing the company's `purpose_text`
  and recording consent.
* Certificate pinning is optional, but if you pin, plan for certificate rotation.

---

## 15. Endpoint index (employee app)

| Area | Endpoints |
|---|---|
| Host / auth | `GET auth/host`, `GET auth/login-methods`, `POST auth/login`, `POST auth/mfa/verify`, `POST auth/mfa/setup`, `POST auth/mfa/setup/confirm`, `POST auth/otp/request`, `POST auth/otp/verify`, `POST auth/refresh`, `POST auth/logout`, `GET auth/me`, `POST auth/forgot-password`, `POST auth/reset-password`, `POST auth/change-password` |
| Account | `GET/POST me/mfa…`, `GET/POST/DELETE me/sign-in/phone…` |
| Home / profile | `GET me/dashboard`, `GET/PATCH me/profile`, `GET me/profile/policy`, `GET/POST me/profile/correction-requests`, `POST …/{id}/cancel`, `GET me/timeline`, `GET dashboard/me`, `GET/PATCH employees/me` |
| Attendance | `GET attendance/today`, `POST attendance/clock-in`, `POST attendance/clock-out`, `POST attendance/verified-punch/{in\|out}`, `GET attendance/verification/mine`, `POST/DELETE attendance/verification/consent`, `POST attendance/location-check`, `GET attendance/records`, `GET attendance/records/{emp}/{date}`, `GET attendance/schedule`, `GET rosters/me`, `GET/POST attendance/corrections`, `POST …/cancel`, `GET …/history` |
| Leave | `GET leave/types`, `GET leave/balances`, `POST leave/requests/preview`, `GET/POST leave/requests`, `GET leave/requests/{id}`, `POST …/cancel`, `GET/POST …/attachment`, `GET …/history`, `GET leave/calendar`, `comp-off/*` |
| Pay | `GET payslips/mine`, `GET payslips/{id}`, `GET payslips/{id}/pdf`, `tax-declarations/{windows,items,mine}` |
| Expenses | `expenses/categories`, `expenses/claims…`, `expenses/receipts…`, `expenses/mileage/rates`, `…/trips…` |
| Notifications | `notifications`, `notifications/unread-count`, `notifications/read-all`, `me/notification-preferences`, `me/notification-digest`, `announcements`, `announcements/{id}/read`, `policies`, `policies/{id}/acknowledge` |
| Helpdesk | `helpdesk/categories`, `helpdesk/tickets`, `helpdesk/tickets/mine`, `helpdesk/tickets/{id}` (+ `messages`, `attachments`, `transition`) |
| Other | `documents/categories`, `employees/{me}/documents`, `documents/{id}`, `documents/{id}/download`, `letters/requests`, `assets/mine`, `me/onboarding`, `tasks/mine`, `surveys/mine`, `timesheets/*` |

Manager/HR endpoints (approve leave, review corrections, etc.) exist on the same API but are not covered here.
