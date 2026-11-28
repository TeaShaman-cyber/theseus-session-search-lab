"""Compare identical source units with unit-only and combined PostgreSQL tests."""
import argparse
import json
from pathlib import Path
import subprocess

from crapper.coverage import parse_lcov
from crapper.languages import functions_in_file
from report import score_function


def key(row):
    return (row["path"], row["name"], row["start_line"], row["end_line"], row["complexity"])


def compare_rows(unit, combined):
    left, right = {key(r): r for r in unit}, {key(r): r for r in combined}
    if len(left) != len(unit) or len(right) != len(combined) or left.keys() != right.keys():
        raise ValueError("source unit inventory mismatch")
    rows = []
    for identity in sorted(left):
        a, b = left[identity], right[identity]
        if a["crap"] is None or b["crap"] is None:
            status = "UNKNOWN"
        elif (a["coverage_kind"], a["total"]) != (b["coverage_kind"], b["total"]):
            status = "DENOMINATOR_CHANGED"
        elif a["population"] != b["population"]:
            status = "POPULATION_CHANGED"
        else:
            status = "SAME_DENOMINATOR"
        rows.append(dict(unit=a, combined=b, comparison=status,
                         delta=round(b["crap"]-a["crap"],4) if status=="SAME_DENOMINATOR" else None))
    return rows


def read_rows(lcov):
    coverage = parse_lcov(lcov.read_text())
    rows = []
    for path in subprocess.check_output(["git","ls-files","-z","functions"], text=True).split("\0"):
        if not path.endswith(".mjs") or path.startswith("functions/tests/") or path in ("functions/build.mjs","functions/verify-bundle.mjs"):
            continue
        for f in functions_in_file("typescript",Path(path).read_text(),path,str(Path.cwd())):
            record = coverage.get(path.removeprefix("functions/"))
            row = score_function(f, record)
            counts = (record.branches if row["coverage_kind"] == "branch" else record) if record is not None else {}
            row["population"] = [[line, counts[line][1]] for line in sorted(counts)
                                 if f.start_line <= line <= f.end_line] if row["total"] is not None else None
            rows.append(row)
    return rows


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out",type=Path)
    args=parser.parse_args()
    rows=compare_rows(read_rows(args.out/"js-unit.lcov"),read_rows(args.out/"js-combined.lcov"))
    result=dict(schema="session-search-js-pg-comparison-v1",
                source_sha=subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
                method="Matching coverage kind, total and per-line point counts are necessary but not proof of identical V8 branch identities or causation.",
                rows=rows)
    (args.out/"js-comparison.json").write_text(json.dumps(result,indent=2,allow_nan=False)+"\n")
    print(json.dumps(dict(units=len(rows),denominator_changed=sum(r["comparison"]=="DENOMINATOR_CHANGED" for r in rows),
                          population_changed=sum(r["comparison"]=="POPULATION_CHANGED" for r in rows),
                          improved=sum(r["delta"] is not None and r["delta"]<0 for r in rows),
                          unknown=sum(r["comparison"]=="UNKNOWN" for r in rows))))


if __name__=="__main__":
    main()
