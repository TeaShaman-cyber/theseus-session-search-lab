"""Same local LLM, same fixed candidate budget, archived retrieval A/B/C."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler

HERE=Path(__file__).resolve().parent
RECEIPT_SHA="4cb0022b929d35ec13ae0dd6c86d66c7e7fe850270332b2205ee78d257739f77"
ARMS=("recall","hybrid","hybrid_cross")
LETTERS="ABCEF" # D reserved for defer
MODEL="phi4-mini-q4"
MAX_PROMPT=1024
MAX_OUTPUT=8

def wire(x):
    return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()

def digest(data):
    return hashlib.sha256(data).hexdigest()

def roster():
    raw=(HERE/"result/receipt.json").read_bytes()
    if digest(raw)!=RECEIPT_SHA:raise ValueError("source archive")
    d=json.loads(raw)
    docs={x["id"]:x["text"] for x in d["docs"]}
    queries={q["id"]:q for q in d["queries"]}
    out=[]
    rows=[r for r in d["results"] if r["query"]!="exact"]
    for i,r in enumerate(rows):
        q=queries[r["query"]]
        for a in ARMS[i%3:]+ARMS[:i%3]:
            ids=r["orders"][a][:5]
            out.append(dict(query=q["id"],lang=q["lang"],arm=a,ids=ids,gold=q["gold"],
                            question=q["text"],texts=[docs[k] for k in ids]))
    if len(out)!=51:raise ValueError("roster")
    return out

def payload(r):
    # Fewer than five sources is a valid candidate prefix.
    options="\n".join(f"{letter}: {t}" for letter,t in zip(LETTERS,r["texts"], strict=False))
    letters=LETTERS[:len(r["ids"])]
    grammar='root ::= "D"'+(f' | [{letters}] [{letters}]' if len(letters)>=2 else '')
    return dict(model=MODEL,messages=[dict(role="system",content="You are an evidence analyst. Select the two distinct source records that together answer the question. A related topic is not enough. If two supporting records are not available, answer D. Otherwise output only their two letters, in either order. Never invent a source."),
        dict(role="user",content=f"Question: {r['question']}\nSources:\n{options or '(none)'}\nAnswer:")],
        temperature=0,seed=7,max_tokens=MAX_OUTPUT,cache_prompt=False,grammar=grammar)

def outcome(r,raw):
    complete=bool(r["gold"]) and set(r["gold"])<=set(r["ids"])
    if raw=="D":return "missed_available" if complete else "deferred_incomplete"
    letters=LETTERS[:len(r["ids"])]
    if not isinstance(raw,str) or len(raw)!=2 or len(set(raw))!=2 or any(x not in letters for x in raw):return "invalid"
    selected={r["ids"][LETTERS.index(x)] for x in raw}
    return "grounded" if selected==set(r["gold"]) else "wrong_selection"

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*_args,**_kwargs):return None

def request(path,data):
    op=build_opener(ProxyHandler({}),NoRedirect())
    req=Request("http://127.0.0.1:18080"+path,data=wire(data),headers={"Content-Type":"application/json"})
    with op.open(req,timeout=90) as response:
        raw=response.read(65537)
        if response.status!=200 or len(raw)>65536:raise ValueError("transport")
        return json.loads(raw)

def attempt(r):
    p=payload(r)
    start=time.monotonic_ns()
    template=request("/apply-template",{"messages":p["messages"]})["prompt"]
    tokens=request("/tokenize",{"content":template,"add_special":True,"parse_special":True})["tokens"]
    if not isinstance(tokens,list) or not 1<=len(tokens)<=MAX_PROMPT:raise ValueError("prompt budget")
    raw=request("/v1/chat/completions",p)
    return dict(query=r["query"],arm=r["arm"],payload_sha=digest(wire(p)),preflight_tokens=len(tokens),
                response=raw,latency_ns=time.monotonic_ns()-start)

def admit(r,row):
    if (row["query"],row["arm"],row["payload_sha"])!=(r["query"],r["arm"],digest(wire(payload(r)))):
        raise ValueError("attempt identity")
    d=row["response"]
    if d["model"]!=MODEL or len(d["choices"])!=1:raise ValueError("model identity")
    c=d["choices"][0]
    u=d["usage"]
    p,o,t=(u[k] for k in ("prompt_tokens","completion_tokens","total_tokens"))
    if (any(type(x) is not int for x in (p,o,t,row["preflight_tokens"],row["latency_ns"]))
        or not 1<=p<=MAX_PROMPT or not 0<=o<=MAX_OUTPUT or p+o!=t or p!=row["preflight_tokens"] or row["latency_ns"]<0):
        raise ValueError("accounting")
    text=c["message"]["content"]
    if not isinstance(text,str) or len(text)>128:raise ValueError("response shape")
    result=outcome(r,text.strip()) if c["finish_reason"]=="stop" else "invalid"
    return result,p,o

def summarize(rows):
    expected=roster()
    if len(rows)>len(expected):raise ValueError("row count")
    result={a:dict(calls=0,grounded=0,wrong_selection=0,deferred_incomplete=0,missed_available=0,invalid=0,
                   available=0,prompt_tokens=0,output_tokens=0,latency_ns=0) for a in ARMS}
    by={}
    # A partially completed journal is a valid prefix of the expected roster.
    for r,row in zip(expected,rows, strict=False):
        verdict,p,o=admit(r,row)
        z=result[r["arm"]]
        z["calls"]+=1;z[verdict]+=1
        z["available"]+=bool(r["gold"]) and set(r["gold"])<=set(r["ids"])
        z["prompt_tokens"]+=p;z["output_tokens"]+=o;z["latency_ns"]+=row["latency_ns"]
        by.setdefault(r["query"],{})[r["arm"]]=verdict
    return dict(status="COMPLETE" if len(rows)==len(expected) else "PARTIAL",arms=result,per_case=by)

def run(dest):
    root=HERE.parents[1]
    source=subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip()
    if source!=os.environ["GITHUB_SHA"] or subprocess.check_output(["git","-C",str(root),"status","--porcelain"],text=True):
        raise ValueError("source custody")
    rows=[]
    with dest.open("xb") as f:
        f.write(wire(dict(kind="header",source=source,retrieval_sha=RECEIPT_SHA))+b"\n")
        f.flush()
        for r in roster():
            row=attempt(r)
            f.write(wire(row)+b"\n");f.flush()
            admit(r,row);rows.append(row)
    print(json.dumps(summarize(rows),sort_keys=True,indent=2))

def verify(path,expected_source):
    header,*rows=[json.loads(line) for line in path.read_bytes().splitlines()]
    if header!=dict(kind="header",source=expected_source,retrieval_sha=RECEIPT_SHA):raise ValueError("header")
    result=summarize(rows)
    print(json.dumps(result,sort_keys=True,indent=2))
    if result["status"]!="COMPLETE":raise SystemExit(2)

if __name__=="__main__":
    if sys.argv[1:]==["run"]:run(Path.cwd()/"agent-receipt/receipt.jsonl")
    elif sys.argv[1:]==["verify"]:verify(HERE/"agent-result/receipt.jsonl","a60deeaab8df4a6f7829ed05826740f41daa7d41")
    elif sys.argv[1:]==["verify-run"]:verify(Path.cwd()/"agent-receipt/receipt.jsonl",os.environ["GITHUB_SHA"])
    else:raise SystemExit("run | verify | verify-run")
