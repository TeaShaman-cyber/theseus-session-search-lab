"""Reuse measured CRAP coverage, only for identical source trees."""
import argparse
import configparser
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import xml.etree.ElementTree as ET


def validate_path(path):
    p = PurePosixPath(path)
    if not path or p.is_absolute() or ".." in p.parts or p.as_posix() != path or re.search(r'[,\s*?"\\]', path):
        raise ValueError("ambiguous coverage path")


def lcov_paths(data):
    return [line[3:] for line in data.splitlines() if line.startswith("SF:")]


def normalize_js(data, tracked):
    records, paths, seen = [], set(), set()
    for record in data.split("end_of_record\n"):
        if not record.strip():
            continue
        names = lcov_paths(record)
        if len(names) != 1:
            raise ValueError("invalid LCOV record")
        name = names[0]
        validate_path(name)
        path = "functions/" + name
        if path not in tracked or path in seen or not path.endswith(".mjs"):
            raise ValueError("JS coverage inventory mismatch")
        seen.add(path)
        if name.startswith("tests/"):
            continue
        paths.add(path)
        records.append(record.replace("SF:" + name + "\n", "SF:" + path + "\n") + "end_of_record\n")
    if not paths:
        raise ValueError("empty JS coverage")
    return "".join(records), paths


def coverage_scope(tracked, py, xml, js):
    for path in tracked:
        validate_path(path)
    if not py or not js or len(set(py)) != len(py) or len(set(xml)) != len(xml) or set(py) != set(xml):
        raise ValueError("Python coverage inventory mismatch")
    measured = set(py) | js
    if not measured <= tracked:
        raise ValueError("untracked coverage file")
    return ",".join(sorted(tracked - measured))


def verify_revision(actual, expected, measured_tree, scan_tree):
    if actual != expected or measured_tree != scan_tree:
        raise ValueError("coverage source identity mismatch")


def validate_sha(value):
    if re.fullmatch(r"[0-9a-f]{40}", value) is None:
        raise ValueError("expected full Git SHA")
    return value


def current_sha():
    return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()


def measured_tree(sha):
    return subprocess.check_output(
        ["git", "rev-parse", "--verify", "--end-of-options", validate_sha(sha) + "^{tree}"],
        text=True,
    ).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--expected-sha", required=True)
    parser.add_argument("--export", action="store_true")
    args = parser.parse_args()
    out = args.evidence
    report = json.loads((out / "crap.json").read_text())
    tracked = set(subprocess.check_output(["git", "ls-files", "-z"], text=True).rstrip("\0").split("\0"))
    py = lcov_paths((out / "python.lcov").read_text())
    normalized, js = normalize_js((out / "js.lcov").read_text(), tracked)
    if args.export:
        sha = current_sha()
        verify_revision(report["source_sha"], sha, sha, args.expected_sha)
        coverage_scope(tracked, py, py, js)
        config = configparser.ConfigParser(interpolation=None)
        config.read(out / "coverage.ini")
        config.set("run", "source", ".")
        rc = out / "coverage-xml.ini"
        with rc.open("w") as stream:
            config.write(stream)
        subprocess.run([sys.executable, "-m", "coverage", "xml", "--rcfile", str(rc),
                        "-o", str(out / "python.xml"), *py], check=True)
        (out / "sonar-js.lcov").write_text(normalized)
    else:
        verify_revision(report["source_sha"], args.expected_sha,
                        measured_tree(args.expected_sha), measured_tree(current_sha()))
        if (out / "sonar-js.lcov").read_text() != normalized:
            raise ValueError("normalized JS coverage mismatch")
    xml = [row.attrib["filename"] for row in ET.parse(out / "python.xml").findall(".//class")]
    exclusions = coverage_scope(tracked, py, xml, js)
    if not args.export:
        print(exclusions)


if __name__ == "__main__":
    main()
