-- Runs once when the database volume is first created.
-- Extensions are also created by the Alembic migration; creating them here lets the
-- separate test database use them without superuser rights later.
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS vector;

CREATE DATABASE hrms_test OWNER hrms;
\connect hrms_test
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS vector;
