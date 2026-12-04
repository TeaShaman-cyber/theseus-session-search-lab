#!/bin/sh
set -eu
cd "$(git rev-parse --show-toplevel)"
OUT=$(realpath -m "${1:?output directory required}")
mkdir -p "$OUT"
test ! -e "$OUT/postgres-crap.json"
test -z "$(git status --porcelain --untracked-files=no)" || {
    echo "Tracked source is dirty; commit before measuring" >&2; exit 2;
}
socket_root=$(mktemp -d /tmp/sspg.XXXXXX)
name="session-crap-pg-${socket_root##*.}"
mkdir "$socket_root/socket"
chmod 777 "$socket_root/socket"
cleanup() {
    docker rm -fv "$name" >/dev/null 2>&1 || true
    rm -rf "$socket_root"
}
trap cleanup EXIT
# No published ports or credentials; only a socket under a private temporary directory.
docker run -d --name "$name" --mount "type=bind,source=$socket_root/socket,target=/qa-socket" -e POSTGRES_HOST_AUTH_METHOD=trust postgres@sha256:07abc3f43c9395b0bdbbab36bc25ddb0e8d83cd4fcafb5fb7d6abe14ff156dd8 -c listen_addresses='' -c unix_socket_directories=/var/run/postgresql,/qa-socket >/dev/null
docker exec "$name" sh -c 'apt-get update -qq && apt-get install -y -qq --no-install-recommends postgresql-16-plpgsql-check=2.11.1-1.pgdg13+1' > "$OUT/pg-install.log" 2>&1
docker network disconnect bridge "$name"
for _ in $(seq 1 30); do
    if docker exec "$name" pg_isready -U postgres >/dev/null 2>&1; then break; fi
    sleep 1
done
docker exec "$name" psql -X -U postgres -Atqc 'show server_version' > "$OUT/pg-version.txt"
for f in sql/neon/*.sql; do
    docker exec -i "$name" psql -X -q -v ON_ERROR_STOP=1 -U postgres < "$f" >> "$OUT/pg-migrations.log" 2>&1
done
docker exec -i "$name" psql -X -q -v ON_ERROR_STOP=1 -U postgres < qa/crap/postgres-smoke.sql > "$OUT/postgres-coverage.csv"
(
    cd functions
    export SESSION_CRAP_PG_SOCKET="$socket_root/socket"
    node --test --experimental-test-coverage --test-reporter=spec --test-reporter-destination="$OUT/js-unit.log" --test-reporter=lcov --test-reporter-destination="$OUT/js-unit.lcov" tests/*.test.mjs
    node --test --experimental-test-coverage --test-reporter=spec --test-reporter-destination="$OUT/js-combined.log" --test-reporter=lcov --test-reporter-destination="$OUT/js-combined.lcov" tests/*.test.mjs ../qa/crap/postgres.integration.mjs
)
# The Python reference transforms data only; the existing harness owns psql.
python -m qa.crap.target_projection_reference prepare > "$socket_root/reference-source.json"
python -m qa.crap.target_projection_reference sql < "$socket_root/reference-source.json" > "$socket_root/reference.sql"
docker exec -i "$name" psql -X -qAt -v ON_ERROR_STOP=1 -U postgres < "$socket_root/reference.sql" > "$socket_root/reference-readback.jsonl"
cat "$socket_root/reference-source.json" "$socket_root/reference-readback.jsonl" > "$socket_root/reference-comparison.jsonl"
python -m qa.crap.target_projection_reference verify < "$socket_root/reference-comparison.jsonl" > "$OUT/target-projection-reference.json"
docker rm -fv "$name" >/dev/null
rm -rf "$socket_root"
trap - EXIT
if docker inspect "$name" >/dev/null 2>&1; then exit 1; fi
echo POSTGRES_COVERAGE_SMOKE_PASS
python qa/crap/sql_report.py "$OUT"
python qa/crap/compare_js.py "$OUT"
