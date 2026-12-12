"""Actual isolated Qdrant REST test, synthetic vectors, no live database."""
import json
import math
import random
import time
from collections import Counter
from urllib.request import build_opener, ProxyHandler, Request
from session_search.local_semantic import require
from session_search.maxsim_matrix import DocumentSpec, build_point
from session_search.maxsim_index import MaxSimIndex
from session_search.qdrant_index import canonical
from session_search.semantic_transport import _wire_json, MAX_QDRANT_BODY, MAX_HTTP_RESPONSE, _NoRedirect
from session_search.strict_json import loads_strict
from session_search.user2_windows import WINDOW_RECIPE
from opentelemetry.trace import NoOpTracerProvider
from opentelemetry.metrics import NoOpMeterProvider
from test_maxsim_neon_job import NeonJobTest
from test_maxsim_operator import Encoder
from session_search.maxsim_neon_job import run_job
from test_qdrant_index import key

BASE = "http://127.0.0.1:6333"
opener = build_opener(ProxyHandler({}), _NoRedirect())

def request(method, path, body=None):
    raw = None if body is None else _wire_json(body, "QDRANT_BODY", MAX_QDRANT_BODY)
    req = Request(BASE+path, data=raw, method=method, headers={"Content-Type":"application/json"} if raw is not None else {})
    with opener.open(req, timeout=15) as response:
        payload = response.read(MAX_HTTP_RESPONSE+1)
    require(len(payload)<=MAX_HTTP_RESPONSE, "QDRANT_HTTP_RESPONSE_LIMIT")
    doc = loads_strict(payload.decode("utf-8"))
    require(doc.get("status")=="ok", "QDRANT_HTTP_RESPONSE")
    return doc["result"], len(raw or b""), len(payload)

def make_point(name, count, generation):
    spec = DocumentSpec(key(name), 505+(count-1)*473)
    rng = random.Random(name)
    def rows():
        for start,end in spec.intervals:
            raw = [rng.gauss(0,1) for _ in range(384)]
            norm = math.sqrt(sum(x*x for x in raw))
            yield {"start":start,"end":end,"vector":canonical([x/norm for x in raw])}
    return build_point(spec,rows(),generation,recipe=WINDOW_RECIPE)

def fixture():
    initial, items = [], []
    for i in range(64):
        n = (1,2,5)[i%3]
        p, identity = make_point(f"local-{i}",n,"g2")
        if i%2:
            old, prior = make_point(f"local-{i}",n,"g1")
            assert prior==identity
            if i%4==3:
                old["payload"]["generations"].append("g0")
            initial.append(old)
            items.append((identity,None))
        else:
            items.append((identity,p))
    return initial, items

class Metered:
    def __init__(self,name):
        self.base="/collections/"+name
        self.count=Counter()
    def __call__(self,method,path,body):
        result,tx,rx=request(method,self.base+path,body)
        self.count["calls"]+=1
        self.count["request_body_bytes"]+=tx
        self.count["response_body_bytes"]+=rx
        self.count["largest_response"]=max(self.count["largest_response"],rx)
        if path=="/points?consistency=all":
            self.count["vector_reads"]+=len(result)
            self.count["windows_read"]+=sum(len(p["vector"]) for p in result)
        if method=="PUT":
            self.count["vector_writes"]+=len(body["points"])
        return result

def setup(name,initial):
    base="/collections/"+name
    request("PUT",base,{"vectors":{"size":384,"distance":"Dot","multivector_config":{"comparator":"max_sim"}},"replication_factor":1,"write_consistency_factor":1})
    request("PUT",base+"/index?wait=true",{"field_name":"generations","field_schema":"keyword"})
    if initial:
        request("PUT",base+"/points?wait=true&ordering=strong",{"points":initial})
    t=Metered(name)
    return t,MaxSimIndex(t,NoOpTracerProvider().get_tracer("test"),NoOpMeterProvider().get_meter("test"))

def main():
    initial,items=fixture()
    expected={i.spec.text_sha:i for i,_ in items}
    reports={}
    reference=None
    for name in ("ss540_single","ss540_batch"):
        transport,index=setup(name,initial)
        started=time.monotonic()
        if name.endswith("single"):
            for identity,p in items:
                index.stage(identity,"g2",point=p)
        else:
            index.stage_batch(items,"g2")
        assert index.members(expected,"g2")==len(items)
        reports[name]={"elapsed_s":round(time.monotonic()-started,4),**dict(transport.count)}
        # independent complete readback, not included in timed operation counts.
        rows=index._read(list(expected))
        assert set(rows)==set(expected)
        from session_search.maxsim_matrix import verify_matrix
        for k,r in rows.items():
            verify_matrix(r,expected[k],"g2")
        if reference is None:
            reference=rows
        else:
            assert reference==rows
    # Hard case: full 256-window budget, including the observed 170-window document.
    transport,index=setup("ss540_limit",[])
    items2=[]
    for name,count in (("long-a",170),("long-b",86)):
        p,i=make_point(name,count,"g2")
        items2.append((i,p))
    index.stage_batch(items2,"g2")
    expected2={i.spec.text_sha:i for i,_ in items2}
    assert index.members(expected2,"g2")==2
    # Real Qdrant + canonical cloud job and in-memory authoritative ledger.
    test=NeonJobTest()
    test.setUp()
    try:
        f=test.fixture
        _,actual=setup("ss540_job",list(f.transport.points.values()))
        fake_result=test.run_stage(Encoder(),batches=4)
        from test_maxsim_neon_job import MemoryLedger
        remote=MemoryLedger()
        for name,record in test.ledger.records.items():
            if name.startswith("maxsim-plan-") or name.endswith(f"{f.previous}.json"):
                remote.records[name]=record
        e=Encoder()
        actual_result=run_job(remote,test.gen,f.doc["plan_sha256"],
                              lambda _:f.readers,lambda:actual,lambda:e,
                              previous_generation=f.previous,max_batches=4,local_corpus=f.corpus)
        assert actual_result==fake_result
        assert remote.records==test.ledger.records
        assert remote.writer is None and e.encoded==["300"]
        reports["canonical_job"]={"result":actual_result,"exact_records_equal":True,
                                   "writer_released":True,"no_READY":f"maxsim-ready-{test.gen}.json" not in remote.records}
        assert reports["canonical_job"]["no_READY"]
    finally:
        test.doCleanups()
    print(json.dumps({"status":"PASS","synthetic_documents":64,"exact_points_equal":True,"measurements":reports,"max_window_batch":{"windows":256,**dict(transport.count)},"scope":"real local Qdrant; REST body bytes only; no TLS or network WAN, no live cloud"},sort_keys=True),flush=True)

for attempt in range(30):
    try:
        request("GET","/collections")
        break
    except OSError:
        time.sleep(0.25)
else:
    raise RuntimeError("LOCAL_QDRANT_START")
main()
