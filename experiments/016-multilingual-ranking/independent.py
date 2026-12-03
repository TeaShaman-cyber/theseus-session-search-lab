"""Recompute paired exact-source coverage independently of ranking_probe."""
from pathlib import Path
import hashlib
import json
import statistics

HERE=Path(__file__).resolve().parent
RESULT=HERE/"result"

def audit():
    for line in (RESULT/"SHA256SUMS").read_text().splitlines():
        expected,name=line.split("  ",1)
        if Path(name).name!=name or hashlib.sha256((RESULT/name).read_bytes()).hexdigest()!=expected:
            raise ValueError("archive identity")
    data=json.loads((RESULT/"receipt.json").read_bytes())
    summary=json.loads((RESULT/"summary.json").read_bytes())
    assert (RESULT/"source.txt").read_text().strip()=="d913a5a80e76287458ebaa6729f2b26150eb99f9"
    assert len(data["docs"])==36 and len({d["id"] for d in data["docs"]})==36
    docs={d["id"]:d["text"] for d in data["docs"]}
    queries={q["id"]:q for q in data["queries"]}
    assert len(queries)==len(data["results"])==18
    assert {r["query"] for r in data["results"]}==set(queries)
    positive=[r for r in data["results"] if r["lang"] in ("en","ru")]
    assert len(positive)==16
    arms=("strict","recall","dense","hybrid","lexical_cross","hybrid_cross")
    counts={}
    for arm in arms:
        counts[arm]={}
        for k in (3,5,8):
            packets=[(set(r["orders"][arm][:k]),set(queries[r["query"]]["gold"])) for r in positive]
            counts[arm][str(k)]=dict(
                hits=sum(len(p&g) for p,g in packets),
                complete=sum(g<=p for p,g in packets),
                noise=sum(len(p-g) for p,g in packets),
                text_bytes=sum(len(docs[i].encode()) for p,_ in packets for i in p),
            )
        for lang in ("en","ru"):
            rows=[r for r in positive if r["lang"]==lang]
            hits=[len(set(r["orders"][arm][:5])&set(queries[r["query"]]["gold"])) for r in rows]
            assert summary[lang][arm]["5"]["hits"]==sum(hits)
            assert summary[lang][arm]["5"]["complete"]==sum(h==2 for h in hits)
        base=[len(set(r["orders"]["recall"][:5])&set(queries[r["query"]]["gold"])) for r in positive]
        candidate=[len(set(r["orders"][arm][:5])&set(queries[r["query"]]["gold"])) for r in positive]
        counts[arm]["paired_at5"]=dict(gain=sum(c>b for b,c in zip(base,candidate, strict=True)),
            loss=sum(c<b for b,c in zip(base,candidate, strict=True)),equal=sum(c==b for b,c in zip(base,candidate, strict=True)))
    for r in data["results"]:
        assert r["gold"]==queries[r["query"]]["gold"]
        for arm in arms:
            order=r["orders"][arm]
            assert len(order)==len(set(order))<=8 and set(order)<=set(docs)
        assert set(r["scores"]["dense"])==set(docs)
        assert set(r["orders"]["lexical_cross"])==set(r["orders"]["recall"])
        assert set(r["orders"]["hybrid_cross"])==set(r["orders"]["hybrid"])
    exact,absent=data["results"][-2:]
    assert exact["query"]=="exact" and absent["query"]=="absent"
    return dict(counts=counts, controls=dict(exact=exact["orders"],absent=absent["orders"]),
        median_phase_ms={a:statistics.median(r["latency_ns"][a] for r in data["results"])/1e6
                         for a in data["results"][0]["latency_ns"]},
        median_hybrid_sum_ms=statistics.median(sum(r["latency_ns"][a] for a in ("recall","dense","hybrid_cross")) for r in data["results"])/1e6)
if __name__=="__main__":
    print(json.dumps(audit(),sort_keys=True,indent=2))
