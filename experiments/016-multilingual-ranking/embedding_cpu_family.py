"""Matched local CPU embedding research; fixed model recipes."""
import gzip
import json
import math
from pathlib import Path
import sys
import time
from urllib.request import Request, build_opener, ProxyHandler
from cloud_embedding_quality import source, validate_vectors, wire, sha, NoRedirect
from nemotron_cpu import analyze, HOST

PROFILES = {
    "qwen4": {
        "url": "https://huggingface.co/Qwen/Qwen3-Embedding-4B-GGUF/resolve/f4602530db1d980e16da9d7d3a70294cf5c190be/Qwen3-Embedding-4B-Q8_0.gguf",
        "size": 4279660224,
        "sha": "b60ae5ce2dd6a0b77f82cadf21def1f310a3e10cde380ad0081b07a9d416949d",
        "dim": 2560,
        "query_prefix": "Instruct: Given a question, retrieve source records that answer the question\nQuery: "
    },
    "qwen8": {
        "url": "https://huggingface.co/Qwen/Qwen3-Embedding-8B-GGUF/resolve/69d0e58a13e463cd99a9b83e3f5fee7c10265fab/Qwen3-Embedding-8B-Q8_0.gguf",
        "size": 8047105824,
        "sha": "d20ddc71e8a5c4344f2343481e242233a997dc5eaff442427a945836c97b4deb",
        "dim": 4096,
        "query_prefix": "Instruct: Given a question, retrieve source records that answer the question\nQuery: "
    },
    "harrier06": {
        "url": "https://huggingface.co/SuperPauly/harrier-oss-v1-0.6b-gguf/resolve/5283b8a315ebee0cdc65c04fd7646b3fce8e7c80/harrier-oss-v1-0.6B-Q8_0.gguf",
        "size": 639447872,
        "sha": "f97092bd73f6814b8b1170ca855071bc468b5fa2cf61a6de7e1d2c4a8a6a50b0",
        "dim": 1024,
        "query_prefix": "Instruct: Given a question, retrieve source records that answer the question\nQuery: "
    }
}

def profile(name):
    if name not in PROFILES:
        raise ValueError("unknown model")
    return PROFILES[name]

def batches(name):
    p=profile(name)
    d=source()
    for prefix, rows in (("",d["docs"][:18]),("",d["docs"][18:]),(p["query_prefix"],d["queries"])):
        yield dict(model=name,input=[prefix+r["text"] for r in rows],encoding_format="float")

def admit(name,response,n):
    if response.get("model")!=name or response.get("error"):
        raise ValueError("model")
    rows=response.get("data")
    if not isinstance(rows,list) or len(rows)!=n:
        raise ValueError("count")
    if any(not isinstance(r,dict) or type(r.get("index")) is not int for r in rows):
        raise ValueError("index")
    if sorted(r["index"] for r in rows)!=list(range(n)):
        raise ValueError("roster")
    vectors=validate_vectors([r.get("embedding") for r in sorted(rows,key=lambda x:x["index"])],n,profile(name)["dim"])
    if any(abs(math.hypot(*v)-1.0)>0.001 for v in vectors):
        raise ValueError("normalization")
    return vectors

def replay(name,root):
    vectors=[]
    for i,body in enumerate(batches(name)):
        if (root/f"{i}.request.json").read_bytes()!=wire(body):
            raise ValueError("request drift")
        raw=gzip.decompress((root/f"{i}.response.json.gz").read_bytes())
        vectors.extend(admit(name,json.loads(raw),len(body["input"])))
    return analyze(vectors)

def run(name,root):
    receipts=[]
    opener=build_opener(ProxyHandler({}),NoRedirect())
    for i,body in enumerate(batches(name)):
        payload=wire(body)
        with (root/f"{i}.request.json").open("xb") as f:f.write(payload)
        req=Request(HOST,data=payload,headers={"Content-Type":"application/json"})
        start=time.monotonic_ns()
        with opener.open(req,timeout=600) as response:
            raw=response.read(8*1024*1024+1)
            if response.status!=200 or len(raw)>8*1024*1024:raise ValueError("transport")
        elapsed=time.monotonic_ns()-start
        with (root/f"{i}.response.json.gz").open("xb") as f:f.write(gzip.compress(raw,mtime=0))
        admit(name,json.loads(raw),len(body["input"]))
        receipts.append(dict(count=len(body["input"]),request_sha=sha(payload),response_sha=sha(raw),latency_ns=elapsed))
    (root/"summary.json").write_bytes(wire(replay(name,root)))
    (root/"requests.json").write_bytes(wire(receipts))

if __name__=="__main__":
    if len(sys.argv)!=3:raise SystemExit("profile|run|verify MODEL")
    mode,name=sys.argv[1:]
    p=profile(name)
    root=Path.cwd()/"cpu-receipt"
    if mode=="profile":print(json.dumps(p))
    elif mode=="run":run(name,root)
    elif mode=="verify":print(wire(replay(name,root)).decode())
    else:raise SystemExit("profile|run|verify MODEL")
