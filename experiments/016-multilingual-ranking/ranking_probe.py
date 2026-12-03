"""Bounded offline ranking pilot. No serving changes, model inference local only."""
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import sqlite3
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from fixture import fixture
from session_search.corpus_store import CorpusPaths, ingest_artifact, verify_corpus
from session_search.search import search_corpus_flat

SPEC=importlib.util.spec_from_file_location("baseline003",ROOT/"experiments/003-authority-retrieval-benchmark/benchmark.py")
base=importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(base)
BUDGET=8
KS=(1,3,5,8)
MODELS={
    "dense": ("sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2","e8f8c211226b894fcb81acc59f3b34ba3efd5f42",
              "98a01d88b7de996cdea58c32ca71208c09968d143798814b2ea09d3439dc334f","2c3387be76557bd40970cec13153b3bbf80407865484b209e655e5e4729076b8"),
    "cross": ("cross-encoder/mmarco-mMiniLMv2-L12-H384-v1","1427fd652930e4ba29e8149678df786c240d8825",
              "6c2513767fb63d008a4377bef7a7a3555433d9436342bb53e35a3a72ffc52d4b","62c24cdc13d4c9952d63718d6c9fa4c287974249e16b7ade6d5a85e7bbb75626"),
}

def rank(ids,scores):
    if len(ids)!=len(scores) or len(set(ids))!=len(ids) or not all(math.isfinite(x) for x in scores):
        raise ValueError("invalid score roster")
    return [k for k,_ in sorted(zip(ids,scores, strict=True),key=lambda p:(-p[1],p[0]))]

def fusion(a,b,k):
    scores={}
    for arm in (a,b):
        if len(arm)!=len(set(arm)):raise ValueError("duplicate candidates")
        for i,x in enumerate(arm,1):scores[x]=scores.get(x,0)+1/(60+i)
    return rank(list(scores),list(scores.values()))[:k]

def metrics(order,gold,k):
    selected=order[:k]
    hits=len(set(selected)&set(gold))
    return dict(hits=hits,required=len(gold),complete=bool(gold) and hits==len(gold),
                noise=len(selected)-hits,first_rank=next((i for i,x in enumerate(selected,1) if x in gold),None),returned=len(selected))

def build(path,docs):
    for i,d in enumerate(docs):
        capture=base._write_capture(path/f"{i}.zip","s-"+d["id"],"Synthetic source",
                                    [base._message(d["id"],d["text"],float(i+1))])
        ingest_artifact(capture,path/"corpus")
    corpus=path/"corpus"
    if verify_corpus(corpus).get("status")!="VERIFIED":raise ValueError("corpus")
    with sqlite3.connect(CorpusPaths.from_root(corpus).db) as con:
        observed=con.execute("""SELECT m.message_id,m.text,count(ms.message_row_id)
            FROM messages m JOIN message_sources ms ON ms.message_row_id=m.row_id
            WHERE m.search_class IN ('dialogue','evidence') GROUP BY m.message_id,m.text""").fetchall()
    if {(i,t) for i,t,n in observed if n>0}!={(d["id"],d["text"]) for d in docs}:raise ValueError("source roster")
    return corpus

class Model:
    def __init__(self,path,kind):
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer
        self.np=np
        _,_,model_sha,token_sha=MODELS[kind]
        for name,expected in (("model.onnx",model_sha),("tokenizer.json",token_sha)):
            with (path/name).open("rb") as f:
                if hashlib.file_digest(f,"sha256").hexdigest()!=expected:raise ValueError("model digest")
        self.tok=Tokenizer.from_file(str(path/"tokenizer.json"))
        self.tok.enable_truncation(max_length=128 if kind=="dense" else 256)
        self.tok.enable_padding(pad_id=self.tok.token_to_id("<pad>"),pad_token="<pad>")
        options=ort.SessionOptions()
        options.intra_op_num_threads=2
        options.inter_op_num_threads=1
        self.s=ort.InferenceSession(str(path/"model.onnx"),sess_options=options,providers=["CPUExecutionProvider"])
        self.kind=kind
    def infer(self,texts):
        np=self.np
        tokens=self.tok.encode_batch(texts)
        arrays={"input_ids":np.array([t.ids for t in tokens],dtype=np.int64),
                "attention_mask":np.array([t.attention_mask for t in tokens],dtype=np.int64),
                "token_type_ids":np.array([t.type_ids for t in tokens],dtype=np.int64)}
        result=self.s.run(None,{i.name:arrays[i.name] for i in self.s.get_inputs()})[0]
        if self.kind=="cross":
            if result.shape!=(len(texts),1):raise ValueError("cross shape")
            return result[:,0]
        if result.shape[:2]!=arrays["attention_mask"].shape or result.shape[2]!=384:raise ValueError("embedding shape")
        mask=arrays["attention_mask"][:,:,None]
        vectors=(result*mask).sum(axis=1)/mask.sum(axis=1)
        return vectors/np.linalg.norm(vectors,axis=1,keepdims=True)

def timed(fn):
    start=time.perf_counter_ns()
    result=fn()
    return result,time.perf_counter_ns()-start

