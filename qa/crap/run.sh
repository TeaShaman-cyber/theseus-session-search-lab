#!/bin/sh
set -eu
ROOT=$(git rev-parse --show-toplevel)
cd "$ROOT"
OUT=$(realpath -m "${1:?output directory required}")
mkdir -p "$OUT"
test ! -e "$OUT/crap.json"
test -z "$(git status --porcelain --untracked-files=no)" || {
    echo "Tracked source is dirty; commit before measuring" >&2; exit 2;
}
python -m unittest discover -s qa/crap -p 'test_*.py'
cat > "$OUT/coverage.ini" <<'EOF'
[run]
branch = True
source = session_search,scripts
patch = subprocess
parallel = True
relative_files = True
EOF
export COVERAGE_FILE="$OUT/.coverage"
python -m coverage run --rcfile="$OUT/coverage.ini" -m unittest discover -s tests -p 'test_*.py' > "$OUT/python-tests.log" 2>&1
python -m coverage combine --rcfile="$OUT/coverage.ini"
python -m coverage lcov --rcfile="$OUT/coverage.ini" -o "$OUT/python.lcov"
(
    cd functions
    node --test --experimental-test-coverage --test-reporter=spec --test-reporter-destination="$OUT/js-tests.log" --test-reporter=lcov --test-reporter-destination="$OUT/js.lcov" tests/*.test.mjs
)
python qa/crap/report.py --python-lcov "$OUT/python.lcov" --js-lcov "$OUT/js.lcov" --out "$OUT"

python qa/crap/sonar_scope.py --evidence "$OUT" --expected-sha "$(git rev-parse HEAD)" --export
