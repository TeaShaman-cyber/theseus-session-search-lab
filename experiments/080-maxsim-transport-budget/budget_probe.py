"""One-pass budget from accepted private metadata and aggregate measurements."""
import argparse
import json
import math
from pathlib import Path
from session_search.maxsim_cloud_refresh import validate_plan
from session_search.maxsim_manifest import validate_saved_manifest, _read, SCHEMA
from session_search.maxsim_operator import _ready_record, _load_checkpoint, STAGE_BATCH_SIZE, _merge_known, CHECKPOINT_SCHEMA
from session_search.maxsim_neon_metadata import canonical_body
from session_search.user2_windows import WINDOW_RECIPE

def run(args):
    target_doc=_read(args.target_plan)
    prior_doc=_read(args.prior_plan)
    target,_,_=validate_plan(target_doc,target_doc['plan_sha256'])
    prior,_,_=validate_plan(prior_doc,prior_doc['plan_sha256'])
    keys=set(target.keys)
    selected=[]
    for p in args.receipts.glob('maxsim-encoded-*.json'):
        doc=_read(p)
        g=doc['generation']
        validated=validate_saved_manifest(doc,g)
        ready=_read(args.receipts/f'maxsim-ready-{g}.json')
        assert ready==_ready_record(doc)
        if len(validated)==args.ready_count:
            selected.append(({k:v for k,v in validated.items() if k in keys},len(canonical_body(doc))+len(canonical_body(ready))))
    assert len(selected)==1
    known,ready_bytes=selected[0]
    partial_bytes=0
    partial={}
    g=prior_doc['generation']
    names={p.name for p in args.receipts.glob(f'maxsim-stage-{g}-*.json')}
    for start in range(0,len(prior.keys),STAGE_BATCH_SIZE):
        p=args.receipts/f'maxsim-stage-{g}-{start}.json'
        if not p.exists():
            break
        partial.update(_load_checkpoint(p,g,start,prior.keys[start:start+STAGE_BATCH_SIZE]))
        partial_bytes+=len(canonical_body(_read(p)))
    assert len(names)==math.ceil(len(partial)/STAGE_BATCH_SIZE)
    _merge_known(known,{k:v for k,v in partial.items() if k in keys})
    assert 0<=args.stopped_prefix<=len(target.keys) and args.stopped_prefix%STAGE_BATCH_SIZE==0
    prefix=set(target.keys[:args.stopped_prefix])
    known_remaining_windows=sum(len(v.spec.intervals) for k,v in known.items() if k not in prefix)
    new_remaining_documents=len(keys)-len(known)-len(prefix-set(known))
    w=json.loads(args.windows.read_text())
    assert w['status']=='PASS' and w['distinct']==len(keys)
    max_token=w['max_body_tokens']
    total_windows=w['windows']
    unknown_windows=total_windows-sum(len(v.spec.intervals) for v in known.values())
    new_remaining_windows_upper=unknown_windows-len(prefix-set(known))
    row={'text_sha':'0'*64,'matrix_sha':'0'*64,'token_count':max_token}
    def ck_bytes(start,n):
        return len(canonical_body({'schema':CHECKPOINT_SCHEMA,'generation':'0'*64,'start':start,'rows':[row]*n,'sha256':'0'*64}))
    restore_target_upper=sum(ck_bytes(i,STAGE_BATCH_SIZE) for i in range(0,args.stopped_prefix,STAGE_BATCH_SIZE))
    new_ck_upper=sum(ck_bytes(i,min(STAGE_BATCH_SIZE,len(keys)-i)) for i in range(args.stopped_prefix,len(keys),STAGE_BATCH_SIZE))
    manifest_upper=len(canonical_body({'schema':SCHEMA,'status':'ENCODED_ROSTER','recipe':WINDOW_RECIPE,'source':target.source,'generation':'0'*64,'rows':[row]*len(keys),'manifest_sha':'0'*64}))
    fixed_restore=len(canonical_body(target_doc))+len(canonical_body(prior_doc))+ready_bytes+partial_bytes
    metadata_rx=fixed_restore+restore_target_upper+new_ck_upper+manifest_upper
    metadata_tx=new_ck_upper+manifest_upper
    sample=json.loads(args.wire.read_text())
    per_window=math.ceil(max(sample['put_json_bytes'],sample['read_json_bytes'])/sample['windows'])
    normal_reads=known_remaining_windows+2*total_windows
    max_reads=3*total_windows
    normal_body=per_window*(normal_reads+new_remaining_windows_upper)
    all_repair_body=per_window*(max_reads+total_windows)
    return {'status':'PASS','scope':'one continuous run; planning arithmetic, not billed bytes','documents_remaining':len(keys)-len(prefix),'new_remaining_documents':new_remaining_documents,'known_remaining_windows':known_remaining_windows,'new_remaining_windows_upper':new_remaining_windows_upper,'metadata_fixed_restore_bytes':fixed_restore,'metadata_current_checkpoint_upper_bytes':restore_target_upper,'metadata_new_checkpoints_upper_bytes':new_ck_upper,'metadata_final_manifest_upper_bytes':manifest_upper,'metadata_logical_rx_upper_bytes':metadata_rx,'metadata_logical_tx_upper_bytes':metadata_tx,'qdrant_planning_bytes_per_window':per_window,'qdrant_nominal_vector_body_bytes':normal_body,'qdrant_all_repair_scenario_vector_body_bytes':all_repair_body,'qdrant_all_repair_plus_25pct':math.ceil(all_repair_body*1.25),'qdrant_scope':'sample-derived, includes full extra verification, excludes variable control/payload overhead and retries; reserve is not a hard bound','source_remote_text_bytes':0,'source_note':'only if explicitly bound accepted local snapshot is used'}

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('target_plan','prior_plan','receipts','windows','wire'):
        parser.add_argument(name,type=Path)
    parser.add_argument('--stopped-prefix',type=int,required=True)
    parser.add_argument('--ready-count',type=int,required=True)
    print(json.dumps(run(parser.parse_args()),sort_keys=True))
