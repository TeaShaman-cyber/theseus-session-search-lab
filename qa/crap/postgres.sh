#!/bin/sh
set -eu
cd "$(git rev-parse --show-toplevel)"
OUT=$(realpath -m "${1:?output directory required}")
mkdir -p "$OUT"
name="session-crap-pg-$$"
# No published ports, no source mounts, no production credentials.
docker run -d --name "$name" -e POSTGRES_HOST_AUTH_METHOD=trust postgres@sha256:07abc3f43c9395b0bdbbab36bc25ddb0e8d83cd4fcafb5fb7d6abe14ff156dd8 >/dev/null
trap 'docker rm -fv "$name" >/dev/null' EXIT
docker exec "$name" sh -c 'apt-get update -qq && apt-get install -y -qq --no-install-recommends postgresql-16-plpgsql-check=2.11.1-1.pgdg13+1' > "$OUT/pg-install.log" 2>&1
docker network disconnect bridge "$name"
docker exec "$name" psql -X -U postgres -Atqc 'show server_version' > "$OUT/pg-version.txt"
for f in sql/neon/*.sql; do
    docker exec -i "$name" psql -X -q -v ON_ERROR_STOP=1 -U postgres < "$f" >> "$OUT/pg-migrations.log" 2>&1
done
docker exec -i "$name" psql -X -q -v ON_ERROR_STOP=1 -U postgres < qa/crap/postgres-smoke.sql > "$OUT/postgres-coverage.csv"
docker rm -fv "$name" >/dev/null
trap - EXIT
if docker inspect "$name" >/dev/null 2>&1; then exit 1; fi
echo POSTGRES_COVERAGE_SMOKE_PASS
python qa/crap/sql_report.py "$OUT"
