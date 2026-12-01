"""Independent audit of exact response vectors and gold-source counts."""
import gzip
import hashlib
import json
import math
from pathlib import Path

HERE=Path(__file__).resolve().parent
A=HERE/"cloud-embedding-result"
DIM={"e5-small":384,"bge-m3":1024,"qwen3-0.6b":1024}

def raw(name):
    return gzip.decompress((A/"raw"/(name+".gz")).read_bytes())

def digest(data):
    return hashlib.sha256(data).hexdigest()

def wire(x):
    return json.dumps(x,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()

def cloudflare_receipt(model,receipt,docs,queries):
    all_vectors=[]
    tokens=0;neurons=0
    inputs=[docs[:18],docs[18:],queries]
    for i,chunk in enumerate(inputs):
        record=receipt["requests"][i]
        texts=[x["text"] for x in chunk]
        if model=="bge-m3":body=dict(text=texts,truncate_inputs=False)
        elif i<2:body=dict(documents=texts)
        else:body=dict(queries=texts,instruction="Given a question, retrieve source records that answer the question")
        assert record["request_sha"]==digest(wire(body))
        response=raw(f"{model}-{i}.raw")
        assert record["response_sha"]==digest(response)
        x=json.loads(response)
        assert x["success"] is True and x["errors"]==x["messages"]==[]
        r=x["result"]
        assert r["shape"]==[18,1024] and record["n"]==18
        all_vectors.extend(r["data"])
        if model=="bge-m3":
            assert r["meta"]["cost_metric_name_1"]=="input_tokens" and r["pooling"]=="cls"
            tokens+=r["meta"]["cost_metric_value_1"]
            neurons+=r["meta"]["neurons"]
        else:
            assert r["usage"]["completion_tokens"]==0 and r["usage"]["total_tokens"]==r["usage"]["prompt_tokens"]
            tokens+=r["usage"]["prompt_tokens"]
            neurons+=r["usage"]["neurons"]
    assert all_vectors==receipt["vectors"]
    return dict(input_tokens=tokens,neurons=neurons,requests=3,summed_http_ns=sum(r["latency_ns"] for r in receipt["requests"]))

def qdrant_receipt(receipt,docs,queries):
    points=[]
    for i,(kind,record) in enumerate([(k,r) for k,items in (("doc",docs),("query",queries)) for r in items]):
        text=("passage: " if kind=="doc" else "query: ")+record["text"]
        points.append(dict(id=i,vector=dict(text=text,model="intfloat/multilingual-e5-small"),
            payload=dict(source_sha=digest(wire(dict(kind=kind,id=record["id"],text=record["text"]))))))
    assert receipt["request_sha"]==digest(wire(dict(points=points)))
    response=raw("qdrant-read.raw")
    assert receipt["read_sha"]==digest(response)
    x=json.loads(response)
    assert x["status"]=="ok"
    by={p["id"]:p for p in x["result"]}
    assert len(x["result"])==len(by)==receipt["count"]==54
    assert set(by)==set(range(54))
    for p in points:assert p["payload"]==by[p["id"]]["payload"]
    assert [by[i]["vector"] for i in range(54)]==receipt["vectors"]
    write=json.loads(raw("qdrant-upsert.raw"))
    assert write["status"]=="ok" and write["result"]["status"]=="completed"
    assert json.loads((A/"qdrant-cleanup.json").read_bytes())==dict(collection="theseus-research-390-embedding-20261201",deleted=True,remaining=0)
    return dict(input_tokens=write["usage"]["inference"]["models"]["intfloat/multilingual-e5-small"]["tokens"],
                upsert_ns=receipt["upsert_ns"],read_ns=receipt["read_ns"])

def independent_ranking(vectors,docs,queries):
    # Independently normalize vectors once and then use dot products.
    unit=[]
    for v in vectors:
        assert all(type(x) in (float,int) and math.isfinite(x) for x in v)
        norm=math.hypot(*v)
        assert norm>0
        unit.append([x/norm for x in v])
    result={}
    for q,v in zip(queries,unit[len(docs):],strict=True):
        pairs=[(sum(x*y for x,y in zip(v,d,strict=True)),r["id"]) for r,d in zip(docs,unit[:len(docs)],strict=True)]
        result[q["id"]]=[k for _,k in sorted(pairs,key=lambda p:(-p[0],p[1]))[:8]]
    return result

def rrf(a,b):
    ids=set(a)|set(b)
    def weight(x,order):
        return 1/(61+order.index(x)) if x in order else 0
    return sorted(ids,key=lambda x:(-(weight(x,a)+weight(x,b)),x))[:8]

def audit():
    src=(HERE/"result/receipt.json").read_bytes()
    assert digest(src)=="4cb0022b929d35ec13ae0dd6c86d66c7e7fe850270332b2205ee78d257739f77"
    assert (A/"source.txt").read_text().strip()=="ab509f61575c35db03facbb09f2cdb0ab477ae4e"
    d=json.loads(src);docs=d["docs"];queries=d["queries"]
    expected=json.loads((A/"summary.json").read_bytes())
    assert expected["status"]=="COMPLETE" and len(docs)==36 and len(queries)==18
    lexical={r["query"]:r["orders"]["recall"] for r in d["results"]}
    baseline={r["query"]:r["orders"]["dense"] for r in d["results"]}
    out={}
    for model,dim in DIM.items():
        rec=json.loads(gzip.decompress((A/(model+".json.gz")).read_bytes()))
        assert rec["model"]==model and len(rec["vectors"])==54
        assert all(len(v)==dim for v in rec["vectors"])
        usage=qdrant_receipt(rec,docs,queries) if model=="e5-small" else cloudflare_receipt(model,rec,docs,queries)
        dense=independent_ranking(rec["vectors"],docs,queries)
        orders=dict(dense=dense,hybrid={k:rrf(lexical[k],v) for k,v in dense.items()})
        for lang in ("ru","en","all"):
            qs=[q for q in queries if q["lang"] in ("ru","en") and (lang=="all" or q["lang"]==lang)]
            for arm,rankings in orders.items():
                for k in (3,5,8):
                    packets=[(set(rankings[q["id"]][:k]),set(q["gold"])) for q in qs]
                    row=expected["models"][model][lang][arm][str(k)]
                    assert row["hits"]==sum(len(p&g) for p,g in packets)
                    assert row["complete"]==sum(g<=p for p,g in packets)
                    assert row["noise"]==sum(len(p-g) for p,g in packets)
        for q in queries:
            if q["lang"]=="control":assert expected["models"][model]["controls"][q["id"]]=={a:r[q["id"]] for a,r in orders.items()}
        positive=[q for q in queries if q["lang"] in ("en","ru")]
        delta=[len(set(dense[q["id"]][:5])&set(q["gold"]))-len(set(baseline[q["id"]][:5])&set(q["gold"])) for q in positive]
        out[model]=dict(usage=usage,paired_dense_at5=dict(gain=sum(x>0 for x in delta),loss=sum(x<0 for x in delta),equal=sum(x==0 for x in delta)),
                        absent_top8=dense["absent"],exact_first=dense["exact"][0])
    return dict(status="VERIFIED",models=out,source=digest(src))

if __name__=="__main__":
    print(json.dumps(audit(),sort_keys=True,indent=2))
