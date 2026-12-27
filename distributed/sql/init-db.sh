#!/usr/bin/env bash
set -euo pipefail

psql \
  --username "$POSTGRES_USER" \
  --dbname "$POSTGRES_DB" \
  --set ON_ERROR_STOP=1 <<'SQL'

\getenv app_password AIOPS_DB_PASSWORD

CREATE ROLE aiops_user
    WITH LOGIN
    PASSWORD :'app_password'
    NOSUPERUSER
    NOCREATEDB
    NOCREATEROLE
    NOREPLICATION;

REVOKE ALL ON DATABASE aiops_db FROM PUBLIC;

GRANT CONNECT ON DATABASE aiops_db TO aiops_user;

REVOKE CREATE ON SCHEMA public FROM PUBLIC;

CREATE SCHEMA aiops AUTHORIZATION aiops_user;

ALTER ROLE aiops_user IN DATABASE aiops_db
    SET search_path = aiops, public;

SQL

echo "AIOps database initialization completed."
