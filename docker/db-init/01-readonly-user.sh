#!/bin/sh
# Runs once, when the Postgres volume is first created.
# Creates "top10_ro": can read every table the owner creates (now or later via migrations),
# cannot write anything.
set -eu
psql -v ON_ERROR_STOP=1 \
     --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
     -v ro_pw="$DB_RO_PASSWORD" -v db="$POSTGRES_DB" -v owner="$POSTGRES_USER" <<'EOSQL'
CREATE ROLE top10_ro LOGIN PASSWORD :'ro_pw';
ALTER ROLE top10_ro SET default_transaction_read_only = on;
GRANT CONNECT ON DATABASE :"db" TO top10_ro;
GRANT USAGE ON SCHEMA public TO top10_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO top10_ro;
ALTER DEFAULT PRIVILEGES FOR ROLE :"owner" IN SCHEMA public GRANT SELECT ON TABLES TO top10_ro;
EOSQL
echo "read-only user top10_ro created"
