# Phase 2: database changes

Date: **7 December 2026**. A single new migration, `migrations/versions/20261207_0034_statutory_payroll.py` (revision 0034, down-revision 0033). No earlier migration was changed and no row is deleted. Models: `app/models/statutory.py`, plus additions in `app/models/payroll.py` and `app/models/people.py`.

Verification on a scratch database: upgrade from 0033 → 0034 → downgrade to 0033 → upgrade again all succeed, and comparing the models with the migrated schema finds **0 differences**. The existing permanent test `test_phase1_hardening` covers the comparison.

## 1. New tables

Every new table has `tenant_id` with row-level security. The policy `rls_tenant` is the standard expression: the system scope, or `tenant_id = app.tenant_id`.

### `statutory_rule_sets`
| Column | Type | Notes |
|---|---|---|
| `id`, `tenant_id` | uuid | |
| `kind` | varchar | check: `pf`, `esi`, `pt`, `lwf`, `income_tax` |
| `jurisdiction` | varchar | `IN`, or an ISO 3166-2:IN state code |
| `name` | varchar(150) | |
| `effective_from`, `effective_until` | date | check: until ≥ from |
| `financial_year` | varchar | income tax only (check `tax_year`: required for income tax; the service stores null for other kinds) |
| `params` | jsonb | validated by the kind's model before saving |
| `sources`, `unconfirmed` | jsonb | official references and open points |
| `template_key` | varchar | set when imported from a template |
| `status` | varchar | check: `draft`, `awaiting_approval`, `approved`, `rejected`, `retired` |
| `created_by`, `submitted_by`, `approved_by` | uuid → users | check `four_eyes`: `approved_by <> created_by` |
| `submitted_at`, `approved_at`, `retired_at` | timestamptz | |
| `decision_note` | varchar | |
| `version` | int | optimistic locking (`version_id_col`) |
| `created_at`, `updated_at` | timestamptz | |

Index `ix_statutory_rule_sets_lookup (tenant_id, kind, jurisdiction, status, effective_from)`.

### `employee_statutory_profiles`
One row per employee (`employee_id` unique, cascade on employee delete).

| Column | Notes |
|---|---|
| `pan_encrypted`, `uan_encrypted`, `esi_number_encrypted` | Fernet ciphertext (`app.core.secrets`). Never returned by the API |
| `pan_last4`, `uan_last4`, `esi_last4` | for masked display only |
| `pf_status` | `auto`, `member` or `excluded` (check) |
| `eps` | `auto`, `yes` or `no` (check) |
| `pf_on_actual_wages`, `vpf_percent` (check 0–100; the API allows 0–88), `pf_joined_on`, `previous_pf_member`, `previous_pf_exit_date` | |
| `esi_status` | `auto`, `covered` or `exempt` (check) |
| `esi_disability` | |
| `work_state` | overrides the location's state |
| `pt_exempt`, `pt_exempt_reason` | check: a reason is required when exempt |
| `lwf_exempt`, `tax_regime` (`old`/`new`, check), `metro_city` | |
| `updated_by`, `version`, timestamps | |

### `statutory_contributions`
One row per run item and kind. Reports read from this table, never by recalculating.

| Column | Notes |
|---|---|
| `run_id`, `run_item_id` (cascade), `employee_id`, `period_id` | unique (`run_item_id`, `kind`) |
| `financial_year` | e.g. `2026-27` |
| `kind` | `pf`, `esi`, `pt`, `lwf` or `tds` |
| `jurisdiction` | `IN` or the state |
| `wage_base`, `employee_amount`, `employer_amount` | numeric(14,2) |
| `details` | jsonb: the per-kind breakdown (PF/EPS/EDLI wages and shares; ESI period; PT slab; TDS regime and annual computation) |
| `rule_set_ids` | jsonb: the rule versions used |

Indexes:
- `ix_statutory_contributions_period (tenant_id, period_id, kind)`
- `ix_statutory_contributions_employee (tenant_id, employee_id, financial_year, kind)`
- `run_id`

### `tax_proofs`
| Column | Notes |
|---|---|
| `declaration_id` | FK `tax_declarations`, cascade |
| `item_id` | FK `tax_declaration_items`, **restrict** |
| `file_id` | FK `stored_files`, **restrict**: a proof's file cannot be deleted under it |
| `employee_id`, `amount`, `note` | |
| `status` | `pending`, `approved` or `rejected` (check). A rejection needs `rejection_reason` (check) |
| `reviewed_by`, `reviewed_at`, `history` (jsonb), `uploaded_by`, `created_at` | |

Indexes: `(tenant_id, declaration_id)`, `(tenant_id, status)`, `(tenant_id, employee_id)`.

## 2. Columns added to existing tables

All new columns are nullable or have a server default, so existing rows stay valid. Existing behaviour is unchanged until a company switches to calculated mode.

| Table | Column | Default / notes |
|---|---|---|
| `payroll_settings` | `statutory_mode` | `'external'`; check `external` / `calculated` |
| | `employer_tan`, `employer_pan`, `pf_establishment_code`, `esi_employer_code`, `default_work_state` | null |
| `pay_components` | `statutory_bases` varchar(10)[] | `'{}'` |
| `payroll_adjustments` | `statutory_bases` varchar(10)[] | `'{}'` |
| | `taxable` boolean | `true`. **Data change:** existing `source = 'expense'` rows are set to `false` (reimbursements are not salary) |
| `payroll_run_items` | `employer_contributions` jsonb | `'[]'` |
| | `statutory` jsonb | `'{}'` |
| `tax_declaration_items` | `section` varchar(20), `proof_required` boolean | null, `false` |
| `tax_declarations` | `regime` varchar(3) | null; check `old` / `new` |
| | `rent` jsonb | `'[]'`. The landlord PAN inside is encrypted and only its last 4 characters are kept |
| | `home_loan`, `previous_employer` jsonb | null |
| | `status` | widened to varchar(25); check recreated with `under_review` and `resubmission_required` |
| `tax_declaration_lines` | `approved_amount` numeric(14,2) | null. **Backfill:** lines of declarations already `approved` get `approved_amount = amount` (they had been approved as declared) |

## 3. RBAC and feature catalogue

- `sync_catalogue` writes the frozen catalogue in the migration. It adds 6 permissions (see the API document) and assigns them to the system roles.
- `features.implemented = true` for `payroll.tax_management`.

## 4. Downgrade

- The new statuses map back to the nearest earlier ones: `under_review` becomes `submitted` and `resubmission_required` becomes `rejected`. **No row is deleted.**
- The feature flag and the permission catalogue are restored to their 0032 state, and the new columns, tables, indexes and constraints are dropped.
- Dropping the Phase 2 tables discards their data. Run a downgrade only on a scratch database, as the project's practice already requires.

## 5. Data handling

- Identifiers (PAN, UAN, ESI number, landlord PAN) are stored only as ciphertext and last-4.
- `statutory_contributions` and `payroll_run_items` of approved runs are never updated. Corrections are new adjustments in later periods.
- Proof files stay in object storage under the normal retention. A proof cannot lose its file (FK restrict).