def run(model_dir):
    docs,queries=fixture()
    ids=[d["id"] for d in docs]
    text={d["id"]:d["text"] for d in docs}
    dense,di=timed(lambda:Model(model_dir/"dense","dense"))
    cross,ci=timed(lambda:Model(model_dir/"cross","cross"))
    vectors,index_ns=timed(lambda:dense.infer([text[i] for i in ids]))
    results=[]
    with tempfile.TemporaryDirectory() as tmp:
        corpus=build(Path(tmp),docs)
        for q in queries:
            lexical,ln=timed(lambda q=q:[r["message_id"] for r in search_corpus_flat(corpus,q["text"],["dialogue","evidence"],BUDGET,recall=True)])
            strict,sn=timed(lambda q=q:[r["message_id"] for r in search_corpus_flat(corpus,q["text"],["dialogue","evidence"],BUDGET)])
            ds,dn=timed(lambda q=q:(vectors@dense.infer([q["text"]])[0]).tolist())
            dr=rank(ids,ds)[:BUDGET]
            hybrid=fusion(lexical,dr,BUDGET)
            def rerank(pool, *, q=q):
                if not pool:return [],[],0
                scores,ns=timed(lambda:cross.infer([(q["text"],text[i]) for i in pool]).tolist())
                return rank(pool,scores),scores,ns
            lr,ls,lcn=rerank(lexical)
            hr,hs,hcn=rerank(hybrid)
            orders=dict(strict=strict,recall=lexical,dense=dr,hybrid=hybrid,lexical_cross=lr,hybrid_cross=hr)
            results.append(dict(query=q["id"],gold=q["gold"],lang=q["lang"],orders=orders,
                scores=dict(dense=dict(zip(ids,ds, strict=True)),lexical_cross=dict(zip(lexical,ls, strict=True)),hybrid_cross=dict(zip(hybrid,hs, strict=True))),
                latency_ns=dict(strict=sn,recall=ln,dense=dn,lexical_cross=lcn,hybrid_cross=hcn)))
    baseline=base.run_benchmark()
    require_baseline(baseline)
    return dict(schema="multilingual-ranking-v1",models=MODELS,docs=docs,queries=queries,
                init_ns=dict(dense=di,cross=ci),index_ns=index_ns,results=results,
                baseline003=baseline)

def require_baseline(baseline):
    if (baseline.get("overall")!="PASS" or baseline.get("case_count")!=7
        or baseline.get("pass_count")!=7 or len(baseline.get("cases",[]))!=7
        or any(c.get("pass") is not True for c in baseline["cases"])):
        raise ValueError("baseline003 control failed")


ARMS=("strict","recall","dense","hybrid","lexical_cross","hybrid_cross")


def validate_row(r,q,docs):
    if r["gold"]!=q["gold"] or r["lang"]!=q["lang"]:
        raise ValueError("gold roster")
    if set(r["orders"])!=set(ARMS):
        raise ValueError("arm roster")
    for order in r["orders"].values():
        if len(order)>BUDGET or len(set(order))!=len(order) or not set(order)<=set(docs):
            raise ValueError("candidate roster")
    dense=r["scores"]["dense"]
    if set(dense)!=set(docs) or r["orders"]["dense"]!=rank(list(dense),list(dense.values()))[:BUDGET]:
        raise ValueError("dense rank")
    if r["orders"]["hybrid"]!=fusion(r["orders"]["recall"],r["orders"]["dense"],BUDGET):
        raise ValueError("fusion")
    for arm,pool in (("lexical_cross","recall"),("hybrid_cross","hybrid")):
        scores=r["scores"][arm]
        if set(scores)!=set(r["orders"][pool]) or rank(list(scores),list(scores.values()))!=r["orders"][arm]:
            raise ValueError("rerank")


def aggregate(rows,docs,arm,k):
    ms=[metrics(r["orders"][arm],r["gold"],k) for r in rows]
    return dict(queries=len(rows),hits=sum(m["hits"] for m in ms),required=sum(m["required"] for m in ms),
                complete=sum(m["complete"] for m in ms),noise=sum(m["noise"] for m in ms),
                returned=sum(m["returned"] for m in ms),
                mrr=math.fsum(1/m["first_rank"] if m["first_rank"] else 0 for m in ms)/len(ms),
                text_bytes=sum(len(docs[i].encode()) for r in rows for i in r["orders"][arm][:k]))


def summarize(data):
    require_baseline(data["baseline003"])
    if (data["docs"],data["queries"])!=fixture():
        raise ValueError("fixture drift")
    docs={d["id"]:d["text"] for d in data["docs"]}
    qs={q["id"]:q for q in data["queries"]}
    if [r["query"] for r in data["results"]]!=list(qs):
        raise ValueError("query roster")
    for r in data["results"]:
        validate_row(r,qs[r["query"]],docs)
    out={}
    for lang in ("en","ru","all"):
        rows=[r for r in data["results"] if r["lang"] in ("en","ru") and (lang=="all" or r["lang"]==lang)]
        out[lang]={a:{str(k):aggregate(rows,docs,a,k) for k in KS} for a in ARMS}
    return out


if __name__=="__main__":
    if sys.argv[1:]==["run"]:
        print(json.dumps(run(Path.cwd()/"ranking-models"),sort_keys=True,indent=2,allow_nan=False))
    elif sys.argv[1:] in (["verify"],["verify-run"]):
        source=Path(__file__).resolve().parent/"result/receipt.json" if sys.argv[1]=="verify" else Path.cwd()/"ranking-receipt/receipt.json"
        data=json.loads(source.read_bytes())
        print(json.dumps(summarize(data),sort_keys=True,indent=2))
    else:raise SystemExit("run | verify | verify-run")
