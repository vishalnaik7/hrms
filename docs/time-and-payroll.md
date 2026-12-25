# Time, leave, payroll and expenses (Phase 5)

How attendance, shifts and calendars, leave, overtime, payroll and employee expenses work in
ConnectHiveCRM, what the rules are, and what is deliberately **not** done. Code references are
relative to `backend/app/`.

## 1. Principles

- **Deterministic and explainable.** Every figure is calculated by code from stored rules and
  records — attendance from punches and the schedule, balances from a ledger, pay from salary
  configurations. No language model takes part in any calculation or approval.
- **History is kept, not rewritten.** Raw punches are append-only, leave balances are a ledger,
  policy versions are effective-dated, approved overtime is superseded rather than edited, approved
  payroll is locked, and every decision is written to an insert-only `approval_records` table and the
  audit log.
- **Money is `Decimal`.** Amounts are `NUMERIC` in PostgreSQL and `Decimal` in Python, rounded once
  per line to the currency's minor unit. The browser only formats decimal strings for display.
- **No invented compliance.** ConnectHiveCRM does not calculate statutory deductions (tax, social
  security, provident fund…), file returns, move money or post to accounting systems.
- **Tenant isolation and least privilege** as in earlier phases: tenant from the host, deny by
  default, team scope via the reporting line, 404 for records outside reach, entitlements checked on
  every route (`attendance.time_tracking`, `attendance.leave_management`,
  `attendance.shift_management`, `attendance.overtime`, `payroll.payroll_processing`,
  `expenses.expense_management`).
- **Nobody approves their own request** (attendance corrections, leave, overtime, expenses) and the
  person who calculated or submitted a payroll run cannot approve it. Companies cannot switch this off
  in this phase.

## 2. Schedules: shifts, calendars and holidays

`services/schedule_service.py`. For an employee and a date, in the company time zone
(`tenants.timezone`):

1. **Calendar** — the employee's calendar assignment, else their location's, else the company default
   calendar, else the company profile's work week.
2. **Holiday** on that calendar → a non-working "holiday".
3. **Shift** — the employee's shift assignment, else the most recently started assignment of a team
   they belong to, else the attendance policy's default schedule. A shift with its own working days
   decides the working days; otherwise the calendar does.
4. **Overnight shifts** (end ≤ start) belong entirely to the date they start. A punch shortly after
   midnight (until 2 hours after the shift's end) belongs to the previous day's overnight shift.

Overlapping assignments for the same employee, team or location are refused (`assignment_overlap`).
The `Resolver` preloads calendars, holidays, shifts and assignments for batches of employees so the
nightly job and payroll do not issue per-day queries.

## 3. Attendance

`services/attendance_service.py`, `models/time.py`.

- **Punches** (`attendance_punches`) are append-only. Clock-in/out takes a per-employee advisory lock:
  a second clock-in while clocked in or a clock-out while not clocked in returns `409`
  (`already_clocked_in` / `not_clocked_in`). Tested with parallel requests against committed data.
  A session left open for more than 20 hours is not closed by a clock-out; it becomes a missing punch.
- **Daily summaries** (`daily_attendance_summaries`) are derived from the effective punches, the
  schedule, approved leave and the **attendance policy version in force on that date**. They can be
  recalculated at any time (HR action, ≤ 31 days per request). `calculated_at` only changes when a
  value changes.
- **Status** (first match): pending correction → on leave (full day) → holiday / weekly off (no work)
  → missing punch (session still open after the day ended) → absent (no work on a past working day) →
  half day (worked ≥ half-day threshold, or half-day leave with enough work) → late (first in after
  start + grace) → present.
- **Worked time** = sum of in/out sessions. A single session longer than 6 hours has the policy's
  automatic break deducted (default 60 minutes). **Overtime-eligible** time = worked − scheduled on a
  working day when it reaches the threshold (default 30 min), or all work on a day off when the policy
  allows it, capped per day (default 240 min).
- **Policies** (`attendance_policies`) are effective-dated versions. A version that already took effect
  cannot be replaced (`policy_in_effect`); a future version can.
- **Corrections** (`attendance_corrections`): an employee (or HR with `attendance:manage`) requests a
  corrected clock-in and/or clock-out for a past day; the original punches and summary are stored on the
  request; the day shows "correction pending". Approval **voids** (never deletes) the punches being
  replaced and adds `correction` punches linked to the request. One pending correction per day.
- **Finalisation** — the worker finalises the previous company-local day once per company and day
  (absent, weekly off, holiday, missing punch rows for everyone active), in batches of 500, idempotently.
- **Dashboard** — present, late, on leave, not clocked in (working-day schedules resolved), clocked in
  now, missing punches yesterday and pending corrections/leave/overtime, for the caller's reach.
- **Export** — streamed, formula-safe CSV (≤ 3 months), audited.

## 4. Leave

`services/leave_service.py`, `models/leave.py`.

- **Types** (paid/unpaid, half days allowed) and **policy versions** per type (entitlement, accrual
  annual/monthly/none, carry-forward maximum and expiry months, maximum consecutive days, notice,
  negative balance, employment types, probation, whether weekly offs/holidays inside a request count).
  The version in force on the request's start date applies; versions are never edited.
- **Day counting** follows the employee's schedule: weekly offs and holidays are not leave unless the
  policy counts them; half days count 0.5. Multi-day requests may start in the second half of the first
  day and end after the first half of the last day. A live **preview** shows days, excluded dates,
  balance before/after and every rule that would refuse the request.
- **Balance ledger** (`leave_balance_transactions`): opening, accrual, consumption, adjustment,
  carry-forward, expiry and reversal rows. Balance = sum; available = balance − pending requests.
- **Approval** locks (employee, leave type) with an advisory lock and re-reads the request
  `FOR UPDATE`; an already-decided request returns `409 already_reviewed`, so balance is consumed
  exactly once. Overlapping requests are refused. Approved leave updates attendance for past days.
- **Cancellation**: employees cancel pending requests and approved leave that has not started; HR
  (`leave:manage`) can cancel any approved leave. Approved cancellations add a **reversal** row.
- **Jobs** (worker, once per company and day; each step idempotent via a unique `period_key`):
  - annual accrual on 1 January (prorated by month for joiners, rounded to half days);
  - monthly accrual with cumulative rounding so twelve months sum exactly to the entitlement;
  - year end: the unused positive balance expires and up to the policy maximum is carried forward
    (both rows recorded);
  - carried days not used within the expiry window expire (carried days are used first).
- **Team calendar** for managers (reporting line) and HR (everyone); holidays highlighted.

## 5. Overtime

`services/overtime_service.py`.

- Claims are limited to the day's **overtime-eligible minutes** from attendance (refused for days
  without attendance, open days or above the eligible minutes). One pending/approved claim per day.
