# Environment files and secrets (Phase 16)

| File | In git | Purpose |
|---|---|---|
| `staging.env.example` / `production.env.example` | yes | Non-secret settings templates. |
| `staging.env` / `production.env` | **no** (git-ignored) | Your copies of the templates. |
| `$SECRETS_DIR/*` | **no**: outside the repository | One file per secret, read through `NAME_FILE`. |

## Secret files expected in `SECRETS_DIR`

Every secret is a single line, with no quotes. Create the directory as follows:
- Directory mode: `0750`.
- File mode: `0440`.
- Group: one that contains uid `10001`, the API and worker user, so the containers can read the files.

| File | Content | Used by |
|---|---|---|
| `database_url` | `postgresql+psycopg://hrms:<owner password>@<host>:5432/hrms`: the owner role, for migrations only | migrate, pre-deploy check |
| `app_database_url` | `postgresql+psycopg://hrms_app:<app password>@<host>:5432/hrms` | API, worker |
| `app_db_password` | The `<app password>` above | `app.scripts.db_roles` |
| `postgres_password` | The owner password. Only for the bundled database (profile `bundled-db`) | db, backup |
| `redis_url` | `redis://:<redis password>@redis:6379/0` | API, worker |
| `redis_password` | The `<redis password>` above | redis |
| `jwt_secret` | 64 random characters | API |
| `secrets_encryption_key` | 64 random characters. **Back it up separately**: without it, encrypted bank numbers and integration secrets in a database backup cannot be read. **Never change it**: values written before Phase 20 (and under the derived key `k0`) depend on it; see "Encryption keys and rotation" | API, worker |
| `secrets_encryption_keys` | Optional (Phase 20): versioned keys, `id:base64` pairs, comma-separated. **Back it up separately** like the key above | API, worker |
| `metrics_token` | At least 32 random characters. Prometheus sends it as a bearer token | API |
| `storage_s3_access_key`, `storage_s3_secret_key` | Bucket credentials | API, worker |
| `smtp_password` | Mail relay password | worker, API |
| `tls_cert.pem`, `tls_key.pem` | Wildcard certificate for `BASE_DOMAIN` and `*.BASE_DOMAIN` | proxy |

Optional, only when the feature is enabled: `razorpay_key_secret`, `razorpay_webhook_secret`, `twilio_auth_token`, `anthropic_api_key`, `error_tracking_dsn`. Each one also needs a `NAME_FILE=/run/secrets/<file>` line in the env file.

Generate random values on the server itself. Never paste them into chat, tickets or the repository:

```bash
umask 077
openssl rand -base64 48 | tr -d '\n=+/' | cut -c1-64 > "$SECRETS_DIR/jwt_secret"
openssl rand -base64 48 | tr -d '\n=+/' | cut -c1-64 > "$SECRETS_DIR/secrets_encryption_key"
openssl rand -hex 24 > "$SECRETS_DIR/metrics_token"
openssl rand -hex 24 > "$SECRETS_DIR/redis_password"
```

## Secret managers

`NAME_FILE` is the integration point:
- **Kubernetes:** mount a `Secret`, or use the Secrets Store CSI driver for AWS Secrets Manager, GCP Secret Manager, Azure Key Vault or HashiCorp Vault, at `/run/secrets`.
- **Docker / Compose:** sync the manager's values into `SECRETS_DIR`, for example with Vault Agent or `aws secretsmanager get-secret-value` from a systemd unit before `docker compose up`.

The application reads each file once at start-up. To rotate a secret, change the file and then restart the containers, **except the encryption keys**: follow the next section.

## Encryption keys and rotation (Phase 20)

Stored secrets and identifiers (bank account numbers, PAN/UAN/ESI, MFA secrets, integration and webhook secrets, bank salary files) are encrypted with AES-256-GCM. Each value carries the id of its key. Keys live only in the secret store: the database holds key ids and fingerprints.

- `SECRETS_ENCRYPTION_KEYS_FILE` → a file with `k2026a:<base64>,k2027a:<base64>`, where each key is 32 random bytes: `openssl rand -base64 32`.
- `SECRETS_ACTIVE_KEY_ID=k2027a`: new values use this key.
- Without these settings, one key `k0` is derived from `secrets_encryption_key`. Values from before Phase 20 (Fernet, key id `legacy`) stay readable as long as `secrets_encryption_key` is unchanged.

To rotate:
1. Generate a new key. Add it to the keys file, **keeping every existing key**, and back the file up.
2. Set `SECRETS_ACTIVE_KEY_ID` to the new id. Restart the API and the worker together.
3. In the platform console, go to Security → Encryption, then:
   - check that the new key is "active" and that there are no problems;
   - start a rotation, with a reason (this needs a fresh authenticator code);
   - wait for the worker to finish the run. It is resumable: a restart continues from the last batch.
4. Run "Verify integrity". Look at any failures in the run: they are recorded with the row only, and the value is left unchanged.
5. When an old key shows 0 values, retire it in the console. The console refuses while any value uses the key, while the key is active, or while a run is open. Then remove it from the keys file and restart. Keep an offline backup of retired keys for as long as database backups that use them are kept.

To roll back: set `SECRETS_ACTIVE_KEY_ID` back to the previous key (it is still configured), restart, and use "Roll back" on the run.

Never reuse a key id for different key material. The console detects this and stops every rotation.

An external key-management service (`SECRETS_KEY_PROVIDER=kms`) is not connected in this build, and start-up refuses it rather than falling back. Until one is connected, mount the keys file from your secret manager with `NAME_FILE`.
