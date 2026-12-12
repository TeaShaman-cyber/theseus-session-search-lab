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

old_tail=prior.keys[11072:11136]
texts={k:t for k,t in zip(captured.keys,captured.texts,strict=True) if k in old_tail}
del captured
index=_index_from_env()
original=index.transport
def read_only(method,path,body):
    assert (method,path) in [('GET',''),('POST','/points?consistency=all')]
    return original(method,path,body)
index.transport=read_only
index._check_collection()
encoder=_encoder_from_env()
specs={k:DocumentSpec.from_text(encoder.tokenizer,texts[k]) for k in old_tail if k in texts}
expected={k:known.get(k,MatrixIdentity(specs[k],'0'*64)) for k in specs}
rows={}
for group in _batches(list(expected),expected):
    rows.update(index._read(group))
counts=Counter()
anomalies=[]
target_positions={k:i for i,k in enumerate(plan.keys) if k in specs}
for k in specs:
    row=rows.get(k)
    if row is None:
        counts['absent']+=1
        continue
    members=row['payload']['generations']
    stored=MatrixIdentity(specs[k],row['payload']['matrix_sha'])
    verify_matrix(row,stored,members[0])
    if k in known:
        assert stored==known[k]
        counts['known_exact']+=1
    elif members==[prior_doc['generation']]:
        _,computed=_encode_point(k,texts[k],doc['generation'],encoder)
        counts['old_uncommitted_exact' if stored==computed else 'old_uncommitted_conflict']+=1
        anomalies.append({'old_position_zero_based':prior.keys.index(k),'target_position_zero_based':target_positions[k],'exact_new_identity':stored==computed})
    else:
        counts['other_existing_membership']+=1
print(json.dumps({'status':'TAIL_DIAGNOSIS','old_tail_positions':len(old_tail),'in_target':len(specs),'counts':dict(counts),'uncommitted_positions':anomalies},sort_keys=True),flush=True)
