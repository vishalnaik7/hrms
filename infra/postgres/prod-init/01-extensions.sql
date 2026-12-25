-- Phase 16: bundled production database (docker-compose.prod.yml, profile "bundled-db").
-- Extensions only; unlike infra/postgres/init there is no test database here.
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS vector;
