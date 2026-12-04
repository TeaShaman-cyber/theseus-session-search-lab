"""Compare retained matrix lifetimes using the frozen synthetic fixture, offline."""

import json
from pathlib import Path
import runpy
import weakref

import numpy as np

from bounded_verify import verify_readback

d = runpy.run_path(str(Path(__file__).with_name("probe.py")))


class Matrix(list):
    pass


class RecordedReader:
    def __init__(self, data, offsets, hits, found):
        self.data = data
        self.offsets = offsets
        self.by_id = dict(
            zip((h["id"] for h in hits), zip(hits, found, strict=True), strict=True)
        )
        self.references = []
        self.peak = 0

    def read(self, ids):
        rows = []
        for key in ids:
            hit, i = self.by_id[key]
            matrix = Matrix(self.data[self.offsets[i] : self.offsets[i + 1]].tolist())
            self.references.append((weakref.ref(matrix), len(matrix)))
            rows.append({**hit, "vector": matrix})
        self.peak = max(self.peak, self.retained())
        return rows

    def retained(self):
        return sum(n for ref, n in self.references if ref() is not None)

    def transport(self, method, path, body):
        assert method == "POST"
        return self.read(body["ids"])


def run():
    counts, offsets, data, keys, queries = d["fixture"]()
    cases = []
    for name, query in zip(("random", "long_source_stress"), queries, strict=True):
        scores, maxima = d["reference"](data, offsets, query)
        for k in (5, 20, 50):
            found = sorted(range(len(keys)), key=lambda i: (-maxima[i], keys[i]))[:k]
            hits = [
                {
                    "id": d["uid"](keys[i]),
                    "score": float(maxima[i]),
                    "payload": {"source_sha": keys[i], "windows": counts[i]},
                }
                for i in found
            ]
            old = RecordedReader(data, offsets, hits, found)
            full, _ = d["fetch"](old.transport, hits, found, counts)
            old_error = d["verify_vectors"](
                full, found, True, data, offsets, scores, maxima
            )
            old_peak = old.peak
            assert old.retained() == sum(counts[i] for i in found)
            del full
            assert old.retained() == 0
            new = RecordedReader(data, offsets, hits, found)

            def verify(hit, position, matrix):
                i = found[position]
                error = d["verify_vectors"](
                    [{**hit, "vector": matrix}],
                    [i],
                    True,
                    data,
                    offsets,
                    scores,
                    maxima,
                )
                actual = max(
                    float(
                        np.dot(
                            np.asarray(v, dtype=np.float64), query.astype(np.float64)
                        )
                    )
                    for v in matrix
                )
                return max(error, abs(actual - hit["score"]))

            result = verify_readback(new.read, hits, [counts[i] for i in found], verify)
            assert result["verified_documents"] == k
            assert result["verified_windows"] == sum(counts[i] for i in found)
            assert new.peak == result["peak_batch_windows"] <= 256
            assert new.retained() == 0
            assert old_error <= 1e-5 and result["max_error"] <= 1e-5
            cases.append(
                {
                    "query": name,
                    "k": k,
                    "old_peak_retained_windows": old_peak,
                    "new_peak_retained_windows": new.peak,
                    **result,
                }
            )
    return {
        "status": "PASS",
        "scope": "offline synthetic fixture only; no service calls",
        "source_texts": len(counts),
        "fixture_windows": len(data),
        "cases": cases,
    }


if __name__ == "__main__":
    print(json.dumps(run(), sort_keys=True, indent=2))
