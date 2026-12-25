# Phase 20, Batch 1, Module 2: Encryption key rotation

Status: implemented and tested locally (2026-12-14). Not deployed. Migrations `0046` and `0047`. Operator runbook: `infra/env/README.md` → "Encryption keys and rotation".

## Before

One Fernet key derived from `SECRETS_ENCRYPTION_KEY`, with no key id in the stored value and no way to rotate (SEC-02). `decrypt()` returned `None` for a value under another key, so changing the key silently made every encrypted value unreadable.

## Format and keys

- New values: AES-256-GCM, `ench1:<key id>:<base64url(nonce ‖ ciphertext ‖ tag)>`. The nonce is 96 random bits. The associated data is `ench1:<key id>`, so a value whose key id is edited fails authentication.
- Keys come from the deployment only: `SECRETS_ENCRYPTION_KEYS` (`id:base64` pairs, 32-byte keys) and `SECRETS_ACTIVE_KEY_ID`, both also supported as `NAME_FILE`. The database stores key ids and fingerprints (an HMAC of the key, never the key).
- Without explicit keys, `k0` is derived with HKDF from `SECRETS_ENCRYPTION_KEY`. `k0` stays readable after explicit keys are added.
- Values from before Phase 20 are Fernet tokens, shown as key id `legacy`. They stay readable as long as `SECRETS_ENCRYPTION_KEY` is unchanged.
- Configuration is validated at start-up in every environment. These all refuse to start:
  - malformed base64, a wrong key length, a duplicate id, a reserved id (`legacy`, `k0`), or an active id that is not configured;
  - `SECRETS_KEY_PROVIDER=kms`: no key-management service is connected in this build, and it is refused rather than faked.
  Error messages never contain key material.
- `secrets.decrypt()` keeps its contract: `None` when a value cannot be used, logging only the reason and key id. `decrypt_strict()` raises `CipherError` with `malformed`, `unknown_key` or `tampered`.

## Every encrypted location (`encryption_rotation_service.LOCATIONS`)

There are 16 columns, plus one JSONB field and one set of stored files. A test fails if a new `*_encrypted` column is not registered.

| Location | Tenant data |
|---|---|
| `ats_connections.secret_encrypted`, `integration_connections.secret_encrypted`, `job_board_channels.secret_encrypted`, `biometric_devices.secret_encrypted` | yes |
| `bank_accounts.account_number_encrypted` | yes |
| `employee_statutory_profiles.pan_encrypted`, `.uan_encrypted`, `.esi_number_encrypted` | yes |
| `esignature_configs.api_key_encrypted`, `.webhook_secret_encrypted`, `sso_configs.client_secret_encrypted`, `workflows.webhook_secret_encrypted` | yes |
| `users.mfa_secret_encrypted`, `.mfa_pending_secret_encrypted` | global |
| `platform_memberships.mfa_secret_encrypted`, `.mfa_pending_secret_encrypted` | platform |
| `tax_declarations.rent[*].landlord_pan_encrypted` (JSONB) | yes |
| Stored objects of `stored_files` with purpose `bank_salary_file` | yes |

## Rotation run

1. Configure a new key next to the old ones, make it active, and restart the API and the worker.
2. In Security → Encryption keys, select "Rotate to <id>" and give a reason. This needs `platform:security:manage` and a fresh code (step-up). Only one run can be open at a time (partial unique index).
3. The worker (`encryption_rotation` job, about 10 seconds per pass) processes batches of 200:
   - Values already under the target key are skipped, so nothing is re-encrypted twice and a second run changes nothing.
   - Every other value is decrypted, encrypted under the target key, and verified by decrypting the result.
   - The row is updated with compare-and-swap (`WHERE id = … AND col = <value read>`). A value the application changed meanwhile is not overwritten; it is counted as a conflict, because it was already written under the active key.
   - A value that cannot be decrypted is left unchanged and recorded in `encryption_rotation_failures`, with the location, row id, company, key id and reason. Values are never recorded.
   - JSONB rent rows are updated as a whole with compare-and-swap. Other entries and fields are preserved.
   - A file is written to a new object, then the row is pointed to it. The old object is deleted only after the batch commits, so a crash at any moment leaves a readable file.
   - The cursor and totals are committed with every batch, so an interrupted run (worker restart, crash) resumes from the last batch. The run row is locked per batch with `FOR UPDATE SKIP LOCKED`, so parallel workers never process the same run.
   - If the active key changes or the target key disappears during a run, the run stops (status `failed`, with a message).
