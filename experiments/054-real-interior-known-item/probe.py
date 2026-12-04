"""Real source-excerpt known-item diagnostic; all raw data stays local in memory."""
from collections import Counter, defaultdict
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"053-real-message-windows"))
from probe import (prepare, model_and_tokenizer, encode_ids, encode_arm,
                   bounded_prefix, scalar_dot, lang, sha, require, BUDGETS,
                   CorpusPaths, CorpusMutationLock, fts_query)
from boundary_probe import representation, complete_fact
from session_search.search import fts_tokens

ARMS=((512,None),(256,32),(512,32),(1024,64))
HEAD_BODY=505
WIDTH=24
DP='search_document: '


def positions(length):
    return {'head':(HEAD_BODY-WIDTH)//2,
            'omitted':HEAD_BODY+(length-HEAD_BODY-WIDTH)//2}


def unique_span(text, others, offsets, start, end, head_end, omitted):
    if start<0 or end>len(offsets) or end-start!=WIDTH:
        return None,'SPAN_TOO_SHORT'
    selected=offsets[start:end]
    if any(a<len(DP) or b<=a or b>len(DP)+len(text) for a,b in selected):
        return None,'OFFSET_INVALID'
    if any(a>c or b>d for (a,b),(c,d) in zip(selected,selected[1:])):
        return None,'OFFSET_ORDER'
    left=selected[0][0]-len(DP)
    right=selected[-1][1]-len(DP)
    excerpt=text[left:right]
    if not excerpt.strip() or not fts_tokens(excerpt):
        return None,'EMPTY_QUERY'
    folded=excerpt.casefold()
    source=text.casefold()
    if source.find(folded)!=source.rfind(folded) or any(folded in t for t in others):
        return None,'AMBIGUOUS_EXACT_TEXT'
    if omitted and (left<head_end or folded in text[:head_end].casefold()):
        return None,'HEAD_PRESENT'
    return excerpt,None


def build_queries(roster,tok,full):
    queries=[]
    excluded=Counter()
    for i,(text,ids) in enumerate(zip(roster,full,strict=True)):
        if len(ids)<=512:
            continue
        tokenized=tok(DP+text,truncation=False,verbose=False,return_offsets_mapping=True)
        require(tokenized['input_ids']==ids,'TOKEN_OFFSET_PARITY')
        offsets=tokenized['offset_mapping'][6:-1]
        require(len(offsets)==len(ids)-7,'BODY_OFFSET_ROSTER')
        head_end=offsets[HEAD_BODY-1][1]-len(DP)
        others=[t.casefold() for j,t in enumerate(roster) if j!=i]
        for kind,start in positions(len(offsets)).items():
            if kind=='omitted' and start<HEAD_BODY:
                excluded[kind+':SPAN_TOO_SHORT']+=1
                continue
            end=start+WIDTH
            excerpt,error=unique_span(text,others,offsets,start,end,head_end,kind=='omitted')
            if error:
                excluded[kind+':'+error]+=1
                continue
            queries.append((i,kind,start,end,excerpt,lang(excerpt) or 'mixed'))
    return queries,dict(excluded)


def ranked_dense(groups,qv):
    import numpy as np
    matrix=np.vstack([v for group in groups for v in group]).astype(np.float64)
    starts=np.cumsum([0]+[len(g) for g in groups[:-1]])
    results=[]
    for q in qv.astype(np.float64):
        scores=np.maximum.reduceat(matrix@q,starts)
        rank=sorted(range(len(groups)),key=lambda i:(-scores[i],i))
        independent=[max(scalar_dot(v,q) for v in group) for group in groups]
        require(rank==sorted(range(len(groups)),key=lambda i:(-independent[i],i)),'RANK_AUDIT')
        results.append((rank,scores))
    return results


def lexical(roster,queries,operator):
    with closing(sqlite3.connect(':memory:')) as db:
        db.execute('CREATE VIRTUAL TABLE docs USING fts5(body)')
        db.executemany('INSERT INTO docs(rowid,body) VALUES(?,?)',((i+1,t) for i,t in enumerate(roster)))
        results=[]
        for _,_,_,_,q,_ in queries:
            rows=db.execute('SELECT rowid,bm25(docs) FROM docs WHERE docs MATCH ? ORDER BY bm25(docs),rowid',
                            (fts_query(q,operator=operator),)).fetchall()
            results.append(([i-1 for i,_ in rows],{i-1:-s for i,s in rows}))
    return results


def summarize(results,queries,sizes):
    metrics=defaultdict(Counter)
    flags={}
    for j,((rank,scores),(target,kind,*_)) in enumerate(zip(results,queries,strict=True)):
        target_in=target in rank
        worst=sum(scores[i]>=scores[target] for i in rank) if target_in else len(sizes)+1
        tied=sum(scores[i]==scores[target] for i in rank)>1 if target_in else False
        for scope in ('all',kind):
            metrics[scope+':tie'].update(cases=1,targets_tied=int(tied))
        for k in (1,5,10):
            chosen=rank[:k]
            hit=int(target in chosen)
            flags[j,f'k{k}']=hit
            for scope in ('all',kind):
                metrics[scope+f':k{k}'].update(cases=1,hits=hit,guaranteed=int(target_in and worst<=k),
                                              bytes=sum(sizes[i] for i in chosen),groups=len(chosen))
        for budget in BUDGETS:
            chosen,used=bounded_prefix(rank,sizes,budget)
            hit=int(target in chosen)
            flags[j,f'bytes{budget}']=hit
            for scope in ('all',kind):
                metrics[scope+f':bytes{budget}'].update(cases=1,hits=hit,bytes=used,groups=len(chosen))
    return {k:dict(v) for k,v in metrics.items()},flags


def run(root,model):
    net,tok=model_and_tokenizer(model)
    docs,records,info,before=prepare(root,tok)
    roster=sorted(docs,key=lambda t:(len(t),t))
    sizes=[len(t.encode('utf-8')) for t in roster]
    full=tok([DP+t for t in roster],truncation=False,verbose=False)['input_ids']
    require(len(roster)==66 and sum(sizes)==132766 and sum(len(r)>512 for r in full)==14,
            '053_POOL_AGGREGATE_PARITY')
    queries,excluded=build_queries(roster,tok,full)
    require(bool(queries),'NO_QUERIES')
    qids=tok(['search_query: '+q[4] for q in queries],truncation=True,max_length=512)['input_ids']
    qv,qt=encode_ids(net,tok,qids)
    prefix=tok('search_document:',add_special_tokens=False)['input_ids']
    metrics={}
    flags={}
    def add(name,results,cost,containment=None):
        metrics[name],flags[name]=summarize(results,queries,sizes)
        metrics[name]['encoding']=cost
        metrics[name]['whole_source_span']=containment
    for op in ('OR','AND'):
        add('bm25_'+op.lower(),lexical(roster,queries,op),None)
    for cap,overlap in ARMS:
        name='head512' if overlap is None else f'{cap}_{overlap}'
        vectors,timing=encode_arm(net,tok,full,cap,overlap)
        containment=Counter()
        for i,kind,start,end,*_ in queries:
            if overlap is None:
                whole=end<=HEAD_BODY
            else:
                rows=representation(full[i][6:-1],prefix,tok.cls_token_id,tok.sep_token_id,cap,overlap)
                whole=complete_fact(rows,start,end)
            containment[kind]+=int(whole)
        add(name,ranked_dense(vectors,qv),timing,dict(containment))
        print(name+' complete',file=sys.stderr,flush=True)
    paired={}
    for arm,values in flags.items():
        paired[arm]={}
        for kind in ('head','omitted'):
            for budget in ('k1','k5','k10','bytes16384','bytes65536'):
                paired[arm][kind+':'+budget]=dict(Counter('gain' if v>flags['head512'][k] else
                  'loss' if v<flags['head512'][k] else 'tie' for k,v in values.items()
                  if k[1]==budget and queries[k[0]][1]==kind))
    paths=CorpusPaths.from_root(root)
    with CorpusMutationLock(paths,'semantic-interior-final'):
        require(sha(paths.db)==before,'SOURCE_CHANGED')
    return {'status':'MEASURED','pool_053_aggregate_parity':True,'pool_texts':len(roster),
            'long_sources':sum(len(r)>512 for r in full),'queries':len(queries),
            'query_strata':dict(Counter(q[1] for q in queries)),
            'query_languages':dict(Counter(q[1]+':'+q[-1] for q in queries)),
            'exclusions':excluded,'query_encoding':qt,'source_unchanged':True,
            'lock_released':not paths.mutation_lock.exists(),
            'pool_occurrence_readbacks':info['pool_occurrence_readbacks'],
            'scalar_rank_audits':len(queries)*len(ARMS),'metrics':metrics,'paired_vs_head512':paired,
            'scope':'literal source-excerpt known-item diagnostic, not natural recall or relevance'}


if __name__=='__main__':
    root,model=map(Path,sys.argv[1:3])
    print(json.dumps(run(root,model),sort_keys=True,indent=2))
