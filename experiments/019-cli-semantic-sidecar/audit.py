"""Offline audit of the frozen CLI experiment; no network or private corpus."""
import gzip
import json
import math
from pathlib import Path
import tempfile

from probe import build, compare, fixture, inventory, sha, wire

HERE=Path(__file__).resolve().parent
A=HERE/"result"

def audit():
    d=fixture()
    recorded=json.loads((A/"result.json").read_bytes())
    raw=(A/"vectors.json.gz").read_bytes()
    assert recorded["source_sha"]==sha(wire(d))
    assert recorded["vectors_sha"]==sha(raw)
    assert (A/"source.txt").read_text().strip()=="f26a029fc10a9af819fdf62cc23e8603d33498fa"
    v=json.loads(gzip.decompress(raw))
    rec=v["receipt"]
    roster=v["roster"]
    assert rec["provider_model"]=="@cf/baai/bge-m3"
    assert len(roster)==54 and len(rec["requests"])==3
    vectors=[]
    tokens=0;neurons=0
    for i,r in enumerate(rec["requests"]):
        response=gzip.decompress((A/"raw"/f"bge-m3-{i}.raw.gz").read_bytes())
        assert r["response_sha"]==sha(response)
        body=dict(text=[x["text"] for x in roster[i*18:(i+1)*18]],truncate_inputs=False)
        assert r["request_sha"]==sha(wire(body))
        data=json.loads(response)
        assert data["success"] is True and data["errors"]==data["messages"]==[]
        z=data["result"]
        assert z["shape"]==[18,1024] and z["pooling"]=="cls"
        vectors.extend(z["data"])
        tokens+=z["meta"]["cost_metric_value_1"]
        neurons+=z["meta"]["neurons"]
    assert vectors==rec["vectors"]
    with tempfile.TemporaryDirectory() as t:
        corpus=build(Path(t),d)
        groups=inventory(corpus)
        assert recorded["groups"]==len(groups)==36
        assert recorded["occurrences"]==sum(g["occurrence_count"] for g in groups)==39
        assert [x["text"] for x in roster[:36]]==[g["text"] for g in groups]
        assert [x["text"] for x in roster[36:]]==[q["text"] for q in d["queries"]]
        rows=compare(corpus,d,groups,vectors)
    assert len(rows)==len(recorded["rows"])==18
    def unit(x):
        norm=math.hypot(*x)
        return [y/norm for y in x]
    normalized=[unit(v) for v in vectors[:36]]
    paired=[]
    for q,r,original in zip(d["queries"],rows,recorded["rows"],strict=True):
        assert r["query"]==original["query"]==q["id"]
        assert r["gold"]==original["gold"]==q["gold"]
        assert r["arms"]==original["arms"]
        # Independent normalization and source-set coverage.
        u=unit(vectors[36+len(paired)])
        scores=[sum(x*y for x,y in zip(u,w,strict=True)) for w in normalized]
        order=sorted(range(36),key=lambda j:(-scores[j],groups[j]["text"]))[:5]
        assert [groups[j]["text"] for j in order]==[g["text"] for g in r["arms"]["semantic"]]
        def hits(arm, *, r=r, q=q):
            return {o["message_id"] for g in r["arms"][arm] for o in g["occurrences"]}&set(q["gold"])
        paired.append(dict(query=q["id"],lang=q["lang"],
                           recall=len(hits("recall")),anchor=len(hits("anchor")),semantic=len(hits("semantic")),
                           union=len(hits("anchor")|hits("semantic")),
                           semantic_only=sorted(hits("semantic")-hits("anchor"))))
    positive=[x for x in paired if x["lang"]!="control"]
    for arm in ("recall","anchor","semantic"):
        assert sum(x[arm] for x in positive)==recorded["summary"]["metrics"]["all"][arm]["hits"]
    return dict(status="VERIFIED",cases=18,source_readbacks=10,occurrences=39,
                input_tokens=tokens,neurons=neurons,paired=paired,
                exploratory_union_hits=sum(x["union"] for x in positive),
                exploratory_union_complete=sum(x["union"]==2 for x in positive))

if __name__=="__main__":
    print(json.dumps(audit(),sort_keys=True,indent=2))
