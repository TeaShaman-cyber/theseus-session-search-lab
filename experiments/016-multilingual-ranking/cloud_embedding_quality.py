"""Frozen synthetic embedding quality comparison, no production data."""
import gzip
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
import time
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError

from ranking_probe import fusion, rank, aggregate

HERE=Path(__file__).resolve().parent
SOURCE_SHA="4cb0022b929d35ec13ae0dd6c86d66c7e7fe850270332b2205ee78d257739f77"
MODELS={"e5-small":384,"bge-m3":1024,"qwen3-0.6b":1024}
CF_MODELS={"bge-m3":"@cf/baai/bge-m3","qwen3-0.6b":"@cf/qwen/qwen3-embedding-0.6b"}
E5="intfloat/multilingual-e5-small"
COLLECTION="theseus-research-390-embedding-20261201"
CF="https://cloudflare.int.exe.xyz/client/v4"
QD="https://qdrant.int.exe.xyz"
INSTRUCTION="Given a question, retrieve source records that answer the question"

def wire(x):
    return json.dumps(x,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def source():
    raw=(HERE/"result/receipt.json").read_bytes()
    if sha(raw)!=SOURCE_SHA:raise ValueError("source digest")
    return json.loads(raw)

def input_roster(d):
    return [dict(kind=k,id=r["id"],text=r["text"]) for k,key in (("doc","docs"),("query","queries")) for r in d[key]]

def validate_vectors(vectors,n,dim):
    if not isinstance(vectors,list) or len(vectors)!=n:
        raise ValueError("vector count")
    for v in vectors:
        if (not isinstance(v,list) or len(v)!=dim or
            any(type(x) not in (int,float) or not math.isfinite(x) for x in v) or
            not math.fsum(x*x for x in v)>0):
            raise ValueError("vector shape or value")
    return vectors

def cosine(a,b):
    if len(a)!=len(b) or not a:raise ValueError("dimension")
    x=math.fsum(t*t for t in a);y=math.fsum(t*t for t in b)
    if x<=0 or y<=0:raise ValueError("zero norm")
    return math.fsum(i*j for i,j in zip(a,b,strict=True))/math.sqrt(x*y)

def score(d,vectors):
    docs=d["docs"];queries=d["queries"]
    n=len(docs)
    if len(vectors)!=n+len(queries):raise ValueError("vector roster")
    out=[]
    for q,r,v in zip(queries,d["results"],vectors[n:],strict=True):
        if q["id"]!=r["query"]:raise ValueError("query roster")
        scores=[cosine(v,x) for x in vectors[:n]]
        dense=rank([x["id"] for x in docs],scores)[:8]
        out.append(dict(query=q["id"],gold=q["gold"],lang=q["lang"],dense=dense,
                        hybrid=fusion(r["orders"]["recall"],dense,8),
                        scores=dict(zip((x["id"] for x in docs),scores))))
    return out

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

def api(host,path,body=None,method=None,raw_path=None):
    data=None if body is None else wire(body)
    req=Request(host+path,data=data,method=method,headers={"Content-Type":"application/json"})
    start=time.monotonic_ns()
    try:
        with build_opener(NoRedirect()).open(req,timeout=45) as r:
            raw=r.read(8*1024*1024+1)
            if raw_path:
                with raw_path.open("xb") as f:f.write(raw)
            if r.status!=200 or len(raw)>8*1024*1024:raise ValueError("transport")
    except HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}") from None
    return json.loads(raw),time.monotonic_ns()-start

def cf_account():
    x,_=api(CF,"/accounts")
    if x.get("success") is not True or len(x["result"])!=1:raise ValueError("account")
    return x["result"][0]["id"]

