# Phase 19 — Implementation report

Phase 19 adds 20 enterprise modules in four batches. The work was audited first ([phase19-initial-audit.md](phase19-initial-audit.md)), then each module was built, then tested one at a time. This report is filled in batch by batch.

## Batch 1 — Workforce and careers (migration `0041`)

### 1. Roster planning

**Backend**
- `app/services/roster_service.py`.
- `app/api/v1/rosters.py` (`/rosters`, gated by `attendance.shift_management`).

**Data model**
- Rosters cover a period of at most 62 days, optionally for one department.
- Statuses: `draft` → `submitted` → `approved` / `rejected`. A roster can then be `cancelled` or revised back to `draft`.
- Each entry holds a **draft** value (`kind`, `shift_template_id`) and a **published** value (`published_kind`, `published_shift_id`).
- Approval copies the draft into the published value. Schedules, attendance and employees only ever see published values, so nothing reaches people without approval.
- A partial unique index stops two published rosters covering the same employee and day.

**Schedule resolution**
- `schedule_service.Resolver` gives a published roster precedence over shift assignments and work calendars.
- Holidays and weekly offs stay as they are on rostered "off" days.

**Conflict checks** run on save, submit and approval:
- inactive shift;
- not employed on the day;
- already published in another roster;
- approved or pending leave;
- marked unavailable;
- preference not met (warning only);
- minimum rest between shifts, maximum consecutive working days and maximum weekly hours.

The three limits in the last item come from company **planning rules** (`roster_rules`). These are explicitly not statutory limits.

**Approval**
- Rosters are approved by `rosters:approve` holders whose reporting line covers everyone in the roster. `rosters:manage` can approve outside their line.
- Nobody can approve a roster that includes themselves.
- Rejection needs a comment.
- Publishing recalculates attendance for past days and notifies affected employees.

**Changes after approval**
- A post-approval **override** changes one day immediately. It requires a reason, records any rule warnings and notifies the employee.
- **Revise** reopens an approved roster as a draft, but the published values stay until the revision is approved.
- **Cancel** withdraws published values.
- Every action writes a `roster_events` row and an audit entry.

**Availability**
- Employees record `unavailable`, `preferred_off` or `preferred_shift` for up to 91 days at a time, and can withdraw it.
- Availability is a request to planners, not leave.

**Frontend**
- `features/phase19/RosterPages.tsx`.
- Pages:
  - **Roster planning** (`/rosters`): tabs for rosters, team schedule, rotation and planning rules.
  - **Roster detail** (`/rosters/:id`): editable grid with the conflict list, approval actions and history.
  - **My schedule** (`/my-schedule`): 14-day published schedule showing the source of each day, plus availability.

### 2. Shift rotation

**Rotation patterns**
- A pattern is an ordered list of steps: a shift, or a day off.
- Each step lasts a day, a week or a month. Week and month steps can list rest weekdays.
- Before saving, the pattern is simulated over two cycles against the planning rules. A pattern that breaks the rules is refused with `pattern_breaks_rules`.

**Rotation groups**
- A group ties a pattern to an anchor date. Its members each have a step offset.
- An employee can belong to only one group (409 `in_other_group`).

**Apply rotation**
- Fills a draft roster from a group.
- Days planned by hand are kept unless the planner asks to overwrite them.
- The result is counted as created, updated, skipped and outside department.
- Rotation only writes **draft** entries, so the normal approval still applies.

### 3. Biometric integration

**Adapters** (`app/integrations/biometric.py`)
- The `generic_push` adapter is live. It is a documented, signed JSON push:
  - headers `X-Device-Serial`, `X-CHCRM-Timestamp` and `X-CHCRM-Signature: v1=HMAC-SHA256(secret, "<ts>." + body)`;
  - timestamps accepted within ±300 s;
  - at most 500 events per request;
  - per-event validation: event time must carry a UTC offset, be no more than 5 minutes in the future and no more than 60 days old.
- ZKTeco ADMS, eSSL eBioserver and Matrix COSEC adapters are listed but **not connected**. Registering a device with them is refused (`provider_not_connected`). This needs vendor documentation plus real hardware or a sandbox, which are not available, so **live vendor connectivity is BLOCKED**.