- Approvers may approve fewer minutes than claimed. **Approved records are immutable**: a correction
  marks the original `superseded` and creates a new approved record that links to it. Overtime already
  paid by an approved payroll run cannot be corrected (use a payroll adjustment).
- Summaries and streamed CSV export for approvers and HR.

## 6. Payroll

`services/payroll_engine.py` (pure calculation), `services/payroll_service.py` (workflow),
`models/payroll.py`.

### Configuration

- **Settings**: currency, pay day, proration basis (calendar days, working days or fixed days per
  month), rounding (half up / half even), whether absences and unpaid leave are deducted, whether
  approved overtime is paid, standard monthly hours (overtime hourly rate).
- **Pay components**: earnings and deductions, fixed or percentage of basic / of gross, prorated or
  not, one basic component, and a **statutory** flag.
- **Salary configurations** per employee are effective-dated sets of component lines. A configuration
  cannot start inside a period whose payroll is approved (`period_locked`); a configuration used by any
  run cannot be deleted. Amounts are never written to the audit log.

### Calculation (engine)

For each employee and period: the period is split into segments by the salary configurations in force
and bounded by joining and exit dates; each day has a weight from the proration basis. A monthly
amount contributes `M × (segment weight − unpaid weight) ÷ period weight` for prorated components and
`M × segment weight ÷ period weight` otherwise. Unpaid days come from approved unpaid leave and, when
enabled, absent days (1) and half days without leave (0.5). Overtime = basic ÷ standard hours ×
policy multiplier × approved hours not yet paid. Pending adjustments for the period are added.
Lines are rounded once to the currency's minor units (ISO 4217; e.g. JPY 0, KWD 3).

- **Statutory components are never calculated**: their presence makes the item an **error**.
- A negative net pay or a missing salary configuration is an error. Missing punches, pending
  corrections, pending leave and pending overtime in the period are **warnings**.
- Each item stores its full input snapshot and a SHA-256 hash (with the calculation version) so the
  figure can be reproduced, plus the line-by-line breakdown with the basis of each line.

### Run lifecycle

```
draft ─calculate─▶ processing ─▶ needs_review ─submit─▶ pending_approval ─approve─▶ approved ─▶ payment_processing ─▶ paid
                       │                (warnings acknowledged; errors block)
                       ▼
                    failed            draft / needs_review / pending_approval / failed ─cancel─▶ cancelled
```

- **One live run per period** (partial unique index plus an advisory lock; tested with parallel
  requests). A new run needs the previous one cancelled or failed.
- Runs with at most `PAYROLL_SYNC_LIMIT` employees (default 300) are calculated in the request; larger
  runs are calculated by the worker in batches of 200, committing per batch and resuming after an
  interruption. Measured on the demo stack: 9,914 employees in about 41 seconds (one worker, laptop,
  Docker) — a single observation, not a capacity claim.
- When calculation starts, an **inputs fingerprint** (row count + hash sum per input section:
  employees, exits, salary configurations, pay components, settings, attendance policy, leave, overtime,
  attendance, adjustments, holidays) is computed in SQL. **Approval is refused (`inputs_changed`) if any
  section differs**, naming the sections, so nothing approved differs from what was reviewed. The check
  does not depend on clocks.
