"""Real local compact-roster comparison. Only aggregate receipt leaves process."""
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time

from compact import freeze, publish, encoded, require, TTL
from source_adapter import verified_binding

HERE=Path(__file__).resolve().parent
prior=runpy.run_path(str(HERE.parent/'055-semantic-continuation/measure.py'))


def child(root,path,cursor):
    start=time.monotonic()
    proc=subprocess.run([sys.executable,str(HERE/'worker.py')],
                        input=encoded({'root':str(root),'path':str(path),'cursor':cursor}),
                        stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=45,check=False)
    require(proc.returncode==0,'PAGE_PROCESS_FAILED')
    result=json.loads(proc.stdout)
    return result['page'],result['timing'],time.monotonic()-start


def run(root,model):
    donor=prior['prior']
    binding=verified_binding(root)
    net,tok=donor['model_and_tokenizer'](model)
    docs,records,info,before=donor['prepare'](root,tok)
    roster=sorted(docs,key=lambda t:(len(t),t))
    full=tok([donor['DP']+t for t in roster],truncation=False,verbose=False)['input_ids']
    require(len(roster)==66 and sum(len(t.encode()) for t in roster)==132766
            and sum(len(r)>512 for r in full)==14,'POOL_PARITY')
    query=records[0][5][4]
    target=roster.index(records[0][6][4])
    qids=tok(['search_query: '+query],truncation=True,max_length=512)['input_ids']
    qv,qt=donor['encode_ids'](net,tok,qids)
    vectors,timing=donor['encode_arm'](net,tok,full,512,32)
    rank,scores=donor['ranked_dense'](vectors,qv)[0]
    groups=[prior['source_group'](roster,docs,i,scores[i]) for i in rank[:50]]
    require(verified_binding(root)==binding,'SOURCE_CHANGED')
    query_ref=hashlib.sha256(query.encode()).hexdigest()
    reference=prior['capture'](groups,route='dense512_32',candidate_budget=50,
                               page_size=5,max_bytes=16384,max_occurrences=256,binding=binding)
    doc=freeze(groups,route='dense512_32',candidate_budget=50,page_size=5,max_bytes=16384,
               max_occurrences=256,binding=binding,query_ref=query_ref,now=int(time.time()))
    full_bytes=len(encoded({'groups':groups,'binding':binding,'query_ref':query_ref,
                            'created_at':doc['created_at'],'expires_at':doc['expires_at'],
                            'route':doc['route'],'candidate_budget':50,'page_size':5,
                            'max_bytes':16384,'max_occurrences':256,
                            'starts':doc['starts'],'ends':doc['ends'],'sha256':'0'*64}))
    # No private snapshot stays on disk beyond this disposable experiment.
    with tempfile.TemporaryDirectory(prefix='ss056-') as scratch:
        path=Path(scratch)/'snapshot.json'
        publish(path,doc)
        compact_bytes=path.stat().st_size
        cursor=None; ref_cursor=None; seen=[]; times=[]
        while True:
            result,t,wall=child(root,path,cursor)
            expected=prior['page'](reference,ref_cursor)
            require({k:v for k,v in result.items() if k!='next_cursor'}==
                    {k:v for k,v in expected.items() if k!='next_cursor'},'PAGE_PARITY')
            require(result['exhausted'] or result['next_cursor'] is not None,'BLOCKED')
            seen.extend(result['groups'])
            times.append({**t,'process_wall_s':round(wall,6)})
            if cursor is None:
                replay,_,_=child(root,path,cursor)
                require(replay==result,'REPLAY')
            cursor=result['next_cursor'];ref_cursor=expected['next_cursor']
            if cursor is None:break
        require(seen==groups,'ROSTER_PARITY')
    require(not path.exists() and not path.parent.exists(),'CLEANUP')
    paths=donor['CorpusPaths'].from_root(root)
    with donor['CorpusMutationLock'](paths,'compact-final'):
        require(donor['sha'](paths.db)==before,'SOURCE_CHANGED')
    require(verified_binding(root)==binding,'SOURCE_CHANGED')
    return {'status':'MEASURED','scope':'one frozen natural query from 053/055, local closed pool',
            'pool_texts':len(roster),'source_readbacks_at_capture':info['pool_occurrence_readbacks'],
            'captured_groups':len(groups),'pages':len(times),'independent_process_calls':len(times)+1,
            'full_group_snapshot_bytes':full_bytes,'compact_snapshot_bytes':compact_bytes,
            'reduction_pct':round(100*(1-compact_bytes/full_bytes),2),
            'ttl_s':TTL,'group_and_page_parity':True,'first_page_replay':True,
            'target_in_first_page':target in rank[:reference.ends[0]],
            'source_unchanged':True,'lock_released':not paths.mutation_lock.exists(),
            'temporary_snapshot_removed':True,'continuation_inference_calls':0,
            'continuation_ranking_calls':0,'continuation_backend_calls':0,
            'per_page':times,'query_encoding':qt,'document_encoding':timing}


if __name__=='__main__':
    print(json.dumps(run(*map(Path,sys.argv[1:3])),sort_keys=True,indent=2))