**Devices** (`app/services/biometric_service.py`, `app/api/v1/biometric.py`)
- Each device gets a per-device secret. It is generated server-side, stored Fernet-encrypted, shown once, and can be rotated.
- Health is reported as online, stale, offline, never connected or disabled.
- Ingest and heartbeat endpoints:
  - authenticate the device: an unknown serial, a disabled device, a bad signature and a stale timestamp all get the same 401 `device_auth_failed`;
  - rate-limit each device to 120 requests per minute;
  - read at most 512 KB of body.

**Event processing**
- Events are stored idempotently, with `(device, device_event_id)` unique; a repeated event counts as a duplicate.
- Each event becomes an `attendance_punches` row with source `biometric` at the **device time**, then attendance is recalculated.
- Events with no user-code mapping wait as `unmapped`. Adding the mapping re-queues them.
- Repeat scans inside the device's window are marked `duplicate`.
- When direction is `unknown`, it is worked out from the employee's last punch.
- Failures back off 1 min, 5 min, 30 min, 2 h and 12 h, for at most 5 attempts. The stored error is the exception type only.

**Monitoring and worker**
- Monitoring covers the event list with filters, manual retry of failed or unmapped events, per-device daily reconciliation (scans vs punches, unreconciled count) and device health with 24-hour counts.
- The worker job `biometric_events` processes received and due events on every poll.

**Frontend:** `features/phase19/BiometricPage.tsx` (`/attendance/biometric`), with tabs for devices, user codes, scan events and reconciliation.

### 4. Compensatory off

**Settings** (`app/services/comp_off_service.py`, `app/api/v1/comp_off.py`, `/comp-off`, gated by `attendance.leave_management`)
- Company settings cover:
  - the credit leave type;
  - thresholds for half and full days;
  - validity;
  - claim window;
  - which day types earn comp-off (weekly off, holiday, extra hours on a working day).
- The leave type must be paid and must not accrue by itself (`leave_type_accrues` otherwise). Settings can create a "Compensatory off" type with a no-accrual policy.

**Eligibility**
- Eligibility is computed from **recorded attendance** (`daily_attendance`) and the schedule day type. It is never taken from the employee's word.
- A day is refused when it:
  - falls outside the window;
  - is before the date of joining;
  - has no attendance, or the day is still open;
  - is a leave day;
  - is a day type the company does not allow;
  - has too few minutes;
  - is already claimed as overtime.

**Approval and credit**
- Claims go to the reporting manager. The reviewer is checked with `leave:approve` / `leave:manage`, and self-approval is refused.
- Approval re-checks the attendance, then credits the leave ledger: an `accrual` entry with `period_key CO<date>`, which is idempotent. It also sets the expiry date.
- Employees use credits through ordinary leave requests.

