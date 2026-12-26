#!/bin/bash
# Runs once, when the data folder is empty. Creates the three roles, the app database and an empty copy for tests.
#   rag_owner  owns the tables and runs migrations
#   rag_app    runs the service; row-level security always applies to it
#   rag_auth   cannot log in; owns only the two login lookup functions
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
  -v owner_password="$RAG_OWNER_PASSWORD" -v app_password="$RAG_APP_PASSWORD" <<'SQL'
CREATE ROLE rag_owner LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD :'owner_password';
CREATE ROLE rag_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD :'app_password';
CREATE ROLE rag_auth NOLOGIN BYPASSRLS;
GRANT rag_auth TO rag_owner WITH INHERIT FALSE, SET TRUE;
CREATE DATABASE rag OWNER rag_owner;
CREATE DATABASE rag_test_template OWNER rag_owner;
REVOKE ALL ON DATABASE rag, rag_test_template FROM PUBLIC;
GRANT CONNECT ON DATABASE rag, rag_test_template TO rag_app;
SQL

for database in rag rag_test_template; do
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$database" <<'SQL'
CREATE EXTENSION vector;
CREATE EXTENSION pg_textsearch;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO rag_app, rag_auth;
SQL
done