def cf_usage(a):
    day=time.strftime("%Y-%m-%d",time.gmtime())
    q="query($a:string,$d:Date){viewer{accounts(filter:{accountTag:$a}){aiInferenceAdaptiveGroups(limit:100,filter:{date_geq:$d}){count sum{totalNeurons totalInputTokens totalOutputTokens}}}}}"
    x,_=api(CF,"/graphql",dict(query=q,variables=dict(a=a,d=day)))
    if x.get("errors"):raise ValueError("analytics")
    groups=x["data"]["viewer"]["accounts"][0]["aiInferenceAdaptiveGroups"]
    if not groups:raise ValueError("quota not observed")
    return dict(day=day,neurons=math.fsum(g["sum"]["totalNeurons"] for g in groups),calls=sum(g["count"] for g in groups))

def cf_run(model,roster,dest):
    a=cf_account()
    sub,_=api(CF,"/accounts/"+a+"/subscriptions")
    if sub.get("success") is not True or sub["result"]!=[]:raise ValueError("subscription")
    before=cf_usage(a)
    if before["neurons"]>5000:raise ValueError("quota guard")
    batches=[]
    for kind in ("doc","query"):
        subset=[r["text"] for r in roster if r["kind"]==kind]
        for offset in range(0,len(subset),18):
            chunk=subset[offset:offset+18]
            if model=="bge-m3":body=dict(text=chunk,truncate_inputs=False)
            elif kind=="doc":body=dict(documents=chunk)
            else:body=dict(queries=chunk,instruction=INSTRUCTION)
            batches.append((chunk,body))
    if sum(len(wire(b)) for _,b in batches)>16000:raise ValueError("budget")
    vectors=[];receipts=[]
    for i,(chunk,body) in enumerate(batches):
        raw=dest/f"{model}-{i}.raw"
        with (dest/f"{model}-{i}.pending").open("xb") as f:f.write(sha(wire(body)).encode())
        x,ns=api(CF,"/accounts/"+a+"/ai/run/"+CF_MODELS[model],body,raw_path=raw)
        if x.get("success") is not True or x.get("errors"):raise ValueError("inference")
        r=x["result"]
        if r["shape"]!=[len(chunk),MODELS[model]]:raise ValueError("provider shape")
        vectors.extend(validate_vectors(r["data"],len(chunk),MODELS[model]))
        receipts.append(dict(request_sha=sha(wire(body)),response_sha=sha(raw.read_bytes()),latency_ns=ns,n=len(chunk)))
        (dest/f"{model}-{i}.pending").unlink()
    return dict(model=model,provider_model=CF_MODELS[model],vectors=vectors,requests=receipts,usage_before=before,usage_after=cf_usage(a))

def qd_call(path,body=None,method=None,raw_path=None):
    x,ns=api(QD,path,body,method,raw_path)
    if x.get("status")!="ok":raise ValueError("qdrant status")
    return x["result"],ns

def qd_run(roster,dest):
    all_collections,_=qd_call("/collections")
    if all_collections["collections"]:raise ValueError("expected empty research cluster")
    p="/collections/"+COLLECTION
    # Exclusive one-use marker prevents an ambiguous creation from being repeated.
    with (dest/"qdrant-create.pending").open("xb") as f:f.write(COLLECTION.encode())
    created,_=qd_call(p,dict(vectors=dict(size=384,distance="Cosine")),"PUT")
    if created is not True:raise ValueError("create")
    (dest/"qdrant-create.pending").unlink()
    try:
        qd_collect(roster,dest,p)
    finally:
        qd_retire(p)
    return dict(collection=COLLECTION,deleted=True,remaining=0)