**Revocation and expiry**
- Revocation (`leave:manage`, never one's own) is allowed only while the credit is unused (`credit_used` otherwise). It writes a `reversal`.
- Expiry is FIFO against usage and idempotent, written as `expiry COX<date>`. The worker runs it in the periodic pass.

**Frontend:** `features/phase19/CompOffPage.tsx` (`/comp-off`), with tabs for my comp-off, team and settings.

### 5. Career portal

**Admin settings** (`/recruitment/careers/settings`, gated by recruitment)
- Enable or disable the page; set the headline, introduction and minimum fill time.
- A privacy notice is required before the page can be enabled.

**Public endpoints** (`/careers/*` on the company host, no sign-in)
- `site`, `jobs` (search, department and location filters, pagination), `jobs/{id}`, `jobs/{id}/form`, `jobs/{id}/apply` and `status`.
- Only `published` jobs whose deadline has not passed are listed.
- Only these fields are exposed: title, department, location, type, workplace, published date, deadline, description, skills and minimum experience. Salary is shown only when `salary_public` is set.
- A disabled page, a plan without recruitment and an unknown company all return the same 404.

**Applying**, with checks in this order:
1. honeypot field;
2. HMAC-signed form token, valid for 2 hours and bound to the company and job;
3. minimum fill time;
4. privacy consent;
5. rate limits: 10 an hour per IP and 3 an hour per e-mail.

**What an application creates**
- An existing candidate with the same e-mail is reused; applying twice for the same job gives `already_applied`.
- The resume is stored through file storage with the usual scan; the limit is 5 MB.
- A cover note becomes a candidate note.
- The application is created with source `careers`, plus an audit entry.
- The applicant gets an e-mail with a reference (`CH-…`) and a status code. Only the code's hash is stored.

**Status check:** needs the reference and the code, and answers only received, in review, offer accepted or closed.

**Frontend:** `features/phase19/CareersPages.tsx`.
- Admin page: `/recruitment/careers`.
- Public pages (brand palette): `/careers`, `/careers/jobs/:id` and `/careers/status`.

### Shared changes

**Permissions**
- New: `rosters:manage`, `rosters:approve` and `biometric:manage`.
- Managers get `rosters:approve`.
- HR Admin gets all three.

**Other code changes**
- `attendance_punches.source` now allows `biometric`.
- Worker: `biometric_events` runs every poll; `comp_off_days_expired` runs in the periodic pass.
- Navigation: My schedule, Rosters, Comp-off and Biometric devices under Time; Career page under Recruitment.

**Post-test fixes**
- Comp-off error details were made JSON-safe (dates as ISO strings).
- `GET /comp-off/balance?employee_id=` now checks the employee belongs to the caller's company before the visibility check. It previously returned an empty 200 for another company's employee ID.

## Batch 2 — Recruitment channels and talent (migration `0042`)

Migration `0042` adds 11 company tables, all with row-level security: `job_board_channels`, `job_postings`, `ats_connections`, `ats_job_mappings`, `ats_inbound_events`, `critical_roles`, `succession_nominations`, `potential_assessments`, `career_paths`, `career_path_steps` and `career_interests`. It also adds the nullable column `career_submissions.channel_id`. Routes are in `app/api/v1/talent.py`; models are in `app/models/talent.py`.

### 6. Job board integration

**Providers** (`app/integrations/job_boards.py`)
- `xml_feed` is the only live provider: a standard aggregator XML feed, plus JSON.
- LinkedIn, Indeed, Naukri and Monster are listed with `live: false`. Creating a channel for them is refused with `provider_not_connected`: each needs a commercial agreement and API credentials that this installation does not have.

**Channels** (`/recruitment/job-boards`; read needs recruitment read, writes need `recruitment:manage`)
- A channel has a private feed token. The token is shown once with the feed URLs and stored only as a SHA-256 hash; rotating it retires the old one.
- A channel can be disabled. With auto-post on, it carries every published job.

**Postings**
- A job can be posted only once it is published (`not_published`), and only to active channels (`channel_disabled`).
- Removing a posting takes the job off the feed.

**Public feed** (`/job-feeds/{token}.xml|.json` on the company host, no sign-in)
- Lists only published jobs whose deadline has not passed and that are posted to the channel (or all of them with auto-post).
- Fields are the same safe set as the career page. Salary appears only when the requisition makes it public.
- Each job URL carries `?ch=<channel>`, so the career page records the channel on the application (`career_submissions.channel_id`). Unknown or foreign ids are ignored.
- A wrong token, a disabled channel, a hidden career page, a plan without recruitment and another company's host all return 404.
- Rate limit: 60 requests a minute per channel. Fetch time and count are recorded.

**Channel statistics:** live postings, applications and hires come from real submissions.

### 7. ATS integrations

**Providers** (`app/integrations/ats.py`)
- `generic_webhook` (signed JSON) is the only live provider.
- Greenhouse, Lever, Workable and Zoho Recruit are `live: false` and cannot be created (`provider_not_connected`).

**Connections** (`/recruitment/ats`, needs the new `ats:manage`)
- The secret is shown once, stored encrypted and can be rotated.
- A connection can be disabled.
- It has an optional candidate-source label.

**Inbound** (`POST /ats/inbound/{connection_id}` on the company host, no sign-in)
- At most 256 KB, and the recruitment entitlement is required.
- HMAC-SHA256 over `timestamp.body`, with a timestamp window.
- An unknown connection, a disabled connection, a bad signature and a stale timestamp all give the same 401 (`ats_auth_failed`). A missing or empty secret is never used for verification.
- Rate limit: 120 a minute per connection.
- Events are stored once per `event_id`; a repeat returns `duplicate`. Unknown event types are stored as `ignored`.

**Import**
- `candidate.upserted` and `application.created` are processed inline (up to 50) and by the worker job `ats_inbound_events`.
- Candidates are de-duplicated by normalised e-mail. Consent is recorded as `ats:<name>` and never assumed.
- An application to an unmapped ATS job waits (`failed`, no automatic retry). Adding the mapping requeues it.
- A requisition that is not open fails permanently. Unexpected errors retry with backoff (1 min → 12 h, 5 attempts).
- Retry is available from the admin page. Every step is audited.

### 8. Succession planning

**Access** (`/succession`, performance reviews feature)
- Confidential: only `succession:manage` and `succession:approve` (HR Admin and Company Admin) can see it. Managers and employees get 403.

**Critical roles**
- Fields: criticality, vacancy risk, current holder, designation, department and notes. Archived roles take no nominations.
- The list shows the bench (ready now / 1–2 years / 3+ years / pending), with `at_risk` meaning high criticality or risk and no approved ready-now successor.

**Nominations**
- Each needs a readiness and a reason of at least 10 characters.
- Refused: the current holder, people who are not current employees, and duplicate open nominations.

**Approval (maker-checker)**
- `succession:approve` is needed, and never by the nominator or the nominee (`self_approval`).
- Rejection needs a comment.
- Changing the readiness of an approved nomination sends it back for approval.
- Withdrawal needs a reason.

**Advisory only:** approval records a plan and never changes the employee. Tests check that the designation is unchanged.

### 9. 9-box talent grid

**Inputs:** only authorised assessment data.
- Performance is the final rating of a completed review in the cycle (1–2 low, 3 medium, 4–5 high).
- Potential is an assessment (1–3) with written evidence of at least 10 characters, counted only once submitted. HR calibration (`talent:calibrate`, note required) replaces it.

**Placement**
- Anyone missing either input is listed as not placed, with the reason. Nobody is estimated or defaulted.
- Box labels are neutral descriptions of the combination.

**Access**
- Managers (`talent:assess`) see and assess their reporting line; HR sees the company.
- Nobody sees, assesses or calibrates themselves.
- Submitted assessments are locked for the assessor. Drafts use version checks.
- The grid never changes reviews or employees.

### 10. Career paths

**Paths** (`/career-paths`, managed with `performance:manage`)
- Steps go from one designation to another (a different one), with minimum months in role, an optional minimum final rating and expectations.
- Skill needs come from the target designation's existing skill requirements.

**Next steps** (`/career-paths/me`)
- An employee sees the steps that start from their own designation, with a checklist against their own records:
  - time in role (from the last audited designation change, else the joining date);
  - the latest completed final rating;
  - skill levels.
- Missing data shows as `unknown`, never estimated.
- The result is labelled guidance only and never changes the designation.
- Managers see their reporting line; HR sees everyone.

**Interests**
- An employee can say they are interested in a step; the manager is notified (`performance.career_interest`).
- The manager (reporting line) or HR responds, and the employee is notified.
- The employee can withdraw. One open interest per step.

### Shared changes (batch 2)

**Permissions**
- New: `ats:manage`, `succession:manage`, `succession:approve`, `talent:assess` and `talent:calibrate`.
- HR Admin gets all five, and so does Company Admin.
- Managers get `talent:assess`.

**Other code changes**
- Worker: new tracked job `ats_inbound_events`.
- Frontend:
  - API client `api/talent.ts`; pages `features/phase19/ChannelsPages.tsx` (job boards, ATS) and `features/phase19/TalentPages.tsx` (succession, 9-box, career paths).
  - Nav entries and guarded routes.
  - The careers apply form now sends `?ch=` as `channel`.

**Fixes found by the new tests**
- Succession and career paths read `Designation.name`, which does not exist; they now read `Designation.title`.
- The ATS verifier now refuses an empty secret instead of verifying with it (found by mypy).

## Batch 3: learning paths, assessments, course content, HR helpdesk, HR letters

Migration `0043` adds 13 company tables, all with row-level security, and five permissions:
- Tables: `learning_paths`, `learning_path_steps`, `learning_path_assignments`, `learning_assessments`, `assessment_questions`, `assessment_attempts`, `course_modules`, `course_module_progress`, `helpdesk_categories`, `helpdesk_tickets`, `helpdesk_messages`, `letter_templates`, `hr_letters`.
- Permissions: `helpdesk:agent`, `helpdesk:confidential`, `helpdesk:manage`, `letters:manage`, `letters:approve`.
- Holders: HR Admin and Company Admin get all five; HR Executive gets `helpdesk:agent` and `letters:manage`.
- No existing row changes. The downgrade removes only what this revision added.

Routes are in `app/api/v1/enablement.py`:
- Learning routes (`/learning/...`) need the learning feature.
- Letters (`/letters`) need employee documents.
- The helpdesk (`/helpdesk`) is core.

### 11. Learning paths

**Building paths** (`learning:manage`)
- HR builds ordered paths of courses; each step is required or optional.
- Publishing needs at least one step, and every course in it must be published.
- Once anyone is on a path, its courses can be added or reordered but not removed, so nobody's progress changes silently.

**Who can be on a path**
- Employees join published paths themselves.
- Managers assign their reporting line only; HR assigns anyone.
- A learner cannot leave a path that was assigned to them.

**Order and completion**
- In a sequential path, a step stays locked until the earlier required steps are done; this is checked on the server.
- Starting a step enrols the learner in that course.
- When every required course is complete, the path is completed automatically. This hooks into course completion.

### 12. Assessments

**Authoring** (one per course)
- Questions are single-choice, multiple-choice or true/false, and the server validates them.
- Questions are frozen once anyone has attempted the assessment; settings can still change.

**Taking it**
- Learners receive shuffled questions without the answer key.
- The server grades all-or-nothing per question.
- Attempts are limited.
- The time limit has a 30-second grace. A late submission expires the attempt and never counts as a pass.

**Completion**
- When passing is required, completing the course by hand is refused (`assessment_required`). A pass completes the course and issues its certificate.
- HR sees all results.

### 13. Course content

**Module types** (HR only)
- Documents: type-checked uploads, malware-scanned like other uploads, 20 MB maximum.
- https links.
- External video links. No video is hosted, and the UI says so.
- Reading text.

**Learner access**
- Before enrolling, learners see the outline only: titles, with no text, links or files.

**Progress**
- Marking a module done is idempotent and moves progress, up to 99%. 100% happens only on completion.
- Self-completion needs every required module (`content_incomplete`).
- Archived modules are hidden from learners.

### 14. HR helpdesk

**Topics** (`helpdesk:manage`)
- Each topic sets first-reply and resolution targets in hours, and whether it is confidential.

**Raising tickets**
- Any employee can raise a ticket. Numbers are `HD-YYYY-NNNNN`, allocated under an advisory lock.

**Confidentiality**
- A confidential ticket is visible only to its requester and to holders of `helpdesk:confidential`. This covers the queue, notifications and assignment.
- A ticket never stops being confidential.
- Agents never see or work their own tickets.

**Agents**
- Internal notes and internal attachments are never returned to the requester.
- Resolving needs a note.

**Requesters**
- They can close with a 1–5 rating.
- They can reopen within 7 days, with a reason.
- They can withdraw an open ticket.

**Worker jobs**
- A breach notice is sent once per ticket.
- Resolved tickets close themselves after 7 days.

**Report** (`helpdesk:manage`)
- On-time first-reply and resolution rates, average rating, and tickets open past target.
- It respects the reader's confidentiality access.

### 15. HR letters

**Templates**
- Placeholders come from a fixed list; an unknown or malformed placeholder is refused.
- A template is sensitive when it uses salary or exit placeholders, or when it is a salary certificate or relieving letter. Sensitive templates always need approval.

**Preparing a letter**
- Values come from current records: employee, designation, department, company profile, and the last working day from the F&F settlement.
- If a needed value is missing, preparation is refused with `missing_data` and the list of missing fields. It is never left blank or invented.
- Nobody can prepare a letter about themselves.

**Approval** (maker-checker)
- A sensitive letter must be approved by a `letters:approve` holder who is not its requester, its preparer or the employee (`self_approval`).
- Rejection needs a reason.
- A sensitive letter cannot be issued before it is approved (`approval_required`).

**Issuing**
- The prepared text is frozen on the letter and rendered to a PDF with fpdf2.
- The PDF is stored as a generated file (`hr_letter`, scan not required) together with its SHA-256.
- An issued letter cannot be cancelled or issued again.

**Access**
- Only the employee and HR can see or download a letter.
- The employee sees the text only once the letter is issued.
- Employees can request templates marked as requestable, and can withdraw their own pending request.
- Every step is audited, including downloads.

### Shared changes (batch 3)

**Backend**
- `learning_service` gained `complete_enrolment`, which is shared by manual completion and an assessment pass. It issues the certificate, records skills and completes paths.
- Worker: helpdesk breach notices and auto-close are added to the periodic job.

**Frontend**
- API client `api/enablement.ts`.
- Pages:
  - `features/phase19/LearningExtrasPages.tsx`: learning paths, and course detail (content, assessment, assessment setup).
  - `features/phase19/ServicePages.tsx`: helpdesk, ticket view, letters.
- Course cards link to the course detail page.
- Nav entries: Learning paths, HR helpdesk, HR letters.

**Test fix**
- `test_auth_required` was failing on the Phase 19 batch 1–2 public routes (career site, job feeds). Those routes are public by design. They are now listed in its public allowlist one by one, each with its credential noted; the test still flags any other anonymous route.

### Verification (batch 3)

**Migration 0043**
- Scratch round trip 0042 → 0043 → 0042 → 0043: RLS tables went 265 → 278 → 265 → 278, with 0 model/DB differences.
- Dev DB upgraded: tenants (153) and employees (60143) unchanged; RLS tables 278; permissions 173 → 178.

**Backend**

| Test file | Passed |
|---|---|
| `test_phase19_learning_paths` | 3 |
| `test_phase19_assessments` | 4 |
| `test_phase19_course_content` | 2 |
| `test_phase19_helpdesk` | 4 |
| `test_phase19_letters` | 4 |

- Related regression (auth, RLS, tenant isolation, permissions, documents, learning, performance, grievances, all Phase 19): 211 passed after the allowlist fix.
- ruff (lint and format) is clean, and mypy is clean on `app` (332 files).

**Frontend**
- vitest 259/259 (new `src/features/phase19-enablement.test.tsx`, 8 tests); tsc clean.
- E2E `e2e/phase19-enablement.spec.ts` 3/3 on the rebuilt local stack:
  - a learning path with a graded assessment;
  - a confidential helpdesk ticket whose internal notes stay hidden;
  - a sensitive letter approved by someone else, then issued and downloaded.

## Batch 4: two-step verification, bank salary file, GL journal export, expense OCR, mileage

Migration `0044` adds:
- 11 company tables, all with row-level security: `mfa_challenges`, `bank_file_formats`, `bank_salary_files`, `bank_salary_file_lines`, `gl_account_mappings`, `gl_journals`, `gl_journal_lines`, `receipt_scans`, `mileage_settings`, `mileage_rates`, `mileage_trips`;
- one account-level table without RLS, holding hashes only: `user_mfa_recovery_codes`;
- nullable MFA columns on `users`;
- `tenant_auth_settings.mfa_policy` (default `optional`, with a check constraint).

No permission is added; the existing payroll, expense and security permissions are reused. No existing row changes. The downgrade removes only what this revision added.

Models are in `app/models/finance_security.py`. Routes are in `app/api/v1/mfa.py`, `app/api/v1/payroll_exports.py` (payroll feature) and `app/api/v1/expense_extras.py` (expenses feature).

### 16. Two-step verification (TOTP)

**Service:** `app/services/mfa_service.py`

**TOTP**
- RFC 6238: SHA-1, 6 digits, 30-second steps, ±1 step drift.
- Replay protection: the last accepted step is stored per user. That step and every earlier step are refused.
- QR codes are rendered on the server by `segno` and shown as an image.

**Enrolment** (`/me/mfa`)
- `setup` stores a pending secret, encrypted, which expires after 15 minutes.
- `enable` needs a current code. It stores the secret encrypted and returns 10 recovery codes once (stored as SHA-256 hashes). It revokes every other session and issues a fresh one.
- `disable` and `recovery-codes` (regenerate) need the password plus a TOTP or recovery code.
- Disabling is refused while the policy requires MFA.

**Sign-in**
- After a correct password or mobile OTP, a user with MFA gets `{mfa_required, challenge_token, kind}` instead of tokens. No session or refresh cookie is issued until `/auth/mfa/verify` succeeds.
- When the policy requires MFA and the user has not enrolled, the challenge is `setup` and enrolment happens inside the sign-in (`/auth/mfa/setup`, `/auth/mfa/setup/confirm`).
- Challenges are company-bound and single use. They expire after 5 minutes and allow 5 attempts.
- Rate limits: 10 attempts per user per 15 minutes and 60 per IP per hour. Successful attempts count too.

**Company policy** (`/company/security/mfa`, `security:manage`)
- Policies: `optional`, `required_privileged` (holders of security, role, user, billing, settings, integration, audit or payroll approve/process permissions), or `required_all`.
- The overview shows members, enrolment and who is required but not enrolled.
- Admin reset rules:
  - needs a reason;
  - is audited;
  - is never allowed on yourself;
  - is refused for people who also belong to another company or the platform console;
  - revokes the person's sessions.

**Not covered**
- SSO sign-in: the identity provider's MFA applies.
- The platform console.
- Invitation acceptance: the policy applies at the next sign-in.
- Existing sessions continue after a policy change.

**Frontend**
- `features/phase19/MfaSignIn.tsx`: sign-in step, setup in sign-in, recovery codes.
- `features/phase19/MfaPages.tsx`: the account card, and the admin card on the security settings page.

### 17. Bank salary file

**Service:** `app/services/bank_file_service.py`

**Formats** (`payroll:configure`)
- A format is a named, delimited layout built from a whitelist of fields:
  - employee, bank and amount fields;
  - value date and reference;
  - debit account hint.
- Settings: delimiter, header row, date format and decimals.
- A format can be archived. Each file keeps a snapshot of the format it used.

**Preparation** (maker, `payroll:process`)
- Only runs with status `approved`, `payment_processing` or `paid` can be prepared. The value date cannot be in the past.
- Items are excluded with a reason when they are:
  - already in an active file;
  - already paid;
  - in error;
  - zero net pay;
  - without a bank account;
  - on an unverified account;
  - in a different currency.
- When nobody is left, preparation is refused (`nothing_to_pay`). A partial unique index prevents an item from being in two active files.

**Approval** (checker, `payroll:approve`)
- The maker cannot approve (`maker_checker`).
- Approval re-reads every account. Any change to status, last 4 digits or routing code refuses it (`bank_details_changed`).
- The file is then rendered with formula-safe cells, re-parsed and checked against the approved lines, stored Fernet-encrypted, and its SHA-256 is recorded.
- Rejection needs a comment and releases the items. Cancel needs a reason.

**Download**
- Checks integrity, then audits and counts the download.
- Screens show the last 4 digits only.

**What it never does**
- Nothing is sent to a bank.
- Payroll rows, including payment status, are never changed.

### 18. GL journal export

**Service:** `app/services/gl_journal_service.py`

**Mappings** (`payroll:configure`)
- An account per line type: earning, deduction, employer contribution expense and liability, net pay.
- A mapping can be a default or for a specific component code; specific beats default.
- A mapping can optionally be split by department or cost centre (through the department).

**Posting**
- Earnings are debits; deductions and net pay are credits.
- Employer contributions debit expense and credit liability.
- Lines are netted per account and split key.

**Checks before writing**
- Every employee's earnings minus deductions must equal net pay.
- Total debits must equal total credits.
- Every line must be mapped (`unmapped_lines`).
- Each line is one-sided (database check).

**Exports**
- Exports are allowed for approved, payment-processing and paid runs. A partial unique index allows one exported journal per run (`duplicate_journal`).
- A journal can be voided with a reason. A preview shows the lines and any problems without saving.
- Downloads are CSV, checked against the stored SHA-256.

### 19. Expense OCR (receipt scans)

**Service:** `app/services/receipt_ocr_service.py`

**Readers** (adapter interface `ReceiptReader`)
- PDF receipts with a text layer are read locally (`pdf_text`, pypdf): merchant, date, total and tax, each with a confidence score.
- Images have no reader: `RECEIPT_OCR_PROVIDER=none`, so the status is `ocr_unavailable` and the employee types the values. Naming any other provider is refused rather than simulated. **Live OCR is BLOCKED.**

**Confirmation**
- Read values are marked "unverified".
- `confirm` stores the employee's values and which fields they corrected. It refuses future dates.
- Only a confirmed scan can become an expense item (`receipt_unverified`), and only once. The item lands on the employee's draft claim and goes through the normal approval.
- Nothing is approved automatically.

**Duplicates**
- Scans are flagged on the same file hash and on the same merchant, date and amount, including existing expense items.
- Approvers see the flags and corrections (`/expenses/claims/{id}/receipt-checks`).

**Privacy:** scans are visible only to the uploader.

**Shared code:** `expense_service.store_receipt` was extracted, so scans reuse the receipt upload checks (type sniffing, size, malware scan hook).

### 20. Mileage

**Service:** `app/services/mileage_service.py`

**Settings and rates** (`expenses:manage`)
- Settings: the mileage expense category, an evidence threshold in km and a per-trip limit.
- Rates are per vehicle type with effective dates. Overlapping rates are refused; rates are ended rather than edited.

**Trips**
- Employees add trips to their own draft claim: date, from, to, distance, round trip, vehicle, purpose.
- The server computes the amount as distance × (2 for a round trip) × the rate in force on the trip date. It freezes the rate on the trip and creates the expense item; a client-sent amount is ignored.
- Refused: no rate, future dates, the same start and end, and over the limit.

**Evidence and approval**
- Evidence can be attached. Above the threshold, submission is blocked until it is.
- Trips are approved through the normal expense workflow.

**Report** (`expenses:read:all`): distance and amount by employee and vehicle.

**No location tracking:** nothing is collected beyond what the employee types (no GPS), and the page says so.

### Shared changes (batch 4)

**Backend**
- `auth_service.login` and `otp_service.verify_login` now return either tokens or an MFA challenge. `/auth/login` and `/auth/otp/verify` respond with that union.
- `app.core.http.plain_json` keeps decimals as strings in the new dict responses.
- New setting `receipt_ocr_provider` (default `none`).
- New dependency `segno`.
- `test_auth_required` allowlists the three public `/auth/mfa/*` routes, which are authenticated by the challenge token.

**Frontend**
- API clients `api/mfa.ts` and `api/financeSecurity.ts`.
- Pages `features/phase19/PayrollExportPages.tsx` (bank files, GL journal) and `ExpenseExtrasPages.tsx` (receipts, mileage).
- Nav entries: Receipts, Mileage, Bank salary files, GL journal export.
- The MFA sign-in step is a separate module, so the main bundle stays under the 600 kB warning (599.28 kB).

### Verification (batch 4)

**Migration 0044**
- Scratch round trip 0043 → 0044 → 0043 → 0044: RLS tables went 278 → 289 → 278 → 289; permissions stayed at 178; 0 model/DB differences.
- Dev DB upgraded: tenants (153), employees (60143) and permissions (178) unchanged; RLS tables 289.

**Backend**

| Test file | Passed |
|---|---|
| `test_phase19_mfa` | 7 |
| `test_phase19_payroll_exports` | 7 |
| `test_phase19_expense_extras` | 6 |

- Full backend suite: **1506 passed, 7 skipped, 0 failed** (11 min 53 s). The 7 skips are `test_scanning.py`, which needs a running ClamAV.
- ruff (lint and format) is clean, and mypy is clean on `app` (342 files).
- One earlier combined run of the new files stalled with no output. It was stopped, then re-run with a faulthandler timeout, and passed (20/20 in 30 s). It could not be reproduced.

**Frontend**
- vitest 268/268. New files: `phase19-mfa-login.test.tsx` (2 tests) and `phase19-finance.test.tsx` (7 tests).
- tsc is clean, and `npm run build` succeeds with no size warning.

**E2E** (`e2e/phase19-finance.spec.ts`, on the rebuilt local stack)
- Passed:
  - two-step verification enrolled in the browser, with a replayed code refused;
  - a clean-up guard;
  - a photo receipt kept unverified, plus the mileage page.
- **Skipped:** the bank-file journey. The demo company has no approved payroll run, and approving one just for a test would permanently change demo payroll records. The backend tests cover the flow.
- Two test-selector fixes were needed: the "Receipts" and "Close" buttons each matched two elements.
- A second run within 15 minutes hit the MFA attempt limit, so the test's own clean-up was refused, which is the limit working as designed. The clean-up now falls back to the audited admin reset.
- Regression on the earlier Phase 19 specs: 10 tests, 9 passed on the first run. The helpdesk test failed in its clean-up step and passed on an immediate re-run.
