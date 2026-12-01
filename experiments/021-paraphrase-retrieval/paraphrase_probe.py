"""Query-only cross-lingual paraphrase diagnostic; original corpus stays frozen."""
import gzip
import json
from pathlib import Path
import sys
import tempfile
import time
from urllib.request import Request, build_opener, ProxyHandler

HERE=Path(__file__).resolve().parent
OLD=HERE.parent/"020-evidence-retrieval"
sys.path.insert(0,str(OLD))
from evidence_probe import fixture, evaluate, admit, batches as old_batches, PROFILES as OLD_PROFILES, HOST
from cloud_embedding_quality import wire, sha, cosine, NoRedirect
from cloud_embedding_audit import independent_ranking
from ranking_probe import fusion, build
from session_search.search import search_corpus_flat

PAIR_SHA="40f5d67ca246ef70c6d32868b07d0056c5a6ebb34fcc7cf60f22787d60c81932"
PROFILES={k:OLD_PROFILES[k] for k in ("nemotron","harrier06","qwen4")}

def require(ok,label):
    if not ok:raise ValueError(label)

def counterpart(qid):
    base,lang=qid.rsplit("-",1)
    if lang not in ("ru","en"):raise ValueError("language")
    return base+("-en" if lang=="ru" else "-ru")

def data():
    raw=(HERE/"pairs.json").read_bytes()
    require(sha(raw)==PAIR_SHA,"pairs hash")
    pairs=json.loads(raw)
    old=fixture()
    gold={q["id"]:q for q in old["queries"]}
    queries=[]
    for p in pairs:
        for lang in ("ru","en"):
            qid=p["id"]+"-"+lang
            g=gold.get(qid,dict(support=[],contradiction=[],hard=[]))
            queries.append(dict(id=qid,lang=lang,text=p[lang],**{k:g[k] for k in ("support","contradiction","hard")}))
    require(len({q["id"] for q in queries})==len(queries)==20,"query roster")
    require(sum(bool(q["support"]) for q in queries)==16,"positive roster")
    return dict(docs=old["docs"],queries=queries)

def measure(d,orders):
    return dict(orders=orders,metrics=evaluate(d,orders),language={lang:evaluate(dict(queries=[q for q in d["queries"] if q["lang"]==lang]),orders) for lang in ("ru","en")})

def evaluate_arms(d,original):
    translated={q:original[counterpart(q)] for q in original}
    bilingual={q:fusion(o,translated[q],8) for q,o in original.items()}
    return {k:measure(d,v) for k,v in (("original",original),("translated",translated),("bilingual",bilingual))}

def lexical():
    d=data()
    order={}
    with tempfile.TemporaryDirectory() as t:
        corpus=build(Path(t),d["docs"])
        for q in d["queries"]:
            order[q["id"]]=[r["message_id"] for r in search_corpus_flat(corpus,q["text"],["dialogue","evidence"],8,recall=True)]
    return evaluate_arms(d,order)

def batches(name):
    p=PROFILES[name]
    rows=data()["queries"]
    for offset in range(0,len(rows),10):
        yield dict(model=name,input=[p["query_prefix"]+r["text"] for r in rows[offset:offset+10]],encoding_format="float")

def archived_docs(name):
    root=OLD/"result"/name
    receipts=json.loads((root/"requests.json").read_bytes())
    vectors=[]
    for i,body in enumerate(list(old_batches(name))[:4]):
        req=(root/f"{i}.request.json").read_bytes()
        raw=gzip.decompress((root/f"{i}.response.json.gz").read_bytes())
        require(req==wire(body) and sha(req)==receipts[i]["request_sha"] and sha(raw)==receipts[i]["response_sha"],"archived doc provenance")
        vectors.extend(admit(name,json.loads(raw),len(body["input"])))
    require(len(vectors)==40,"document roster")
    return vectors

def replay(name,root):
    d=data()
    docs,queries=d["docs"],d["queries"]
    v=archived_docs(name)
    for i,body in enumerate(batches(name)):
        require((root/f"{i}.request.json").read_bytes()==wire(body),"query request drift")
        raw=gzip.decompress((root/f"{i}.response.json.gz").read_bytes())
        v.extend(admit(name,json.loads(raw),len(body["input"])))
    order={}
    for q,x in zip(queries,v[len(docs):],strict=True):
        pairs=[(cosine(x,y),r["id"]) for r,y in zip(docs,v[:len(docs)],strict=True)]
        order[q["id"]]=[r for _,r in sorted(pairs,key=lambda p:(-p[0],p[1]))[:8]]
    require(order==independent_ranking(v,docs,queries),"independent ranking")
    return dict(dense=measure(d,order),independent_rank="PASS")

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

def comparison(root):
    d=data()
    lex=lexical()
    out=dict(lexical=lex,hybrid={})
    for name in PROFILES:
        dense=replay(name,root/name)["dense"]
        order=dense["orders"]
        out[name]=dense
        out["hybrid"][name]={k:measure(d,{q:fusion(o,order[q],8) for q,o in lex[k]["orders"].items()}) for k in ("original","bilingual")}
    return out

if __name__=="__main__":
    if sys.argv[1:]==["lexical"]:
        print(json.dumps(lexical(),sort_keys=True,ensure_ascii=False,indent=2))
    elif sys.argv[1:]==["compare"]:
        print(json.dumps(comparison(HERE/"result"),sort_keys=True,ensure_ascii=False,indent=2))
    else:
        if len(sys.argv)!=3:raise SystemExit("profile|run|verify MODEL")
        mode,name=sys.argv[1:]
        p=PROFILES[name]
        root=Path.cwd()/"cpu-receipt"
        if mode=="profile":print(json.dumps(p))
        elif mode=="run":run(name,root)
        elif mode=="verify":print(wire(replay(name,root)).decode())
        else:raise SystemExit("profile|run|verify MODEL")