def qd_collect(roster,dest,p):
    points=[]
    for i,r in enumerate(roster):
        text=("passage: " if r["kind"]=="doc" else "query: ")+r["text"]
        points.append(dict(id=i,vector=dict(text=text,model=E5),payload=dict(source_sha=sha(wire(r)))))
    body=dict(points=points)
    if len(wire(body))>22000:raise ValueError("upsert bound")
    with (dest/"qdrant-upsert.pending").open("xb") as f:f.write(sha(wire(body)).encode())
    result,ns=qd_call(p+"/points?wait=true",body,"PUT",dest/"qdrant-upsert.raw")
    if result["status"]!="completed":raise ValueError("upsert not completed")
    (dest/"qdrant-upsert.pending").unlink()
    count,_=qd_call(p+"/points/count",dict(exact=True))
    if count["count"]!=len(points):raise ValueError("count")
    returned,read_ns=qd_call(p+"/points",dict(ids=list(range(len(points))),with_vector=True,with_payload=True),"POST",dest/"qdrant-read.raw")
    if len(returned)!=len(points):raise ValueError("read count")
    by={r["id"]:r for r in returned}
    if set(by)!=set(range(len(points))):raise ValueError("point ids")
    for item in points:
        if by[item["id"]]["payload"]!=item["payload"]:raise ValueError("source identity")
    vectors=validate_vectors([by[i]["vector"] for i in range(len(points))],len(points),384)
    receipt=dict(model="e5-small",provider_model=E5,vectors=vectors,upsert_ns=ns,read_ns=read_ns,request_sha=sha(wire(body)),
                 read_sha=sha((dest/"qdrant-read.raw").read_bytes()),count=count["count"])
    # Save validated evidence before retirement.
    save(dest/"e5-small.json.gz",receipt)



def qd_retire(p):
    deleted,_=qd_call(p,method="DELETE")
    remaining,_=qd_call("/collections")
    if deleted is not True or remaining["collections"]:raise ValueError("cleanup")


def save(path,data):
    with path.open("xb") as f:f.write(gzip.compress(wire(data),mtime=0))

def scratch():
    p=Path.cwd()
    if p.parent!=Path.home() or not p.name.startswith(".ss390-embedding.") or p.stat().st_mode&0o077:
        raise ValueError("private scratch")
    return p

def run(model):
    dest=scratch();roster=input_roster(source())
    if model=="e5-small":
        cleanup=qd_run(roster,dest)
        with (dest/"qdrant-cleanup.json").open("xb") as f:f.write(wire(cleanup))
    else:save(dest/(model+".json.gz"),cf_run(model,roster,dest))

def summary(root):
    d=source();docs={x["id"]:x["text"] for x in d["docs"]}
    out={}
    base=[dict(query=r["query"],gold=r["gold"],lang=r["lang"],orders={a:r["orders"][a] for a in ("recall","dense","hybrid")}) for r in d["results"]]
    all_arms={"minilm":base}
    for model,dim in MODELS.items():
        path=root/(model+".json.gz")
        if not path.exists():continue
        receipt=json.loads(gzip.decompress(path.read_bytes()))
        if receipt["model"]!=model:raise ValueError("model identity")
        vectors=validate_vectors(receipt["vectors"],len(input_roster(d)),dim)
        all_arms[model]=[dict(r,orders=dict(dense=r["dense"],hybrid=r["hybrid"])) for r in score(d,vectors)]
    for model,rows in all_arms.items():
        out[model]={}
        for lang in ("ru","en","all"):
            rs=[r for r in rows if r["lang"] in ("ru","en") and (lang=="all" or r["lang"]==lang)]
            arms=("recall","dense","hybrid") if model=="minilm" else ("dense","hybrid")
            out[model][lang]={a:{str(k):aggregate(rs,docs,a,k) for k in (3,5,8)} for a in arms}
        out[model]["controls"]={r["query"]:r["orders"] for r in rows if r["lang"]=="control"}
    return dict(status="COMPLETE" if len(out)==4 else "PARTIAL",source_sha=SOURCE_SHA,models=out)

if __name__=="__main__":
    if len(sys.argv)==3 and sys.argv[1]=="run" and sys.argv[2] in MODELS:run(sys.argv[2])
    elif sys.argv[1:]==["scratch-summary"]:print(json.dumps(summary(scratch()),sort_keys=True,indent=2))
    elif sys.argv[1:]==["verify"]:print(json.dumps(summary(HERE/"cloud-embedding-result"),sort_keys=True,indent=2))
    else:raise SystemExit("run MODEL | scratch-summary | verify")
