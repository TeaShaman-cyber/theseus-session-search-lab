"""Reproduce the deterministic #359 scalar encoding study on CI PostgreSQL.

Only synthetic finite binary64 values; the enclosing harness owns execution.
Exact numeric bits are the required postcondition, lexical equality is measured.
"""

import collections
import json
import math
import random
import struct
import sys


def sample():
    rng = random.Random(359)
    rows = []
    while len(rows) < 4096:
        value = struct.unpack(">d", rng.getrandbits(64).to_bytes(8, "big"))[0]
        if math.isfinite(value):
            rows.append(("binary64", value))
    rows.extend(
        ("epoch", rng.randrange(0, 2000000000) + rng.random()) for _ in range(2048)
    )
    rows.extend(("power10", 10.0**i) for i in range(-20, 21))
    rows.extend(
        ("fixed", value)
        for value in (0.0, -0.0, 1.0, -5.0, 1.25, 0.1, 5e-324, 1.7976931348623157e308)
    )
    return rows


def compare(expected, observed):
    groups = collections.defaultdict(collections.Counter)
    for index, ((category, value), (observed_index, encoded, bits)) in enumerate(
        zip(expected, observed, strict=True)
    ):
        if observed_index != index or bits != struct.pack(">d", value).hex():
            raise ValueError("ENCODING_REFERENCE_BIT_MISMATCH")
        native = json.dumps(value, separators=(",", ":"), allow_nan=False)
        normalized = (
            encoded if "." in encoded or "e" in encoded.lower() else encoded + ".0"
        )
        counts = groups[category]
        counts["total"] += 1
        counts["bit_exact"] += 1
        counts["native_json_exact"] += int(native == encoded)
        counts["suffix_normalized_exact"] += int(native == normalized)
    total = collections.Counter()
    for counts in groups.values():
        total.update(counts)
    return {
        "scope": "deterministic_synthetic_scalar_sample",
        "seed": 359,
        "total": dict(total),
        "groups": {name: dict(counts) for name, counts in groups.items()},
    }


def main():
    rows = sample()
    if sys.argv[1:] == ["sql"]:
        print("SET extra_float_digits=3;")
        print("CREATE TEMP TABLE qa_numbers(id integer, value double precision);")
        print("COPY qa_numbers FROM STDIN;")
        for index, (_, value) in enumerate(rows):
            print(f"{index}\t{value!r}")
        print("\\.")
        print(
            "SELECT json_build_array(id,to_json(value)::text,encode(float8send(value),'hex')) "
            "FROM qa_numbers ORDER BY id;"
        )
    elif sys.argv[1:] == ["verify"]:
        print(
            json.dumps(
                compare(rows, (json.loads(line) for line in sys.stdin if line.strip())),
                sort_keys=True,
            )
        )
    else:
        raise SystemExit("EXPECTED_SQL_OR_VERIFY")


if __name__ == "__main__":
    main()
