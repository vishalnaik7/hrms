# Phase 16: CI/CD and release management

> The local copy of this project is **not a git repository**, so none of the workflows below have run on GitHub. Their individual commands were run locally; results are in `docs/phase16-test-report.md`. Their YAML was syntax-checked. Treat the first GitHub run as part of go-live verification.

## 1. Pipelines

| Workflow | Trigger | Jobs |
|---|---|---|
| `.github/workflows/ci.yml` | push to `main`, pull requests, `workflow_call` | **backend**:<br>- ruff, ruff format, mypy;<br>- `alembic upgrade head` + `alembic check`;<br>- **latest-migration round trip** (`downgrade -1` → `upgrade head` → `check`);<br>- **pre-deploy check at head**;<br>- pytest.<br>**frontend:** tsc, vitest, production build.<br>**security:**<br>- pip-audit (`--strict`);<br>- `npm audit --audit-level=high --omit=dev`;<br>- gitleaks with `.gitleaks.toml`;<br>- bandit (high severity).<br>**images:**<br>- builds both Dockerfiles with `APP_VERSION`;<br>- backend runs as uid 10001 and imports;<br>- `docker-compose.prod.yml config` is valid;<br>- Trivy (HIGH/CRITICAL with a fix fails the build).<br>**e2e:** Playwright against a 500-employee seed. |
| `.github/workflows/release.yml` | tag `v*.*.*` | Runs CI (`uses: ./ci.yml`). Checks that the `VERSION` file matches the tag. Builds and pushes `ghcr.io/<owner>/hrms-backend:<tag>` and `hrms-frontend:<tag>` with SBOM and provenance, plus a build-provenance attestation. **Deploys nothing.** |
| `.github/workflows/deploy.yml` | manual (`workflow_dispatch`): `version`, `target` | **staging:** GitHub environment `staging`, SSH to the host, `infra/deploy/deploy.sh staging <version>`.<br>**production:** see the approval gate below. |

### Production approval gate

The production job runs only if **all** of the following hold:

1. `target` is `staging-then-production`;
2. the repository variable `PRODUCTION_DEPLOY_ENABLED == 'true'`. It is **not set today, so production is disabled**;
3. the staging job of the same run succeeded (`needs: [staging]`);
4. a required reviewer approves the GitHub environment `production`;
5. on the host, `deploy.sh production` additionally refuses unless `PRODUCTION_DEPLOY_APPROVED=yes` is exported. The workflow does not export it, so the owner must add it on the host or in the workflow when go-live is approved.

The version input is validated against `^v\d+\.\d+\.\d+(-…)?$` and reaches the shell only through an environment variable, so expression injection is not possible.

## 2. Versioning

- Semantic versions. The `VERSION` file at the root (now `16.0.0`) and the git tag `v16.0.0` must match, or the release workflow fails.
- The image build argument `APP_VERSION` is baked into the image label and environment. The compose file also sets `APP_VERSION` explicitly, which wins.
- The running version is visible in `GET /health/live` → `{"version": …}`, in the `hrms_build_info{version=…}` metric and in the start-up log line `starting`.
- Images are immutable and referenced by tag. Optionally pin by digest from the release job output.

## 3. Release procedure

1. Merge to `main` with CI green.
2. Bump `VERSION`, tag `vX.Y.Z` and push the tag. The release workflow builds the images.
3. Run **Deploy** with `target=staging`. Wait for smoke checks to pass, then run the manual checks from the runbook (§5).
4. When go-live has been approved: set `PRODUCTION_DEPLOY_ENABLED=true`, configure the reviewers on the `production` environment, and add `PRODUCTION_DEPLOY_APPROVED=yes`. Then run **Deploy** with `target=staging-then-production`.

## 4. Rollback

| Layer | How | Rehearsed |
|---|---|---|
| Application (automatic) | If rollout or smoke checks fail, `deploy.sh` runs `rollback.sh <env> <previous>`, starting the previous images. | **Yes, locally.** A deliberately broken `16.0.0-rc3` backend went unhealthy, and the script rolled back to `16.0.0-rc2`. Smoke passed; exit 5 (see the test report). |
| Application (manual) | `sh infra/deploy/rollback.sh <env> [version]` | Same script. |
| Schema | Manual decision: `alembic downgrade <rev>` after reading that migration's notes. Some downgrades drop data. | CI downgrades the latest migration on every run. Locally, 0036 → 0035 → 0036 ran on `hrms_test`. |
| Data | Restore into a new database (`docs/phase16-backup-disaster-recovery.md`). | Restore drill executed locally. |

With one replica per service, compose recreates the containers, so **a deploy or rollback has a short outage**. In the rehearsal the API was unavailable from the rollout until the rolled-back stack passed smoke checks: about 80 s on the failed deploy, and under 40 s on the successful one. Zero-downtime releases need at least two API replicas behind the proxy, with rolling updates: an orchestrator or a blue/green compose project. This is not implemented.

## 5. What could not be verified here

- GitHub Actions execution (no repository or remote here). Org-owned repositories need a `GITLEAKS_LICENSE` for `gitleaks-action`; without one, swap in the gitleaks CLI step.
- Pushing to GHCR and the attestation.
- SSH deployment to real staging or production hosts. None exist yet.
