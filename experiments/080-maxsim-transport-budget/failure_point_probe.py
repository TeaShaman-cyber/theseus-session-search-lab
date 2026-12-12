"""Read-only diagnosis of first uncommitted checkpoint, no private point IDs emitted."""
import json
from collections import Counter
from pathlib import Path
from contextlib import closing
from session_search.maxsim_cloud_refresh import validate_plan
from session_search.maxsim_manifest import validate_saved_manifest, _read
from session_search.maxsim_operator import _ready_record, _load_checkpoint, _merge_known, STAGE_BATCH_SIZE, _encode_point
from session_search.semantic_generation import _build_plan, _readonly, ELIGIBLE
from session_search.maxsim_cli import _index_from_env, _encoder_from_env
from session_search.maxsim_index import _batches
from session_search.maxsim_matrix import DocumentSpec, MatrixIdentity, verify_matrix, _matrix_digest

doc=_read(Path('/qualified-plan.json'))
plan,_,_=validate_plan(doc,doc['plan_sha256'])
prior_doc=_read(Path('/prior-plan.json'))
prior,_,_=validate_plan(prior_doc,prior_doc['plan_sha256'])
receipts=Path('/receipts')
keys=set(plan.keys)
ready=[]
for p in receipts.glob('maxsim-encoded-*.json'):
    record=_read(p)
    g=record['generation']
    known=validate_saved_manifest(record,g)
    assert _read(receipts/f'maxsim-ready-{g}.json')==_ready_record(record)
    if len(known)==44788:
        ready.append({k:v for k,v in known.items() if k in keys})
assert len(ready)==1
known=ready[0]
partial={}
g=prior_doc['generation']
names={p.name for p in receipts.glob(f'maxsim-stage-{g}-*.json')}
for start in range(0,len(prior.keys),STAGE_BATCH_SIZE):
    name=f'maxsim-stage-{g}-{start}.json'
    if name not in names:break
    partial.update(_load_checkpoint(receipts/name,g,start,prior.keys[start:start+STAGE_BATCH_SIZE]))
assert len(names)==173
assert len(partial)==11072
_merge_known(known,{k:v for k,v in partial.items() if k in keys})
assert len(known)==46380
with closing(_readonly('/corpus/corpus.sqlite3')) as db:
    rows=db.execute('SELECT m.session_id,s.title AS session_title,s.coverage_state AS session_coverage,s.coverage_reason AS session_coverage_reason,m.ordinal,m.message_id,m.local_identity,m.canonical_message_sha256,m.role,m.content_type,m.search_class,m.create_time,m.provider_order,m.text FROM messages m JOIN sessions s ON s.session_id=m.session_id WHERE '+ELIGIBLE+' ORDER BY m.session_id,m.ordinal,m.local_identity')
    captured=_build_plan(plan.source['accepted_set_sha256'],rows)
assert captured.receipt()==plan.receipt() and captured.keys==plan.keys

start=23929
key=plan.keys[start]
text=captured.texts[start]
del captured
index=_index_from_env()
original=index.transport
def read_only(method,path,body):
    assert (method,path) in [('GET',''),('POST','/points?consistency=all')]
    return original(method,path,body)
index.transport=read_only
row=index._read([key])[key]
encoder=_encoder_from_env()
point,identity=_encode_point(key,text,doc['generation'],encoder)
stored=MatrixIdentity(identity.spec,row['payload']['matrix_sha'])
verify_matrix(row,stored,row['payload']['generations'][0])
known_generations={}
for p in receipts.glob('maxsim-encoded-*.json'):
    record=_read(p)
    known_generations[record['generation']]='full_ready' if len(record['rows'])==44788 else 'pilot_ready'
known_generations[prior_doc['generation']]='previous_partial'
known_generations[doc['generation']]='current_target'
from session_search.qdrant_index import canonical
from math import fsum,sqrt
a=canonical(row['vector'][0])
b=canonical(point['vector'][0])
print(json.dumps({'status':'POINT_DIAGNOSIS','position_zero_based':start,
    'memberships':[known_generations.get(g,'other_generation') for g in row['payload']['generations']],
    'member_count':len(row['payload']['generations']),
    'old_self_verified':True,'identity_equal':identity==stored,
    'component_count':len(a),'different_components':sum(x!=y for x,y in zip(a,b,strict=True)),
    'max_abs_delta':max(abs(x-y) for x,y in zip(a,b,strict=True)),
    'l2_delta':sqrt(fsum((x-y)**2 for x,y in zip(a,b,strict=True))),
    'cosine':fsum(x*y for x,y in zip(a,b,strict=True))/sqrt(fsum(x*x for x in a)*fsum(y*y for y in b))},sort_keys=True),flush=True)
