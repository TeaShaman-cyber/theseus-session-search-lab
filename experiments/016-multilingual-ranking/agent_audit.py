"""Independent exact-source audit, without importing the model driver."""
import hashlib
import json
from pathlib import Path
from collections import Counter

HERE=Path(__file__).resolve().parent
A=HERE/"agent-result"

def audit():
    for line in (A/"SHA256SUMS").read_text().splitlines():
        expected,name=line.split("  ",1)
        if Path(name).name!=name or hashlib.sha256((A/name).read_bytes()).hexdigest()!=expected:
            raise ValueError("archive identity")
    retrieval=(HERE/"result/receipt.json").read_bytes()
    source=hashlib.sha256(retrieval).hexdigest()
    d=json.loads(retrieval)
    h,*rows=[json.loads(line) for line in (A/"receipt.jsonl").read_bytes().splitlines()]
    assert h==dict(kind="header",source="a60deeaab8df4a6f7829ed05826740f41daa7d41",retrieval_sha=source)
    assert (A/"source.txt").read_text().strip()==h["source"]
    arms=("recall","hybrid","hybrid_cross")
    expected=[(q,a) for i,q in enumerate([q for q in d["results"] if q["query"]!="exact"]) for a in arms[i%3:]+arms[:i%3]]
    assert len(rows)==len(expected)==51
    counts={a:Counter() for a in arms}
    by={}
    for (q,a),r in zip(expected,rows, strict=True):
        assert (r["query"],r["arm"])==(q["query"],a)
        ids=q["orders"][a][:5]
        gold=set(q["gold"])
        available=bool(gold) and gold<=set(ids)
        response=r["response"]
        assert response["model"]=="phi4-mini-q4" and len(response["choices"])==1
        c=response["choices"][0]
        u=response["usage"]
        assert 1<=u["prompt_tokens"]==r["preflight_tokens"]<=1024
        assert 0<=u["completion_tokens"]<=8 and u["total_tokens"]==u["prompt_tokens"]+u["completion_tokens"]
        s=c["message"]["content"].strip()
        # A query may have fewer than five candidates.
        lookup=dict(zip("ABCEF",ids, strict=False))
        if c["finish_reason"]!="stop":
            verdict="invalid"
        elif s=="D":
            verdict="missed_available" if available else "deferred_incomplete"
        elif len(s)!=2 or len(set(s))!=2 or not set(s)<=set(lookup):
            verdict="invalid"
            if len(s)==2 and s[0]==s[1]:counts[a]["duplicate_reference"]+=1
        else:
            verdict="grounded" if {lookup[x] for x in s}==gold else "wrong_selection"
        counts[a].update({"calls":1,"available":int(available),verdict:1,
                          "prompt_tokens":u["prompt_tokens"],"output_tokens":u["completion_tokens"],
                          "latency_ns":r["latency_ns"]})
        by.setdefault(q["query"],{})[a]=verdict
    original=json.loads((A/"summary.json").read_bytes())
    for a,c in counts.items():
        assert all(c[k]==v for k,v in original["arms"][a].items())
    assert by==original["per_case"]
    return dict(status="COMPLETE",duplicate_reference={a:counts[a]["duplicate_reference"] for a in arms},
                absent=by["absent"],summary=original)

if __name__=="__main__":
    print(json.dumps(audit(),sort_keys=True,indent=2))