- **Approval** needs `payroll:approve`, a different user from the calculator and submitter
  (`self_approval`), zero errors, unchanged inputs and the **statutory declaration** (below). It locks
  the run, marks paid overtime and applied adjustments, moves payroll-reimbursed expense claims to
  "reimbursement processing", issues payslips and notifies employees. **Approval is not payment.**
- **Payments** are recorded manually (processing / paid with a reference / failed) per run or per item.
  The run becomes `paid` only when every item is recorded paid. ConnectHiveCRM moves no money.
- **Adjustments** (manual, correction, reversal, expense) are applied in the next run of a chosen open
  period; approved periods cannot receive adjustments.
- Streamed CSV export of a run (audited).

### Statutory deductions: external declaration

ConnectHiveCRM has no verified statutory calculation for any country. Decision (confirmed for this
phase): **a payroll administrator (`payroll:configure`) must explicitly declare, per pay period, that
statutory deductions are calculated and filed outside ConnectHiveCRM**, with a written note. The
declaration (who, when, note) is audited and locked once the period's payroll is approved. Without it,
approval is refused with `statutory_unsupported`. Payslips state that statutory deductions were not
calculated by ConnectHiveCRM. Any component marked statutory still blocks approval. The
`payroll.tax_management` feature stays "coming soon".

### Payslips

Issued only for approved runs, numbered `PS-YYYYMM-<employee code>`, with a frozen copy of the figures,
the statutory note, the calculation version and input hash. Employees see their own
(`payslips:read:self`); `payslips:read:all` holders see everyone's (each view audited). The web view
prints to PDF from the browser; no server-generated PDF exists yet.

## 7. Expenses

`services/expense_service.py`, `models/expense.py`.

- **Categories** with an optional per-item limit and a receipt threshold (0 = always required).
- **Claims**: draft → submitted → under review → approved/rejected → reimbursement processing →
  reimbursed; owners can cancel drafts and submitted claims. Only drafts change. Submission checks
  limits, receipts and active categories. Other people's drafts are private.
- **Receipts**: PDF, PNG, JPEG or WebP checked by content, ≤ 5 MB (`RECEIPT_MAX_BYTES`), private
  storage, downloadable only by the owner, reviewers who can see the claim, and finance (views audited).
- **Approval**: `expenses:approve` for the reporting line, plus `expenses:read:all` for anyone; a
  reason is required to reject. **Reimbursement** (`expenses:reimburse`, never one's own claim): either
  recorded manually with a payment reference, or scheduled as a payroll adjustment — then marked
  reimbursed only when that payroll run is recorded paid.

## 8. Permissions

| Permission | Meaning | Default roles |
|---|---|---|
| `attendance:punch`, `leave:request`, `overtime:request`, `payslips:read:self`, `expenses:submit` | Self-service | everyone |
| `attendance:read:team`, `attendance:correct`, `leave:approve`, `overtime:approve`, `expenses:approve` | Reporting-line visibility and approvals (company-wide together with the matching "all" permission) | Manager, HR Admin; HR Executive (attendance, leave) |
| `attendance:read:all`, `leave:read:all` | Company-wide visibility | HR Admin, HR Executive, Payroll Admin |
| `attendance:manage`, `shifts:manage`, `leave:manage` | Policies, shifts, calendars, leave types and balance adjustments | HR Admin |
| `payroll:read`, `payroll:configure`, `payroll:process`, `payslips:read:all` | Prepare payroll | Payroll Admin |
| `payroll:approve` | Approve payroll (never one's own run) | Finance |
| `expenses:read:all`, `expenses:reimburse`, `expenses:manage` | Finance view, reimbursement, categories | Finance |

Company Admin holds every permission. HR Admin no longer holds every permission a Payroll Admin or
Finance user has, so it cannot assign or manage those roles (separation of duties); Company Admin can.

## 9. Background jobs

`scripts/worker.py`: continues payroll runs in `processing` on every poll (5 s); in the periodic pass
(5 min) finalises yesterday's attendance and runs leave jobs **once per company and company-local
day** (claimed atomically in `tenant_sequences`; released for retry if the job fails).

## 10. Limitations (honest list)

- No statutory calculation, tax declarations, filing or remittance; no bank transfer, payment
  provider or accounting integration; payment outcomes are typed in by finance.
- No geofencing, biometric devices or mobile app; punches come from the web app (`source` supports
  more). No IP or location capture.
- No configurable approval chains: one approval step (manager or HR/finance); self-approval is always
  refused.
- Monthly pay frequency only; one currency per company payroll (salary configurations in another
  currency produce a warning, not a conversion).
- Leave years are calendar years; accrual and carry-forward run in the worker, so a stopped worker
  delays them (they catch up idempotently).
- Payslip PDFs come from the browser's print dialog; no server-side PDF or e-mail delivery.
- Attendance finalisation, payroll calculation and the dashboard were measured on the 10,000-employee
  demo company only; the 50,000-employee target has not been load-tested for these modules.
- No virus scanner for receipts (same adapter as documents: "not scanned"); local file storage only.