4. The run ends as `completed`, or `completed_with_failures`. Each step is audited:
   - `encryption.rotation_started`, `_completed`, `_cancelled`, `_failed`;
   - `encryption.integrity_checked`;
   - `encryption.key_retired`.

Cancel stops a run after its current batch. Every value stays readable, because each one names its key.

## Integrity, retirement, rollback

- **Verify integrity** (`POST …/verify`) decrypts every stored value in memory and returns counts per location (`ok`, `tampered`, `unknown_key`, `malformed`, `missing`). Values are never returned.
- **Retire** (`POST …/keys/{id}/retire`, step-up plus reason) is refused when:
  - any stored value uses the key (409 `key_in_use`, with counts per location);
  - the key is active (`key_active`);
  - a run is open (`rotation_running`).
  Key material is never deleted by the application. After retirement the operator removes the key from the configuration. A retired key that is made active again, or a known key id configured with different material, is reported and stops every rotation (409 `encryption_key_problem`).
- **Rollback**: set `SECRETS_ACTIVE_KEY_ID` back to the previous key. It is still configured, because it cannot be retired while values use it. Restart, then use "Roll back" on the run (`POST …/rotations/{id}/rollback`). This starts a run of kind `rollback`, which moves values back the same safe way. It is refused while the old target is still active.
- Usage and integrity counts always run in system scope (`rls.elevated`). This was a defect found during testing: from the platform console's RLS scope, company rows are invisible, so the counts were 0 and a key still in use could have been retired. It is fixed, and a regression test covers it.

## Endpoints (`/api/v1/platform/security/encryption`)

| Method and path | Access |
|---|---|
| `GET ""` (keys, counts per location and key, last 10 runs, problems) | `platform:security:manage` |
| `POST /verify` | `platform:security:manage` |
| `POST /rotations`, `/rotations/{id}/cancel`, `/rotations/{id}/rollback`, `/keys/{id}/retire` | `platform:security:manage` plus step-up |
| `GET /rotations/{id}` (with up to 200 failures) | `platform:security:manage` |

## Data model (migrations 0046, 0047)

There are three tables. `encryption_keys` (key_id, fingerprint, algorithm, status, timestamps, retired_by) and `encryption_rotation_runs` are platform tables without RLS. `encryption_rotation_failures` records each row's company, so migration 0047 gives it row-level security (system scope, own company, or platform scope for rows without a company). The console reads a run's failures through a named `rls.elevated` block. No existing table or row changes. Stored values keep their format until a run moves them. Round trip tested on a scratch database: 0045 ↔ 0046, drift 0. 0046 ↔ 0047 was also round-trip tested (RLS tables 289 ↔ 290). The dev database was upgraded 0044 → 0047 with no row removed.

## Limits

- The external key-management provider (AWS KMS, GCP KMS, Azure Key Vault, Vault Transit) is **not connected**. Keys reach the application through environment variables or mounted secret files, which a secret manager can populate.
- The associated data binds the key id, not the row or column. Someone with write access to the database could swap two ciphertexts between rows. Binding row context would need a format change and a rotation of every value.
- Retirement is enforced in the registry and in the console. The runtime keyring is built from configuration, so a retired key keeps decrypting until it is removed from the configuration. `legacy` and `k0` derive from `SECRETS_ENCRYPTION_KEY`, which stays required.
- AES-GCM with random nonces is safe up to about 2³² encryptions per key; rotate long before that.
- The dev database has no encrypted business values yet, so no rotation was run there. Rotation was exercised in the test suite.
