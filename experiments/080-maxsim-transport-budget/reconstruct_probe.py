"""Small offline historical matrix reconstruction check; aggregate results only."""
import hashlib
import json
import resource
import time
from contextlib import closing
from pathlib import Path
from session_search.semantic_generation import _build_plan, _readonly, ELIGIBLE
from session_search.maxsim_cloud_refresh import validate_plan
from session_search.maxsim_manifest import validate_saved_manifest, _read
from session_search.maxsim_operator import _ready_record, _load_checkpoint, STAGE_BATCH_SIZE, _merge_known
from session_search.local_user2 import User2Encoder
from session_search.maxsim_matrix import DocumentSpec, build_point

doc = _read(Path('/qualified-plan.json'))
target, _, _ = validate_plan(doc, doc['plan_sha256'])
prior_doc = _read(Path('/prior-plan.json'))
prior, _, _ = validate_plan(prior_doc, prior_doc['plan_sha256'])
receipts = Path('/receipts')
keys = set(target.keys)
selected = []
for p in sorted(receipts.glob('maxsim-encoded-*.json')):
    record = _read(p)
    g = record['generation']
    known = validate_saved_manifest(record, g)
    assert _read(receipts/f'maxsim-ready-{g}.json') == _ready_record(record)
    if len(known) == 44788:
        selected.append({k: v for k, v in known.items() if k in keys})
assert len(selected) == 1
ready = selected[0]
partial = {}
g = prior_doc['generation']
names = {p.name for p in receipts.glob(f'maxsim-stage-{g}-*.json')}
for start in range(0, len(prior.keys), STAGE_BATCH_SIZE):
    name = f'maxsim-stage-{g}-{start}.json'
    if name not in names:
        break
    partial.update(_load_checkpoint(receipts/name, g, start, prior.keys[start:start+STAGE_BATCH_SIZE]))
assert len(names) == (len(partial)+STAGE_BATCH_SIZE-1)//STAGE_BATCH_SIZE
partial = {k:v for k,v in partial.items() if k in keys}
merged = dict(ready)
_merge_known(merged, partial)
assert len(merged)==46380
with closing(_readonly('/corpus/corpus.sqlite3')) as db:
    rows = db.execute('SELECT m.session_id,s.title AS session_title,s.coverage_state AS session_coverage,s.coverage_reason AS session_coverage_reason,m.ordinal,m.message_id,m.local_identity,m.canonical_message_sha256,m.role,m.content_type,m.search_class,m.create_time,m.provider_order,m.text FROM messages m JOIN sessions s ON s.session_id=m.session_id WHERE '+ELIGIBLE+' ORDER BY m.session_id,m.ordinal,m.local_identity')
    captured = _build_plan(target.source['accepted_set_sha256'], rows)
assert captured.receipt()==target.receipt() and captured.keys==target.keys
# Historical cohorts: READY, and independently staged identities absent from READY.
def sample(group, n):
    ranked=sorted(group.values(),key=lambda i:(i.spec.token_count,i.spec.text_sha))
    return [ranked[(2*j+1)*len(ranked)//(2*n)] for j in range(n)]
groups = {'ready':sample(ready,16),'partial_only':sample({k:v for k,v in partial.items() if k not in ready},8)}
needed={i.spec.text_sha for cohort in groups.values() for i in cohort}
texts={k:t for k,t in zip(captured.keys,captured.texts,strict=True) if k in needed}
del captured,merged,ready,partial,selected
assert set(texts)==needed
t=time.monotonic()
encoder=User2Encoder(Path('/app/model'))
load=time.monotonic()-t
list(encoder.encode_window_stream('synthetic warmup')[1])
result={}
actual_all=hashlib.sha256()
for name,cohort in groups.items():
    elapsed=time.monotonic()
    mismatches=0
    n_windows=0
    for identity in cohort:
        text=texts[identity.spec.text_sha]
        spec=DocumentSpec.from_text(encoder.tokenizer,text)
        assert spec==identity.spec
        recipe,windows=encoder.encode_window_stream(text)
        _,actual=build_point(spec,windows,'reconstruct-probe',recipe=recipe)
        mismatches+=actual!=identity
        actual_all.update(bytes.fromhex(actual.matrix_sha))
        n_windows+=len(spec.intervals)
    result[name]={'documents':len(cohort),'windows':n_windows,'mismatches':mismatches,
                  'elapsed_s':round(time.monotonic()-elapsed,4)}
print(json.dumps({'status':'PASS' if not any(r['mismatches'] for r in result.values()) else 'HISTORICAL_MISMATCH',
                  'cohorts':result,'selection':'midpoint strata by token count; 16 READY and 8 partial-only',
                  'aggregate_reconstruction_sha256':actual_all.hexdigest(),'threads':encoder.torch.get_num_threads(),
                  'model_load_s':round(load,4),'peak_rss_kib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss},sort_keys=True),flush=True)
