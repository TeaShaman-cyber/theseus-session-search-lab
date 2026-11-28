"""Advisory CRAP: exact source paths, explicit coverage denominator and unknowns."""
import argparse
import json
from pathlib import Path
import subprocess

from crapper.coverage import parse_lcov
from crapper.crap import crap_score
from crapper.languages import functions_in_file


def score_function(function, record):
    row = dict(path=function.path, name=function.name, namespace=function.namespace,
               start_line=function.start_line, end_line=function.end_line,
               complexity=function.complexity, coverage_kind=None, covered=None,
               total=None, coverage_pct=None, crap=None, reason="missing coverage record")
    if record is None:
        return row
    for kind, counts in (("branch", record.branches), ("line", record)):
        selected = [v for line, v in counts.items()
                    if function.start_line <= line <= function.end_line]
        covered = sum(v[0] for v in selected)
        total = sum(v[1] for v in selected)
        if total:
            pct = 100 * covered / total
            row.update(coverage_kind=kind, covered=covered, total=total,
                       coverage_pct=round(pct, 4),
                       crap=round(crap_score(function.complexity, pct), 4), reason=None)
            return row
    row["reason"] = "no measured points in function range"
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python-lcov", type=Path, required=True)
    parser.add_argument("--js-lcov", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    files = subprocess.check_output(["git", "ls-files", "-z"], text=True).split("\0")
    py = parse_lcov(args.python_lcov.read_text())
    js = parse_lcov(args.js_lcov.read_text())
    rows = []
    for path in files:
        if path.startswith(("session_search/", "scripts/")) and path.endswith(".py"):
            language, record = "python", py.get(path)
        elif (path.startswith("functions/") and path.endswith(".mjs")
              and not path.startswith("functions/tests/")
              and path not in ("functions/build.mjs", "functions/verify-bundle.mjs")):
            language, record = "typescript", js.get(path.removeprefix("functions/"))
        else:
            continue
        for function in functions_in_file(language, Path(path).read_text(), path, str(Path.cwd())):
            rows.append(score_function(function, record) | {"language": language})
    rows.sort(key=lambda row: (row["crap"] is None, -(row["crap"] or 0), row["path"], row["start_line"], row["name"]))
    summary = {}
    for language in ("python", "typescript"):
        subset = [r for r in rows if r["language"] == language]
        summary[language] = dict(units=len(subset), unknown=sum(r["crap"] is None for r in subset),
                                 above_30=sum(r["crap"] is not None and r["crap"] > 30 for r in subset))
    result = dict(schema="session-search-crap-v1", source_sha=subprocess.check_output(
        ["git", "rev-parse", "HEAD"], text=True).strip(), summary=summary, rows=rows)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "crap.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    lines = ["# Advisory CRAP", "", "Source: " + result["source_sha"], "",
             "Nested functions may be counted in their outer unit. Branch/line coverage is not basis-path coverage.",
             "Missing coverage is UNKNOWN. Threshold 30 is advisory.", "",
             "| Function | CC | Coverage kind | Covered/total | CRAP |", "|---|---:|---|---:|---:|"]
    for r in rows:
        coverage = "UNKNOWN" if r["total"] is None else f'{r["covered"]}/{r["total"]}'
        lines.append(f'| {r["path"]}:{r["start_line"]} {r["name"]} | {r["complexity"]} | '
                     f'{r["coverage_kind"] or "UNKNOWN"} | {coverage} | {r["crap"] if r["crap"] is not None else "UNKNOWN"} |')
    (args.out / "crap.md").write_text("\n".join(lines) + "\n")
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
