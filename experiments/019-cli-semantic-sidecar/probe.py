"""Research companion to actual Session Search CLI; synthetic corpus only."""
import gzip
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/"experiments/016-multilingual-ranking"))
from cli_fixture import fixture
# Import shared pure functions / API transport, not production serving code.
from cloud_embedding_quality import cf_run, cosine, validate_vectors, wire, sha
from ranking_probe import base, fusion
from session_search.corpus_store import CorpusPaths, ingest_artifact, verify_corpus
from session_search.search import group_exact_search_rows

LIMIT=5
ARMS=("strict","recall","anchor","semantic","hybrid")
MODEL="bge-m3"

def call_cli(module,args):
    start=time.monotonic_ns()
    raw=subprocess.check_output([sys.executable,"-B","-m",module,*args],cwd=ROOT,timeout=20)
    return json.loads(raw),time.monotonic_ns()-start,len(raw)

def build(root,d):
    corpus=root/"corpus"
    for i,s in enumerate(d["sessions"]):
        capture=base._write_capture(root/f"{i}.zip",s["id"],"Synthetic "+s["id"],
                    [base._message(m["id"],m["text"],float(i*100+j+1)) for j,m in enumerate(s["messages"])])
        ingest_artifact(capture,corpus)
    if verify_corpus(corpus).get("status")!="VERIFIED":raise ValueError("corpus")
    return corpus

def inventory(corpus):
    db=CorpusPaths.from_root(corpus).db
    with sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True) as con:
        con.row_factory=sqlite3.Row
        rows=[dict(r) for r in con.execute("""
            SELECT m.session_id,m.message_id,m.ordinal,m.role,m.content_type,m.search_class,m.create_time,m.text,
                   s.title AS session_title,s.coverage_state AS session_coverage
            FROM messages m JOIN sessions s ON m.session_id=s.session_id
            WHERE m.search_class IN ('dialogue','evidence')
              AND EXISTS(SELECT 1 FROM message_sources ms WHERE ms.message_row_id=m.row_id)
            ORDER BY m.session_id,m.ordinal,m.row_id
        """)]
    return group_exact_search_rows(rows)

def validate_groups(groups,expected):
    texts=set()
    for g in groups:
        if g["text"] in texts or not g["occurrences"] or g["occurrence_count"]!=len(g["occurrences"]):
            raise ValueError("group identity")
        texts.add(g["text"])
        for o in g["occurrences"]:
            if expected.get((o["session_id"],o["message_id"]))!=g["text"]:
                raise ValueError("source readback mismatch")

def choose(groups,vectors,q,k):
    if len(groups)!=len(vectors):raise ValueError("vector roster")
    return [g for _,g in sorted(zip((cosine(v,q) for v in vectors),groups,strict=True),key=lambda p:(-p[0],p[1]["text"]))[:k]]

def measure(groups,gold):
    hits=set();noise=0
    for g in groups:
        ids={o["message_id"] for o in g["occurrences"]}
        matched=ids&set(gold)
        hits.update(matched)
        noise+=not bool(matched)
    return dict(hits=len(hits),complete=bool(gold) and hits==set(gold),noise=noise,
                returned=len(groups),text_bytes=sum(len(g["text"].encode()) for g in groups))

def lexical(corpus,q,recall=False):
    return call_cli("session_search.search",[q,"--corpus",str(corpus),"--limit","5","--json",*(["--recall"] if recall else [])])

def receipt(groups):
    return [dict(text=g["text"],occurrence_count=g["occurrence_count"],occurrences=g["occurrences"]) for g in groups]

