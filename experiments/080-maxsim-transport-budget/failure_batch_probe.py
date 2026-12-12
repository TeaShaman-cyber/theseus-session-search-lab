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
start=23872
batch=plan.keys[start:start+64]
texts=dict(zip(batch,captured.texts[start:start+64],strict=True))
del captured
index=_index_from_env()
original=index.transport
def read_only(method,path,body):
    assert (method,path) in [('GET',''),('POST','/points?consistency=all')]
    return original(method,path,body)
index.transport=read_only
index._check_collection()
encoder=_encoder_from_env()
specs={k:DocumentSpec.from_text(encoder.tokenizer,texts[k]) for k in batch}
expected={k:known.get(k,MatrixIdentity(specs[k],'0'*64)) for k in batch}
rows={}
for group in _batches(batch,expected):
    rows.update(index._read(group))
counts=Counter()
details=[]
for offset,key in enumerate(batch,start):
    prior_identity=known.get(key)
    row=rows.get(key)
    status='unknown'
    if row is None:
        if prior_identity is None:
            status='new_absent_expected'
        else:
            assert specs[key]==prior_identity.spec
            try:
                _encode_point(key,texts[key],doc['generation'],encoder,prior_identity)
            except ValueError as exc:
                if str(exc)!='MATRIX_DIGEST':raise
                status='prior_absent_reconstruction_mismatch'
            else:status='prior_absent_exact_reconstruction'
    else:
        payload=row.get('payload',{})
        payload_identity=MatrixIdentity(specs[key],payload['matrix_sha'])
        try:
            verify_matrix(row,payload_identity,payload['generations'][0])
        except ValueError as exc:
            status='stored_self_verification_'+str(exc)
        else:
            if prior_identity is None:
                _,computed=_encode_point(key,texts[key],doc['generation'],encoder)
                status='uncheckpointed_existing_exact' if computed==payload_identity else 'uncheckpointed_existing_conflict'
            elif prior_identity==payload_identity:
                status='prior_present_exact'
            else:
                status='prior_present_conflicts_receipt'
    counts[status]+=1
    if status not in ('new_absent_expected','prior_present_exact','uncheckpointed_existing_exact'):
        details.append({'position_zero_based':offset,'category':status,'windows':len(specs[key].intervals)})
print(json.dumps({'status':'READ_ONLY_DIAGNOSIS','start':start,'positions':len(batch),'counts':dict(counts),'anomalies':details},sort_keys=True),flush=True)
