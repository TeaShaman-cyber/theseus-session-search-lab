import json, time, resource
from pathlib import Path
from contextlib import closing
from session_search.semantic_generation import _build_plan, _readonly, ELIGIBLE
from session_search.maxsim_cloud_refresh import validate_plan
from session_search.local_user2 import User2Encoder, vector_blob
from session_search.user2_windows import plan_stream_document, WINDOW_RECIPE
from session_search.maxsim_matrix import DocumentSpec, build_point

doc=json.loads(Path('/qualified-plan.json').read_text())
trusted,_,_=validate_plan(doc,doc['plan_sha256'])
with closing(_readonly('/corpus/corpus.sqlite3')) as db:
    rows=db.execute('SELECT m.session_id,s.title AS session_title,s.coverage_state AS session_coverage,s.coverage_reason AS session_coverage_reason,m.ordinal,m.message_id,m.local_identity,m.canonical_message_sha256,m.role,m.content_type,m.search_class,m.create_time,m.provider_order,m.text FROM messages m JOIN sessions s ON s.session_id=m.session_id WHERE '+ELIGIBLE+' ORDER BY m.session_id,m.ordinal,m.local_identity')
    captured=_build_plan(trusted.source['accepted_set_sha256'],rows)
assert captured.receipt()==trusted.receipt() and captured.keys==trusted.keys
# deterministic equal-count sample across the UTF-8 byte-length distribution
ranked=sorted(captured.texts,key=lambda s:len(s.encode('utf-8')))
n=len(ranked)
texts=[ranked[(2*i+1)*n//64] for i in range(32)]
del captured,ranked
t=time.monotonic()
encoder=User2Encoder(Path('/app/model'))
load=time.monotonic()-t
plans=[plan_stream_document(encoder.tokenizer,s) for s in texts]
counts=[len(p) for p in plans]
# Exclude import/load/warmup from measured encode times.
list(encoder.encode_window_stream('synthetic warmup')[1])
t=time.monotonic()
single=[]
for s in texts:
    recipe,rows=encoder.encode_window_stream(s)
    single.append(list(rows))
single_s=time.monotonic()-t
t=time.monotonic()
batched=[]
for i in range(0,len(texts),8):
    result=encoder.encode_windows(texts[i:i+8])
    assert result['recipe']==WINDOW_RECIPE
    batched.extend(result['documents'])
batch_s=time.monotonic()-t
mismatch=0; vector_mismatch=0; max_abs=0.0
for s,a,b in zip(texts,single,batched,strict=True):
    spec=DocumentSpec.from_text(encoder.tokenizer,s)
    _,x=build_point(spec,iter(a),'benchmark',recipe=WINDOW_RECIPE)
    _,y=build_point(spec,iter(b),'benchmark',recipe=WINDOW_RECIPE)
    mismatch+=x.matrix_sha!=y.matrix_sha
    for p,q in zip(a,b,strict=True):
        assert (p['start'],p['end'])==(q['start'],q['end'])
        vector_mismatch+=vector_blob(p['vector'])!=vector_blob(q['vector'])
        max_abs=max(max_abs,max(abs(v-w) for v,w in zip(p['vector'],q['vector'],strict=True)))
print(json.dumps({'status':'PASS','sample_documents':len(texts),'selection':'32 equal-count strata of UTF-8 length, midpoint','windows':sum(counts),'model_input_tokens':sum(len(w.input_ids) for p in plans for w in p),'model_load_s':round(load,4),'single_s':round(single_s,4),'batch_s':round(batch_s,4),'matrix_digest_mismatches':mismatch,'vector_digest_mismatches':vector_mismatch,'max_component_abs_error':max_abs,'peak_rss_kib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}),flush=True)
