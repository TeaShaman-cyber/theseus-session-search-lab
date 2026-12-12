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

import os
import hashlib
from orphan_recovery import recover_orphans
positions=(23929,23958,23987,24002,24008)
old_positions=(11076,11086,11100,11107,11111)
assert [plan.keys[i] for i in positions]==[prior.keys[i] for i in old_positions]
committed=set(known)|set(plan.keys[:23872])
for p in receipts.glob('maxsim-encoded-*.json'):
    record=_read(p)
    g=record['generation']
    validated=validate_saved_manifest(record,g)
    assert _read(receipts/f'maxsim-ready-{g}.json')==_ready_record(record)
    committed.update(validated)
selected=[plan.keys[i] for i in positions]
assert not set(selected).intersection(committed)
texts={plan.keys[i]:captured.texts[i] for i in positions}
del captured
encoder=_encoder_from_env()
index=_index_from_env()
index._check_collection()
items=[]
for key in selected:
    point,identity=_encode_point(key,texts[key],doc['generation'],encoder)
    again,identity_again=_encode_point(key,texts[key],doc['generation'],encoder)
    assert identity==identity_again and point==again
    items.append((identity,point))
original=index.transport
from session_search.maxsim_matrix import matrix_point_id
allowed_ids={matrix_point_id(k) for k in selected}
def constrained(method,path,body):
    if (method,path)==('POST','/points?consistency=all'):
        assert set(body['ids'])<=allowed_ids
    elif (method,path)==('PUT','/points?wait=true&ordering=strong'):
        assert {p['id'] for p in body['points']}==allowed_ids
    else:raise ValueError('RECOVERY_TRANSPORT_SCOPE')
    return original(method,path,body)
index.transport=constrained
def archive(rows):
    record={'old_generation':prior_doc['generation'],'target_generation':doc['generation'],
            'positions':list(positions),'old_positions':list(old_positions),
            'old_rows':rows,'new_points':[point for _,point in items]}
    raw=json.dumps(record,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    path=Path('/archive/original-and-replacement.private.json')
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'wb') as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    dirfd=os.open(path.parent,os.O_DIRECTORY)
    try:os.fsync(dirfd)
    finally:os.close(dirfd)
    assert path.read_bytes()==raw
    print(json.dumps({'status':'ARCHIVE_VERIFIED','count':len(rows),'bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest()}),flush=True)
count=recover_orphans(index,prior_doc['generation'],doc['generation'],items,committed,archive)
print(json.dumps({'status':'REPLACEMENT_VERIFIED','count':count,'positions':list(positions),'double_encoding_exact':True},sort_keys=True),flush=True)
