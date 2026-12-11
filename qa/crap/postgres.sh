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
docker run -d --name "$name" --mount "type=bind,source=$socket_root/socket,target=/qa-socket" -e POSTGRES_HOST_AUTH_METHOD=trust postgres@sha256:e711be2c7ff64c9eb8883fc87571621be6caa2f943d825a49e5d20ac5b0221d7 -c listen_addresses='' -c unix_socket_directories=/var/run/postgresql,/qa-socket >/dev/null
docker exec "$name" sh -c 'apt-get update -qq && apt-get install -y -qq --no-install-recommends postgresql-17-plpgsql-check=2.11.1-1.pgdg13+1' > "$OUT/pg-install.log" 2>&1
docker network disconnect bridge "$name"
data_volume=$(docker inspect "$name" --format '{{range .Mounts}}{{if eq .Type "volume"}}{{println .Name}}{{end}}{{end}}')
printf '%s\n' "$data_volume" | grep -Eq '^[0-9a-f]{64}$'
test "$(printf '%s\n' "$data_volume" | wc -l)" -eq 1
for _ in $(seq 1 30); do
    if docker exec "$name" pg_isready -U postgres >/dev/null 2>&1; then break; fi
    sleep 1
done
docker exec "$name" psql -X -U postgres -Atqc 'show server_version' > "$OUT/pg-version.txt"
docker exec "$name" psql -X -U postgres -Atqc 'show server_version_num' > "$OUT/pg-version-num.txt"
test "$(cat "$OUT/pg-version-num.txt")" = 170012 || {
    echo "PostgreSQL runtime differs from qualified Neon 17.12" >&2; exit 2;
}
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
python -m qa.crap.postgres_encoding_reference sql > "$socket_root/encoding.sql"
docker exec -i "$name" psql -X -qAt -v ON_ERROR_STOP=1 -U postgres < "$socket_root/encoding.sql" > "$socket_root/encoding.jsonl"
python -m qa.crap.postgres_encoding_reference verify < "$socket_root/encoding.jsonl" > "$OUT/postgres-encoding-reference.json"
docker exec -i "$name" psql -X -qAt -v ON_ERROR_STOP=1 -U postgres < qa/crap/sealed_lifecycle_reference.sql > "$OUT/sealed-lifecycle-reference.json"
# Test the opt-in metadata schema separately, only in this disposable database.
{
    printf '%s\n' 'CREATE ROLE session_search_semantic_worker NOLOGIN;'
    cat sql/semantic_refresh/001_metadata_v1.sql sql/semantic_refresh/002_worker_grants.sql
    printf '%s\n' 'CREATE ROLE session_search_index_source_reader NOLOGIN;'
    cat sql/semantic_refresh/003_index_source_v1.sql sql/semantic_refresh/004_index_source_reader_grants.sql
    cat sql/semantic_refresh/005_metadata_hardening.sql
    cat qa/crap/semantic-refresh-smoke.sql qa/crap/index-source-smoke.sql
} | docker exec -i "$name" psql -X -qAt -v ON_ERROR_STOP=1 -U postgres > "$OUT/semantic-refresh-smoke.log"
grep -Fx SEMANTIC_REFRESH_SQL_PASS "$OUT/semantic-refresh-smoke.log"
grep -Fx INDEX_SOURCE_SQL_PASS "$OUT/semantic-refresh-smoke.log"
docker rm -fv "$name" >/dev/null
remaining_volumes=$(docker volume ls -q)
if printf '%s\n' "$remaining_volumes" | grep -Fxq "$data_volume"; then
    echo "Experiment data volume remains" >&2; exit 1
fi
printf '%s\n' 'experiment_data_volume_absent=true' > "$OUT/volume-retirement.txt"
rm -rf "$socket_root"
trap - EXIT
if docker inspect "$name" >/dev/null 2>&1; then exit 1; fi
echo POSTGRES_COVERAGE_SMOKE_PASS
python qa/crap/sql_report.py "$OUT"
python qa/crap/compare_js.py "$OUT"
