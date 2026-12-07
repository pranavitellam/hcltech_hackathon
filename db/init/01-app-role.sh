#!/bin/sh
# Runs once, when the Postgres volume is first created.
# Creates the least-privilege login the API uses. Table grants are made by
# backend/migrations (so they stay in step with the schema).
set -e

psql -v ON_ERROR_STOP=1 \
     --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
     -v app_pw="$APP_DB_PASSWORD" -v db_name="$POSTGRES_DB" <<-'EOSQL'
	CREATE ROLE secureshield_app LOGIN PASSWORD :'app_pw';
	GRANT CONNECT ON DATABASE :"db_name" TO secureshield_app;
	GRANT USAGE ON SCHEMA public TO secureshield_app;
	REVOKE CREATE ON SCHEMA public FROM PUBLIC;
EOSQL