def compare(corpus,d,groups,vectors):
    expected={(s["id"],m["id"]):m["text"] for s in d["sessions"] for m in s["messages"]}
    observed={(o["session_id"],o["message_id"]):g["text"] for g in groups for o in g["occurrences"]}
    if observed!=expected:raise ValueError("inventory mismatch")
    # Read each complete source conversation using the actual CLI, independently of SQL.
    for s in d["sessions"]:
        page,_,_=call_cli("session_search.session_read",[s["id"],"--corpus",str(corpus),"--limit","100"])
        if page["has_more"] or any(not m["complete_message"] for m in page["messages"]):raise ValueError("partial source")
        if {m["message_id"]:m["text"] for m in page["messages"]}!={m["id"]:m["text"] for m in s["messages"]}:raise ValueError("source mismatch")
    n=len(groups);rows=[]
    by={g["text"]:g for g in groups}
    for q,v in zip(d["queries"],vectors[n:],strict=True):
        strict,sn,sb=lexical(corpus,q["text"])
        recall,rn,rb=lexical(corpus,q["text"],True)
        anchor,an,ab=lexical(corpus,q["anchor"],True)
        start=time.monotonic_ns()
        dense=choose(groups,vectors[:n],v,LIMIT)
        semantic_ns=time.monotonic_ns()-start
        hybrid=[by[t] for t in fusion([g["text"] for g in recall],[g["text"] for g in dense],LIMIT)]
        arms=dict(strict=strict,recall=recall,anchor=anchor,semantic=dense,hybrid=hybrid)
        for hits in arms.values():validate_groups(hits,expected)
        rows.append(dict(query=q["id"],gold=q["gold"],lang=q["lang"],
                         arms={a:receipt(g) for a,g in arms.items()},
                         cli_ns=dict(strict=sn,recall=rn,anchor=an,semantic_rank=semantic_ns),
                         cli_output_bytes=dict(strict=sb,recall=rb,anchor=ab)))
    return rows

def summarize(rows):
    out={}
    for lang in ("en","ru","all"):
        cases=[r for r in rows if r["lang"] in ("en","ru") and (lang=="all" or r["lang"]==lang)]
        out[lang]={}
        for a in ARMS:
            ms=[measure(r["arms"][a],r["gold"]) for r in cases]
            out[lang][a]={k:sum(m[k] for m in ms) for k in ("hits","complete","noise","returned","text_bytes")}
    return dict(status="COMPLETE",metrics=out,
                controls={r["query"]:{a:measure(g,r["gold"]) for a,g in r["arms"].items()} for r in rows if r["lang"]=="control"})

def scratch():
    p=Path.cwd()
    if p.parent!=Path.home() or not p.name.startswith(".ss390-cli.") or p.stat().st_mode&0o077:raise ValueError("scratch")
    return p

def run():
    p=scratch();d=fixture()
    corpus=build(p,d);groups=inventory(corpus)
    roster=[dict(kind="doc",id=str(i),text=g["text"]) for i,g in enumerate(groups)]
    roster.extend(dict(kind="query",id=q["id"],text=q["text"]) for q in d["queries"])
    # All cloud input is fixed authored fixture, checked against verified corpus first.
    expected={m["text"] for s in d["sessions"] for m in s["messages"]}
    if {r["text"] for r in roster if r["kind"]=="doc"}!=expected:raise ValueError("fixture identity")
    rec=cf_run(MODEL,roster,p)
    vectors=validate_vectors(rec["vectors"],len(roster),1024)
    with (p/"vectors.json.gz").open("xb") as f:f.write(gzip.compress(wire(dict(roster=roster,receipt=rec)),mtime=0))
    rows=compare(corpus,d,groups,vectors)
    result=dict(source_sha=sha(wire(d)),model=MODEL,groups=len(groups),occurrences=sum(g["occurrence_count"] for g in groups),
                rows=rows,summary=summarize(rows),vectors_sha=sha((p/"vectors.json.gz").read_bytes()))
    with (p/"result.json").open("xb") as f:f.write(wire(result))
    print(json.dumps(result["summary"],ensure_ascii=False,indent=2))

if __name__=="__main__":
    if sys.argv[1:]==["run"]:run()
    else:raise SystemExit("run from private synthetic scratch only")
