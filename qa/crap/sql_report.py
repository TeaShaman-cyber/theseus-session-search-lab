"""Advisory procedural CRAP; not a measure of relational SQL complexity."""
import argparse
import csv
import json
from pathlib import Path
import subprocess

from pglast import parse_plpgsql, parse_sql, split
from pglast.ast import CreateFunctionStmt
from crapper.crap import crap_score


DECISIONS = {
    "PLpgSQL_stmt_if", "PLpgSQL_if_elsif", "PLpgSQL_case_when",
    "PLpgSQL_stmt_loop", "PLpgSQL_stmt_while", "PLpgSQL_stmt_fori",
    "PLpgSQL_stmt_fors", "PLpgSQL_stmt_forc", "PLpgSQL_stmt_dynfors",
    "PLpgSQL_stmt_foreach_a", "PLpgSQL_exception",
}
SUPPORTED = {
    "PLpgSQL_stmt_block", "PLpgSQL_stmt_return", "PLpgSQL_stmt_raise",
    "PLpgSQL_stmt_assign", "PLpgSQL_stmt_execsql", "PLpgSQL_stmt_exit",
    "PLpgSQL_stmt_case",
} | DECISIONS


def decisions(node):
    if isinstance(node, list):
        return sum(decisions(item) for item in node)
    if not isinstance(node, dict):
        return 0
    count = 0
    for key, value in node.items():
        if key.startswith("PLpgSQL_stmt_") and key not in SUPPORTED:
            raise ValueError(f"uncalibrated procedural AST node: {key}")
        count += key in DECISIONS
        count += key == "PLpgSQL_stmt_exit" and bool(value.get("cond"))
        count += decisions(value)
    return count


def procedural_complexity(source):
    return 1 + decisions(parse_plpgsql(source))


def source_inventory():
    routines = {}
    for path in sorted(Path("sql/neon").glob("*.sql")):
        for statement in split(path.read_text()):
            node = parse_sql(statement)[0].stmt
            if not isinstance(node, CreateFunctionStmt):
                continue
            name = ".".join(part.sval for part in node.funcname)
            language = next(o.arg.sval for o in node.options if o.defname == "language")
            if name in routines and not node.replace:
                raise ValueError(f"overload requires signature attribution: {name}")
            try:
                cc = procedural_complexity(statement) if language == "plpgsql" else None
            except ValueError:
                cc = None
            routines[name] = (str(path), language, cc)
    return routines


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    inventory = source_inventory()
    rows = []
    seen = set()
    with (args.out / "postgres-coverage.csv").open() as stream:
        for record in csv.DictReader(stream):
            name = record["function"].split("(", 1)[0]
            if name in seen or name not in inventory:
                raise ValueError(f"ambiguous live function: {name}")
            seen.add(name)
            path, language, cc = inventory[name]
            if language != record["language"]:
                raise ValueError(f"language mismatch: {name}")
            branch = float(record["branch_coverage"]) if record["branch_coverage"] else None
            statements = float(record["statement_coverage"]) if record["statement_coverage"] else None
            for fraction in (branch, statements):
                if fraction is not None and not 0 <= fraction <= 1:
                    raise ValueError(f"invalid coverage: {name}")
            score = crap_score(cc, branch * 100) if cc is not None and branch is not None else None
            rows.append(dict(function=record["function"], path=path, language=language,
                             procedural_cc=cc, statement_coverage=statements,
                             branch_coverage=branch, procedural_crap=round(score,4) if score is not None else None))
    if seen != inventory.keys():
        raise ValueError("source/live function inventory mismatch")
    rows.sort(key=lambda r: (r["procedural_crap"] is None, -(r["procedural_crap"] or 0), r["function"]))
    result = dict(schema="session-search-procedural-crap-v1",
                  source_sha=subprocess.check_output(["git","rev-parse","HEAD"], text=True).strip(),
                  method="procedural AST decisions only; excludes embedded SQL/boolean expressions; branch coverage from plpgsql_check; unprofiled and SQL-language functions are UNKNOWN",
                  rows=rows)
    (args.out / "postgres-crap.json").write_text(json.dumps(result,indent=2,allow_nan=False)+"\n")
    print(f"POSTGRES_CRAP units={len(rows)} scored={sum(r['procedural_crap'] is not None for r in rows)}")


if __name__ == "__main__":
    main()
