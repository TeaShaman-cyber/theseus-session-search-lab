"""Paired cross-process comparison on the same local frozen 056/057 query."""
import hashlib
import json
from pathlib import Path
import runpy
import statistics
import subprocess
import sys
import tempfile
import time

from historical import freeze_historical, publish, encoded, require, ref_key
from artifact_reader import bind_links
from source_adapter import verified_binding
from compact import freeze

HERE=Path(__file__).resolve().parent
prior=runpy.run_path(str(HERE.parent/'055-semantic-continuation/measure.py'))


def child(root,path,cursor,worker):
    start=time.monotonic()
    proc=subprocess.run([sys.executable,str(worker)],input=encoded({'root':str(root),'path':str(path),'cursor':cursor}),stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=45,check=False)
    require(proc.returncode==0,'PAGE_PROCESS_FAILED')
    response=json.loads(proc.stdout)
    return response['page'],response['timing'],time.monotonic()-start


def run(root,model):
    donor=prior['prior'];bound=verified_binding(root)
    net,tok=donor['model_and_tokenizer'](model)
    docs,records,info,before=donor['prepare'](root,tok)
    roster=sorted(docs,key=lambda t:(len(t),t))
    full=tok([donor['DP']+t for t in roster],truncation=False,verbose=False)['input_ids']
    require(len(roster)==66 and sum(len(t.encode()) for t in roster)==132766 and sum(len(r)>512 for r in full)==14,'POOL_PARITY')
    query=records[0][5][4]
    qids=tok(['search_query: '+query],truncation=True,max_length=512)['input_ids']
    qv,_=donor['encode_ids'](net,tok,qids)
    vectors,_=donor['encode_arm'](net,tok,full,512,32)
    rank,scores=donor['ranked_dense'](vectors,qv)[0]
    groups=[prior['source_group'](roster,docs,i,scores[i]) for i in rank[:50]]
    require(verified_binding(root)==bound,'SOURCE_CHANGED')
    links,capture=bind_links(root,groups,bound)
    require(set(links)=={ref_key(r) for g in groups for r in g['occurrences']},'LINK_ROSTER')
    options=dict(route='dense512_32',candidate_budget=50,page_size=5,max_bytes=16384,max_occurrences=256,binding=bound,query_ref=hashlib.sha256(query.encode()).hexdigest(),now=int(time.time()))
    strict=freeze(groups,**options);historical=freeze_historical(root,groups,links,**options)
    reference=prior['capture'](groups,route='dense512_32',candidate_budget=50,page_size=5,max_bytes=16384,max_occurrences=256,binding=bound)
    full_bytes=len(encoded({'groups':groups,'binding':bound,'query_ref':options['query_ref'],'created_at':strict['created_at'],'expires_at':strict['expires_at'],'route':strict['route'],'candidate_budget':50,'page_size':5,'max_bytes':16384,'max_occurrences':256,'starts':strict['starts'],'ends':strict['ends'],'sha256':'0'*64}))
    measurements=[];seen=[]
    with tempfile.TemporaryDirectory(prefix='ss058-') as scratch:
        s=Path(scratch)/'strict.json';h=Path(scratch)/'historical.json'
        publish(s,strict);publish(h,historical)
        sizes={'full_group_serialized':full_bytes,'strict_compact':s.stat().st_size,'historical_compact':h.stat().st_size}
        sc=hc=rc=None
        while True:
            if len(measurements)%2==0:
                sp,st,sw=child(root,s,sc,HERE.parent/'056-compact-continuation/worker.py')
                hp,ht,hw=child(root,h,hc,HERE/'worker.py')
            else:
                hp,ht,hw=child(root,h,hc,HERE/'worker.py')
                sp,st,sw=child(root,s,sc,HERE.parent/'056-compact-continuation/worker.py')
            require(hp['evidence_scope']=='CAPTURED_ARTIFACT_READBACK','SCOPE')
            expected=prior['page'](reference,rc)
            def payload(p):return {k:v for k,v in p.items() if k not in ('next_cursor','evidence_scope')}
            require(payload(hp)==payload(sp)==payload(expected),'PAGE_PARITY')
            if not measurements:
                replay,_,_=child(root,h,hc,HERE/'worker.py');require(replay==hp,'REPLAY')
            seen.extend(hp['groups']);measurements.append({'strict':{**st,'process_wall_s':round(sw,6)},'historical':{**ht,'process_wall_s':round(hw,6)},'groups':hp['returned']})
            sc=sp['next_cursor'];hc=hp['next_cursor'];rc=expected['next_cursor']
            require((sc is None)==(hc is None)==(rc is None),'CURSOR_PARITY')
            if hc is None:break
        require(seen==groups,'ROSTER_PARITY')
    require(not Path(scratch).exists(),'CLEANUP')
    paths=donor['CorpusPaths'].from_root(root)
    require(verified_binding(root)==bound and donor['sha'](paths.db)==before,'SOURCE_CHANGED')
    return {'status':'MEASURED','scope':'one frozen real query, paired independent local processes, historical vs strict assurance scopes',
            'pool_texts':len(roster),'groups':len(groups),'occurrences':len(links),'pages':len(measurements),
            'independent_process_calls':2*len(measurements)+1,'snapshot_bytes':sizes,'capture':capture,
            'per_page':measurements,'first_page_replay':True,'exact_page_parity_except_scope_and_cursor':True,
            'median_strict_process_s':statistics.median(m['strict']['process_wall_s'] for m in measurements),
            'median_historical_process_s':statistics.median(m['historical']['process_wall_s'] for m in measurements),
            'historical_total_artifact_bytes':sum(m['historical']['artifact_bytes'] for m in measurements),
            'source_unchanged':True,'lock_released':not paths.mutation_lock.exists(),'temporary_snapshots_removed':True,
            'continuation_inference_ranking_backend_calls':0}

if __name__=='__main__':
    try:print(json.dumps(run(*map(Path,sys.argv[1:3])),sort_keys=True,indent=2))
    except (ValueError,RuntimeError,OSError) as exc:
        code=str(exc)
        print(json.dumps({'status':'BLOCKED','error_class':type(exc).__name__,'code':code if code.isascii() and code.isupper() and len(code)<80 and code.replace('_','').isalnum() else 'SOURCE_READ_FAILED'}));raise SystemExit(1) from None
