"""Frozen synthetic evidence-retrieval holdout, CPU only."""
import gzip
import json
import math
from pathlib import Path
import sys
import time
from urllib.request import Request, build_opener, ProxyHandler

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/"016-multilingual-ranking"))
from cloud_embedding_quality import source, validate_vectors, wire, sha, NoRedirect
from embedding_cpu_family import PROFILES as FAMILY
from nemotron_cpu import analyze as regression, HOST
from cloud_embedding_audit import independent_ranking

FIXTURE_SHA="302327bb4840d0db95c86e8584fa7328b5eb6c3a9473fcfa19505ea8253966e4"
KALM=dict(url="https://huggingface.co/mradermacher/KaLM-Embedding-Gemma3-12B-2511-GGUF/resolve/a14e6f75e83dd506f6362782e82cfbef5402b382/KaLM-Embedding-Gemma3-12B-2511.Q4_K_M.gguf",size=7300777920,sha="aefbfd0d1be76170cf700160b0ca4eb0ffeb46c0c9cb7b6d9a893ea592856f6e",dim=3840,query_prefix="Instruct: Given a query, retrieve documents that answer the query \nQuery: ",pooling="last",doc_prefix="")
PROFILES={k:dict(v,pooling="last",doc_prefix="") for k,v in FAMILY.items()}
PROFILES.update({"kalm":KALM,"kalm-regression":KALM,"nemotron":dict(url="https://huggingface.co/maternion/Nemotron-3.5-Embed-8B-GGUF/resolve/298c25c5fb91fe0e87b114fe72497b8b79c1559e/Nemotron-3.5-Embed-8B-Q8_0.gguf",size=8458438144,sha="8733793784a534cae96c88905376bc7122bcc44de88d57d1cb309dfa0686b224",dim=4096,query_prefix="query: ",doc_prefix="passage: ",pooling="mean")})

def require(ok,label):
    if not ok:raise ValueError(label)

def fixture():
    raw=(HERE/"fixture.json").read_bytes()
    require(sha(raw)==FIXTURE_SHA,"fixture hash")
    d=json.loads(raw)
    ids=[x["id"] for x in d["docs"]]
    require(len(ids)==len(set(ids))==40,"docs")
    require(len({x["id"] for x in d["queries"]})==len(d["queries"])==20,"queries")
    for q in d["queries"]:
        sets=[set(q[k]) for k in ("support","contradiction","hard")]
        require(all(s<=set(ids) for s in sets) and sum(map(len,sets))==len(set.union(*sets)),"gold")
        require(tuple(map(len,sets)) in ((1,1,3),(0,0,0)),"classes")
    return d

def data(name):
    return source() if name=="kalm-regression" else fixture()

def batches(name):
    p=PROFILES[name]
    d=data(name)
    for key,prefix in (("docs",p["doc_prefix"]),("queries",p["query_prefix"])):
        rows=d[key]
        for offset in range(0,len(rows),10):
            yield dict(model=name,input=[prefix+r["text"] for r in rows[offset:offset+10]],encoding_format="float")

def admit(name,response,n):
    require(response.get("model")==name and not response.get("error"),"model")
    rows=response.get("data")
    require(isinstance(rows,list) and len(rows)==n,"count")
    require(all(isinstance(r,dict) and type(r.get("index")) is int for r in rows),"indices")
    require(sorted(r["index"] for r in rows)==list(range(n)),"roster")
    v=validate_vectors([r.get("embedding") for r in sorted(rows,key=lambda x:x["index"])],n,PROFILES[name]["dim"])
    require(all(abs(math.hypot(*x)-1.0)<=0.001 for x in v),"normalization")
    return v

def evaluate(d,order):
    out={}
    for k in (3,5,8):
        result=dict(support=0,contradiction=0,complete=0,hard=0,noise=0,absent_hits=0,positive=0,absent=0)
        for q in d["queries"]:
            hits=set(order[q["id"]][:k])
            s,c,h=(set(q[key]) for key in ("support","contradiction","hard"))
            if s:
                result["positive"]+=1
                result["support"]+=len(hits&s)
                result["contradiction"]+=len(hits&c)
                result["complete"]+=int(s|c<=hits)
                result["hard"]+=len(hits&h)
                result["noise"]+=len(hits-(s|c))
            else:
                result["absent"]+=1
                result["absent_hits"]+=len(hits)
        out[str(k)]=result
    return out

def analyze(name,v):
    if name=="kalm-regression":return regression(v)
    d=data(name)
    docs,queries=d["docs"],d["queries"]
    require(len(v)==len(docs)+len(queries),"vector roster")
    # Independent existing implementation returns top8; compare to separate cosine implementation.
    from cloud_embedding_quality import cosine
    order={}
    for q,x in zip(queries,v[len(docs):],strict=True):
        pairs=[(cosine(x,y),r["id"]) for r,y in zip(docs,v[:len(docs)],strict=True)]
        order[q["id"]]=[r for _,r in sorted(pairs,key=lambda p:(-p[0],p[1]))[:8]]
    require(order==independent_ranking(v,docs,queries),"independent ranking")
    return dict(metrics=evaluate(d,order),order=order,language={lang:evaluate(dict(queries=[q for q in queries if q["lang"]==lang]),order) for lang in ("ru","en")},independent_rank="PASS")

def replay(name,root):
    vectors=[]
    for i,body in enumerate(batches(name)):
        require((root/f"{i}.request.json").read_bytes()==wire(body),"request drift")
        raw=gzip.decompress((root/f"{i}.response.json.gz").read_bytes())
        vectors.extend(admit(name,json.loads(raw),len(body["input"])))
    return analyze(name,vectors)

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
            require(response.status==200 and len(raw)<=8*1024*1024,"transport")
        elapsed=time.monotonic_ns()-start
        with (root/f"{i}.response.json.gz").open("xb") as f:f.write(gzip.compress(raw,mtime=0))
        admit(name,json.loads(raw),len(body["input"]))
        receipts.append(dict(count=len(body["input"]),request_sha=sha(payload),response_sha=sha(raw),latency_ns=elapsed))
    (root/"summary.json").write_bytes(wire(replay(name,root)))
    (root/"requests.json").write_bytes(wire(receipts))

if __name__=="__main__":
    if len(sys.argv)!=3:raise SystemExit("profile|run|verify MODEL")
    mode,name=sys.argv[1:]
    p=PROFILES[name]
    root=Path.cwd()/"cpu-receipt"
    if mode=="profile":print(json.dumps(p))
    elif mode=="run":run(name,root)
    elif mode=="verify":print(wire(replay(name,root)).decode())
    else:raise SystemExit("profile|run|verify MODEL")
