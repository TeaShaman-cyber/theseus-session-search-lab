"""Reassemble every public source token stream and check stored vector rosters."""
import json
from pathlib import Path
import sys
from collections import Counter, defaultdict

import numpy as np
from transformers import AutoTokenizer

import windows_probe as w
from rumba_probe import accumulate, bm25, plain


def run(root, model):
    rows, docs, _, _, _, sample = w.cohort(root)
    tok = AutoTokenizer.from_pretrained(str(model), local_files_only=True, trust_remote_code=False)
    full, _, windows = w.token_roster(tok, docs)
    prefix = tok("search_document:", add_special_tokens=False)["input_ids"]
    reconstructed = ends_tokens = ends_count = 0
    actual_counts = {}
    for i, (orig, ws) in enumerate(zip(full, windows, strict=True)):
        body = orig[len(prefix)+1:-1]
        parts = [x[len(prefix)+1:-1] for x in ws]
        restored = parts[0][:]
        for part in parts[1:]:
            w.require(restored[-64:] == part[:64], "OVERLAP")
            restored.extend(part[64:])
        w.require(restored == body, "REASSEMBLY")
        reconstructed += len(body)
        selected = [ws[0]] if len(ws) == 1 else [ws[0], ws[-1]]
        ends_tokens += sum(map(len, selected))
        ends_count += len(selected)
        actual_counts[i] = len(ws)
    seen = set()
    for shard in range(w.SHARDS):
        with np.load(root/f"shard-{shard}.npz", allow_pickle=False) as data:
            for i, n in zip(data["indices"], data["counts"], strict=True):
                w.require(int(i) not in seen and actual_counts[int(i)] == int(n), "WINDOW_ROSTER")
                seen.add(int(i))
            w.require(len(data["extra"]) == sum(int(n)-1 for n in data["counts"]), "EXTRA_ROSTER")
    w.require(seen == set(actual_counts), "DOCUMENT_ROSTER")
    result = json.loads((root/"result.json").read_text())
    w.require(result["subset_sha"] == sample, "SUBSET")
    w.require(sum(actual_counts.values()) == sum(x["window_count"] for x in result["observations"]), "TOTAL_WINDOWS")
    w.require(reconstructed == sum(x["body_tokens"] for x in result["observations"]), "TOTAL_TOKENS")
    for groups in result["metrics"].values():
        for k, m in groups["all"].items():
            w.require(m["queries"] == 23 and m["required"] == 38
                      and m["sessions"] == 23*int(k) and 0 <= m["complete"] <= 23
                      and 0 <= m["hits"] <= 38, "METRIC_COUNTS")
    for counts in result["paired"].values():
        for prefix_name in ("hits_", "complete_"):
            w.require(sum(v for k, v in counts.items() if k.startswith(prefix_name)) == 23, "PAIRED_COUNTS")
    # Post-hoc literal lexical reference, not a frozen morphology experiment.
    totals = defaultdict(lambda: defaultdict(lambda: defaultdict(Counter)))
    for ds, qs in rows:
        for q in qs:
            for lang in w.LANGS:
                rank = bm25(ds[lang], q[lang], q["valid"])
                accumulate(totals, rank, q, ds["ru"], lang+"_literal")
    return {"status": "PASS", "independently_reassembled_body_tokens": reconstructed,
            "documents": len(docs), "max_windows": max(actual_counts.values()),
            "full_windows": sum(actual_counts.values()), "head_tail_vector_count": ends_count,
            "head_tail_input_tokens": ends_tokens, "head_tail_inference_time": "NOT_MEASURED_SEPARATELY",
            "metric_arm_count": len(result["metrics"]), "paired_comparison_count": len(result["paired"]),
            "source_group_roster_verified": True, "public_corpus_only": True,
            "posthoc_literal_reference": plain(totals)}


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1]), Path(sys.argv[2])), sort_keys=True))
