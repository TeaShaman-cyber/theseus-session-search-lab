"""Bounded research-only Nemotron 8B comparison on frozen synthetic fixture."""
import gzip
import json
from pathlib import Path
import sys
import time
from cloud_embedding_quality import (
    api, source, input_roster, validate_vectors, score, aggregate, wire, sha,
)

MODEL = "nvidia/nemotron-3.5-embed-8b:free"
DIM = 4096
HOST = "https://openrouter.int.exe.xyz"

def request_body(kind, texts):
    modes = {"doc": "passage", "query": "query"}
    if kind not in modes or not 1 <= len(texts) <= 18:
        raise ValueError("batch")
    if any(not isinstance(x, str) or not x for x in texts):
        raise ValueError("input")
    return dict(model=MODEL, input=texts, input_type=modes[kind],
                encoding_format="float",
                provider=dict(allow_fallbacks=False, max_price=dict(prompt=0, completion=0, request=0)))

def admit(response, n):
    if response.get("model") != MODEL or response.get("error"):
        raise ValueError("model or error")
    rows = response.get("data")
    if not isinstance(rows, list) or len(rows) != n:
        raise ValueError("count")
    if any(not isinstance(r, dict) or type(r.get("index")) is not int for r in rows):
        raise ValueError("index")
    if sorted(r["index"] for r in rows) != list(range(n)):
        raise ValueError("index roster")
    usage = response.get("usage")
    if not isinstance(usage, dict):
        raise ValueError("usage")
    for key in ("prompt_tokens", "total_tokens"):
        if type(usage.get(key)) is not int or usage[key] < 0:
            raise ValueError("tokens")
    if "cost" in usage and (type(usage["cost"]) not in (int, float) or usage["cost"] != 0):
        raise ValueError("cost")
    return validate_vectors([r.get("embedding") for r in sorted(rows,key=lambda x:x["index"])], n, DIM)

def batches():
    roster = input_roster(source())
    for kind in ("doc", "query"):
        subset = [r["text"] for r in roster if r["kind"] == kind]
        for offset in range(0,len(subset),18):
            yield request_body(kind, subset[offset:offset+18])

def report(vectors):
    d = source()
    rows = score(d, vectors)
    docs = {x["id"]:x["text"] for x in d["docs"]}
    out = {}
    for lang in ("all","ru","en"):
        selected = [dict(r,orders={"dense":r["dense"]}) for r in rows
                    if r["lang"] in ("ru","en") and (lang=="all" or r["lang"]==lang)]
        out[lang] = {str(k):aggregate(selected,docs,"dense",k) for k in (3,5,8)}
    return dict(metrics=out,rows=[{k:v for k,v in r.items() if k!="scores"} for r in rows])

def replay(root):
    vectors = []
    for i, body in enumerate(batches()):
        request = (root/f"{i}.request.json").read_bytes()
        if request != wire(body):
            raise ValueError("request drift")
        raw = gzip.decompress((root/f"{i}.response.json.gz").read_bytes())
        vectors.extend(admit(json.loads(raw),len(body["input"])))
    return report(vectors)

def run(root):
    catalog,_=api(HOST,"/api/v1/embeddings/models")
    matches=[m for m in catalog["data"] if m["id"]==MODEL]
    if len(matches)!=1 or any(float(v)!=0 for v in matches[0]["pricing"].values()):
        raise ValueError("price")
    before,_=api(HOST,"/api/v1/key")
    root.mkdir(mode=0o700)
    receipts=[]
    for i,body in enumerate(batches()):
        (root/f"{i}.request.json").write_bytes(wire(body))
        raw=root/f"{i}.raw"
        response,ns=api(HOST,"/api/v1/embeddings",body,raw_path=raw)
        admit(response,len(body["input"]))
        data=raw.read_bytes()
        (root/f"{i}.response.json.gz").write_bytes(gzip.compress(data,mtime=0))
        raw.unlink()
        receipts.append(dict(request_sha=sha(wire(body)),response_sha=sha(data),
                             latency_ns=ns,usage=response["usage"]))
    after,_=api(HOST,"/api/v1/key")
    (root/"usage.json").write_bytes(wire(dict(
        price=matches[0]["pricing"], before=before["data"]["usage_daily"],
        after=after["data"]["usage_daily"], receipts=receipts)))
    (root/"summary.json").write_bytes(wire(replay(root)))

if __name__=="__main__":
    if len(sys.argv)!=3:raise SystemExit("run|verify ROOT")
    root=Path(sys.argv[2])
    if sys.argv[1]=="run":run(root)
    elif sys.argv[1]=="verify":print(wire(replay(root)).decode())
    else:raise SystemExit("run|verify ROOT")
