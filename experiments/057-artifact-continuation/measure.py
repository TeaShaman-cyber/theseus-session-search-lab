"""Compare current-bound page readback and historical selected-artifact readback."""
import hashlib
import json
from pathlib import Path
import runpy
import statistics
import sys
import tempfile
import time

from artifact_reader import bind_links, historical_page, ref_key
from compact import freeze, publish, require, live
from source_adapter import verified_binding, read_local

HERE=Path(__file__).resolve().parent
prior=runpy.run_path(str(HERE.parent/'055-semantic-continuation/measure.py'))


def run(root,model):
    donor=prior['prior']
    bound=verified_binding(root)
    net,tok=donor['model_and_tokenizer'](model)
    docs,records,info,before=donor['prepare'](root,tok)
    roster=sorted(docs,key=lambda t:(len(t),t))
    full=tok([donor['DP']+t for t in roster],truncation=False,verbose=False)['input_ids']
    require(len(roster)==66 and sum(len(t.encode()) for t in roster)==132766
            and sum(len(r)>512 for r in full)==14,'POOL_PARITY')
    query=records[0][5][4]
    qids=tok(['search_query: '+query],truncation=True,max_length=512)['input_ids']
    qv,_=donor['encode_ids'](net,tok,qids)
    vectors,_=donor['encode_arm'](net,tok,full,512,32)
    rank,scores=donor['ranked_dense'](vectors,qv)[0]
    groups=[prior['source_group'](roster,docs,i,scores[i]) for i in rank[:50]]
    require(verified_binding(root)==bound,'SOURCE_CHANGED')
    links,capture=bind_links(root,groups,bound)
    require(set(links)=={ref_key(r) for g in groups for r in g['occurrences']},'LINK_ROSTER')
    doc=freeze(groups,route='dense512_32',candidate_budget=50,page_size=5,
               max_bytes=16384,max_occurrences=256,binding=bound,
               query_ref=hashlib.sha256(query.encode()).hexdigest(),now=int(time.time()))
    observed=[]
    seen=[]
    with tempfile.TemporaryDirectory(prefix='ss057-') as scratch:
        path=Path(scratch)/'snapshot.json'
        publish(path,doc)
        cursor=None
        while True:
            # Alternate execution order to avoid a fixed cold/warm advantage.
            if len(observed)%2==0:
                strict,st=read_local(root,path,cursor)
                hist,ht=historical_page(root,doc,cursor,links)
            else:
                hist,ht=historical_page(root,doc,cursor,links)
                strict,st=read_local(root,path,cursor)
            require(hist.pop('evidence_scope')=='CAPTURED_ARTIFACT_READBACK','EVIDENCE_SCOPE')
            require(hist==strict,'PAGE_PARITY')
            require(hist['exhausted'] or hist['next_cursor'] is not None,'BLOCKED')
            observed.append({'strict':st,'historical':ht,'groups':hist['returned'],
                             'occurrences':sum(g['occurrence_count'] for g in hist['groups'])})
            seen.extend(hist['groups'])
            cursor=hist['next_cursor']
            if cursor is None:
                break
        require(seen==groups,'ROSTER_PARITY')
    require(not path.exists() and not path.parent.exists(),'CLEANUP')
    paths=donor['CorpusPaths'].from_root(root)
    require(verified_binding(root)==bound and donor['sha'](paths.db)==before,'SOURCE_CHANGED')
    return {'status':'MEASURED','scope':'one frozen natural query, historical captured artifacts vs strict current-byte equality; local in-process comparison',
            'pool_texts':len(roster),'groups':len(groups),'occurrences':len(links),
            'selected_distinct_artifacts':len({v['artifact_sha256'] for v in links.values()}),
            'max_selected_artifact_bytes':max(v['size_bytes'] for v in links.values()),
            'capture':capture,'pages':len(observed),'per_page':observed,
            'historical_total_normalizations':sum(x['historical']['normalizations'] for x in observed),
            'historical_total_artifact_bytes':sum(x['historical']['artifact_bytes'] for x in observed),
            'median_strict_locked_s':statistics.median(x['strict']['total_s'] for x in observed),
            'median_historical_wall_s':statistics.median(x['historical']['wall_s'] for x in observed),
            'exact_group_and_page_parity':True,'source_unchanged':True,
            'lock_released':not paths.mutation_lock.exists(),'temporary_snapshot_removed':True,
            'historical_current_projection_verified':False,
            'continuation_inference_or_ranking_calls':0}


if __name__=='__main__':
    try:
        print(json.dumps(run(*map(Path,sys.argv[1:3])),sort_keys=True,indent=2))
    except (ValueError,RuntimeError,OSError) as exc:
        # Never put private source ids or paths in the research receipt.
        code=str(exc)
        print(json.dumps({'status':'BLOCKED','error_class':type(exc).__name__,
                          'code':code if code.isascii() and code.isupper() and len(code)<80 and code.replace('_','').isalnum() else 'SOURCE_READ_FAILED'}))
        raise SystemExit(1) from None
