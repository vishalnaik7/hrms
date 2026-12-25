FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_DEFAULT_TIMEOUT=120 \
    PIP_RETRIES=10

WORKDIR /app

# Phase 16: apply Debian security updates at build time (the image scan found fixable CVEs in a
# stale base layer). CI builds with --pull so the base itself is current as well.
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY alembic.ini .
COPY migrations ./migrations
COPY app ./app

# Local file storage (company logos, import files); mount a volume here.
RUN useradd --system --uid 10001 hrms && mkdir -p /app/var/storage && chown -R hrms /app/var
USER hrms

EXPOSE 8000

# Worker processes per container (uvicorn reads WEB_CONCURRENCY). Keep
# workers x (DB_POOL_SIZE + DB_MAX_OVERFLOW) below PostgreSQL's max_connections.
ENV WEB_CONCURRENCY=4

# X-Forwarded-For / -Proto are honoured only from these proxy addresses (comma-separated
# IPs or CIDRs; uvicorn reads FORWARDED_ALLOW_IPS). Set it to your load balancer or ingress
# addresses; never "*" where clients can reach the container directly, or they could spoof
# their IP and dodge rate limits. The Host header must be passed through unchanged.
ENV FORWARDED_ALLOW_IPS=127.0.0.1

# Phase 16: release identifier (CI passes the tag or commit), reported by /health/live and metrics.
ARG APP_VERSION=dev
ENV APP_VERSION=${APP_VERSION}
LABEL org.opencontainers.image.title="connecthive-hrms-backend"       org.opencontainers.image.version="${APP_VERSION}"

# Stateless: scale further by running more replicas behind a load balancer.
# On SIGTERM uvicorn stops accepting connections and waits up to 30 s for in-flight requests
# (keep the orchestrator's stop grace period above this, e.g. compose stop_grace_period: 40s).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--timeout-graceful-shutdown", "30"]
