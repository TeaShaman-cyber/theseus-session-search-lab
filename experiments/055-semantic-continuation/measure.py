"""Compare depth and bounded page continuation on the frozen 053/054 local pool.

Only aggregate metrics leave process. Snapshot lifetime is the experiment.
"""
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import runpy
import sys
import time

from continuation import capture, page, require

HERE = Path(__file__).resolve().parent
prior = runpy.run_path(str(HERE.parent/'054-real-interior-known-item/probe.py'))
DEPTHS=(5,10,20,50)
PAGE_COUNTS=(1,2,4,10)


def source_group(roster,docs,i,score):
    t=roster[i]
    occurrences=[{'session_id':sid,'ordinal':r[0],'message_id':r[1],
                  'role':r[2],'search_class':r[3]} for sid,r in docs[t]]
    return {'source':i,'text':t,'score':float(score),
            'occurrences':occurrences,'occurrence_count':len(occurrences)}


def assess(route,rank,scores,target,roster,docs,binding):
    groups=[source_group(roster,docs,i,scores[i]) for i in rank[:50]]
    start=time.monotonic()
    snapshot=capture(groups,route=route,candidate_budget=50,page_size=5,
                     max_bytes=16384,max_occurrences=256,binding=binding)
    capture_s=time.monotonic()-start
    seen=[]; cursor=None; pages=[]
    start=time.monotonic()
    while True:
        p=page(snapshot,cursor)
        require(p==page(snapshot,cursor),'PAGE_REPLAY')
        require(p['offset']==len(seen),'PAGE_OFFSET')
        require(p['group_bytes']<=16384 and p['returned']<=5,'PAGE_BUDGET')
        require(sum(g['occurrence_count'] for g in p['groups'])<=256,'OCCURRENCE_BUDGET')
        seen.extend(p['groups']);pages.append(p)
        cursor=p['next_cursor']
        if cursor is None:
            break
    page_s=time.monotonic()-start
    require(seen==groups[:len(seen)],'EXACT_PREFIX')
    require(pages[-1]['exhausted']==(len(seen)==len(groups)),'EXHAUSTION')
    outcomes={}
    for depth in DEPTHS:
        prefix=groups[:depth]
        outcomes['depth'+str(depth)]={'hits':int(any(g['source']==target for g in prefix)),
            'groups':len(prefix),'bytes':sum(len(g['text'].encode()) for g in prefix)}
    for n in PAGE_COUNTS:
        prefix=[g for p in pages[:n] for g in p['groups']]
        outcomes['pages'+str(n)]={'hits':int(any(g['source']==target for g in prefix)),
            'groups':len(prefix),'bytes':sum(p['group_bytes'] for p in pages[:n])}
    outcomes['exhausted']={'hits':int(any(g['source']==target for g in seen)),
        'groups':len(seen),'bytes':sum(p['group_bytes'] for p in pages),
        'pages':len(pages),'blocked':int(not pages[-1]['exhausted'])}
    return outcomes, capture_s, page_s


def run(root,model):
    net,tok=prior['model_and_tokenizer'](model)
    docs,records,info,before=prior['prepare'](root,tok)
    roster=sorted(docs,key=lambda t:(len(t),t))
    full=tok([prior['DP']+t for t in roster],truncation=False,verbose=False)['input_ids']
    require(len(roster)==66 and sum(len(t.encode()) for t in roster)==132766
            and sum(len(r)>512 for r in full)==14,'POOL_PARITY')
    queries,excluded=prior['build_queries'](roster,tok,full)
    require(not excluded,'QUERY_EXCLUSIONS')
    cases=[(roster.index(c[6][4]),'natural',0,0,c[5][4],c[1]) for c in records]
    cases.extend(q for q in queries if q[1]=='omitted')
    require(len(cases)==20,'CASE_ROSTER')
    qids=tok(['search_query: '+q[4] for q in cases],truncation=True,max_length=512)['input_ids']
    qv,qt=prior['encode_ids'](net,tok,qids)
    vectors,timing=prior['encode_arm'](net,tok,full,512,32)
    routes={'dense512_32':prior['ranked_dense'](vectors,qv),
            'bm25_or':prior['lexical'](roster,cases,'OR')}
    metrics=defaultdict(Counter)
    times=defaultdict(float)
    for route,results in routes.items():
        for (rank,scores),case in zip(results,cases,strict=True):
            target,kind,_,_,query,_=case
            binding=hashlib.sha256((before+'\n'+query).encode()).hexdigest()
            outcomes,cs,ps=assess(route,rank,scores,target,roster,docs,binding)
            times[route+':capture_s']+=cs
            times[route+':page_and_replay_s']+=ps
            for name,m in outcomes.items():
                metrics[route+':'+kind+':'+name].update(cases=1,**m)
    paths=prior['CorpusPaths'].from_root(root)
    with prior['CorpusMutationLock'](paths,'continuation-pilot-final'):
        require(prior['sha'](paths.db)==before,'SOURCE_CHANGED')
    return {'status':'MEASURED','scope':'same 053/054 closed local pool; research in-process paging',
            'cases':dict(Counter(c[1] for c in cases)),'pool_texts':len(roster),
            'source_readbacks':info['pool_occurrence_readbacks'],'source_unchanged':True,
            'lock_released':not paths.mutation_lock.exists(),'rank_audits':len(cases),
            'candidate_budget':50,'page_size':5,'page_group_bytes':16384,'page_occurrences':256,
            'query_encoding':qt,'document_encoding':timing,
            'metrics':{k:dict(v) for k,v in metrics.items()},
            'page_timings_s':{k:round(v,6) for k,v in times.items()},
            'exact_prefix_and_replay_verified':True,
            'continuation_inference_or_backend_calls':0}


if __name__=='__main__':
    print(json.dumps(run(*map(Path,sys.argv[1:3])),sort_keys=True,indent=2))
