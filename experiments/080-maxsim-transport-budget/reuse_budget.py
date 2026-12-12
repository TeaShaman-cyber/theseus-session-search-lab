"""Aggregate exact historical receipt reuse; no vector data or text leaves host."""
from pathlib import Path
import json
import argparse
from session_search.maxsim_cloud_refresh import validate_plan
from session_search.maxsim_manifest import validate_saved_manifest, _read
from session_search.maxsim_operator import _ready_record, _load_checkpoint, STAGE_BATCH_SIZE, _merge_known

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('target_plan',type=Path)
parser.add_argument('prior_plan',type=Path)
parser.add_argument('receipts',type=Path)
parser.add_argument('window_result',type=Path)
parser.add_argument('--stopped-prefix',type=int,required=True)
parser.add_argument('--ready-count',type=int,required=True)
args=parser.parse_args()
receipts=args.receipts
target_doc=_read(args.target_plan)
target,_,_=validate_plan(target_doc,target_doc['plan_sha256'])
prior_doc=_read(args.prior_plan)
prior,_,_=validate_plan(prior_doc,prior_doc['plan_sha256'])
target_set=set(target.keys)
selected=[]
for p in sorted(receipts.glob('maxsim-encoded-*.json')):
    doc=_read(p)
    g=doc['generation']
    known=validate_saved_manifest(doc,g)
    assert _read(receipts/f'maxsim-ready-{g}.json')==_ready_record(doc)
    if len(known)==args.ready_count:
        selected.append(known)
assert len(selected)==1
known={k:v for k,v in selected[0].items() if k in target_set}
initial=len(known)
g=prior_doc['generation']
names={p.name for p in receipts.glob(f'maxsim-stage-{g}-*.json')}
partial={}
for start in range(0,len(prior.keys),STAGE_BATCH_SIZE):
    name=f'maxsim-stage-{g}-{start}.json'
    if name not in names:
        break
    partial.update(_load_checkpoint(receipts/name,g,start,prior.keys[start:start+STAGE_BATCH_SIZE]))
assert len(names)==(len(partial)+STAGE_BATCH_SIZE-1)//STAGE_BATCH_SIZE
_merge_known(known,{k:v for k,v in partial.items() if k in target_set})
# Full tokenization result of exact same plan, verified separately.
report=json.loads(args.window_result.read_text())
assert report['status']=='PASS' and report['distinct']==len(target.keys)
known_windows=sum(len(v.spec.intervals) for v in known.values())
stage_prefix=args.stopped_prefix
assert 0<=stage_prefix<=len(target.keys)
prefix=set(target.keys[:stage_prefix])
overlap=len(prefix&set(known))
unknown_before=len(target.keys)-len(known)
result={'status':'PASS','historical_ready_intersection':initial,'historical_checkpoints':len(names),'historical_partial_positions':len(partial),'additional_reuse':len(known)-initial,'total_known_identity':len(known),'known_windows':known_windows,'windows_without_prior_identity':report['windows']-known_windows,'documents_without_prior_identity':unknown_before,'raw_bytes_without_prior_identity':(report['windows']-known_windows)*384*4,'stopped_prefix_count':stage_prefix,'stopped_prefix_overlap_known':overlap,'stopped_prefix_new_identity':stage_prefix-overlap,'remaining_without_historical_or_staged_identity':unknown_before-(stage_prefix-overlap),'scope':'local validated prior READY + historical partial receipts; no live Qdrant verification'}
print(json.dumps(result,sort_keys=True))
