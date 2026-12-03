"""Aggregate-only representation cost on a local accepted distinct-text sample.

Run against a separately checked-out current Session Search implementation:
PYTHONPATH=/path/to/current-main python sample_cost.py CORPUS MODEL
No inference, no source text or keys in output.
"""
from collections import Counter
import json
from pathlib import Path
import signal
import sys
import time

from session_search.corpus_store import CorpusPaths
from session_search.semantic_generation import capture_generation
from session_search.local_user2 import verify_model
from boundary_probe import ARMS, representation, reassemble, require


def estimate(texts, tok):
    prefix = tok("search_document:", add_special_tokens=False)["input_ids"]
    require(len(prefix) == 5, "PREFIX_LENGTH")
    lengths = []
    bins = Counter()
    baseline_tokens = 0
    stats = {f"{cap}_{overlap}": Counter() for cap, overlap in ARMS}
    unique = {key: set() for key in stats}
    baseline_unique = set()
    for off in range(0, len(texts), 32):
        prefixed = ["search_document: " + t for t in texts[off:off+32]]
        full = tok(prefixed, truncation=False, verbose=False)["input_ids"]
        heads = tok(prefixed, truncation=True, max_length=512)["input_ids"]
        for ids, head in zip(full, heads, strict=True):
            require(ids[:len(prefix)+1] == [tok.cls_token_id,*prefix]
                    and ids[-1] == tok.sep_token_id, "TOKENIZER_PREFIX")
            require(head == (ids if len(ids)<=512 else ids[:511]+[ids[-1]]), "HEAD_PARITY")
            lengths.append(len(ids))
            bins[next((f"le_{n}" for n in (256,512,1024,2048,4096,8192) if len(ids)<=n),"gt_8192")]+=1
            baseline_tokens += len(head)
            baseline_unique.add(tuple(head))
            body = ids[len(prefix)+1:-1]
            for cap,overlap in ARMS:
                key = f"{cap}_{overlap}"
                rows = representation(body,prefix,tok.cls_token_id,tok.sep_token_id,cap,overlap)
                require(reassemble(rows,len(body),len(prefix)+1)==body, "REASSEMBLY")
                require(all(len(w)<=cap for _,_,w in rows), "CAP")
                stats[key]["logical_vectors"] += len(rows)
                stats[key]["logical_input_tokens"] += sum(len(w) for _,_,w in rows)
                stats[key]["multi_window_sources"] += int(len(rows)>1)
                unique[key].update(tuple(w) for _,_,w in rows)
    arms = {}
    for key,s in stats.items():
        arms[key] = {**s, "unique_vectors":len(unique[key]),
                     "unique_input_tokens":sum(map(len,unique[key]))}
    lengths.sort()
    return {"sample_size":len(texts),"length_bins":dict(bins),"full_tokens":sum(lengths),
            "length_p50":lengths[(len(lengths)-1)*50//100],
            "length_p90":lengths[(len(lengths)-1)*90//100],
            "length_p95":lengths[(len(lengths)-1)*95//100],
            "length_p99":lengths[(len(lengths)-1)*99//100],
            "length_max":lengths[-1],
            "baseline_512":{"logical_vectors":len(texts),"logical_input_tokens":baseline_tokens,
                            "unique_vectors":len(baseline_unique),
                            "unique_input_tokens":sum(map(len,baseline_unique))},
            "arms":arms,"all_source_token_streams_reassembled":True}


def run(root,model):
    import transformers
    import tokenizers
    require((transformers.__version__,tokenizers.__version__)==("4.57.1","0.22.1"),"RUNTIME")
    verify_model(model)
    paths = CorpusPaths.from_root(root)
    require(paths.db.is_file() and paths.accepted_ledger.is_dir()
            and not paths.mutation_lock.exists(),"PREFLIGHT")
    before = paths.db.stat()
    start = time.monotonic()
    plan = capture_generation(root)
    require(len(plan.keys)>=1024 and plan.keys==tuple(sorted(plan.keys)),"SAMPLE_ROSTER")
    distinct,occurrences = len(plan.keys),plan.occurrences
    texts = plan.texts[:1024]
    del plan
    capture_s = time.monotonic()-start
    tok = transformers.AutoTokenizer.from_pretrained(str(model),local_files_only=True,
                                                       trust_remote_code=False)
    start = time.monotonic()
    result = estimate(texts,tok)
    after = paths.db.stat()
    return {**result,"status":"MEASURED","population_distinct":distinct,
            "population_occurrences":occurrences,"selection":"first 1024 canonical SHA-sorted distinct texts",
            "source_stat_unchanged":(before.st_size,before.st_mtime_ns,before.st_ino)
            ==(after.st_size,after.st_mtime_ns,after.st_ino),
            "lock_released":not paths.mutation_lock.exists(),"capture_wall_s":round(capture_s,3),
            "tokenization_and_counting_wall_s":round(time.monotonic()-start,3),
            "inference_calls":0,"scope":"local aggregate-only cost estimate, not retrieval quality"}


if __name__ == "__main__":
    def expire(*args):
        raise TimeoutError("SAMPLE_BUDGET")
    signal.signal(signal.SIGALRM,expire)
    signal.alarm(120)
    try:
        print(json.dumps(run(Path(sys.argv[1]),Path(sys.argv[2])),sort_keys=True,indent=2))
    finally:
        signal.alarm(0)
