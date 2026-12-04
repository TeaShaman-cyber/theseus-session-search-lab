"""Real local observed-reply proxy, aggregate-only; no external inference.

Run with PYTHONPATH pointing at current accepted projection reader and OTel.
Use the pinned offline USER2 environment. All source material stays in memory.
"""
from collections import Counter, defaultdict
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"052-semantic-boundaries"))
from boundary_probe import representation, reassemble, require
from windows_probe import model_and_tokenizer, encode_ids, scalar_dot
from session_search.corpus_store import CorpusPaths, CorpusMutationLock, verify_projection_consistency
from session_search.search import fts_query
from session_search.session_read import read_session

# Eligibility from 032b; disjoint session-size range and new hash domain.
TECH = re.compile(r'\b(?:git|github|repo(?:sitory)?|test\w*|code|database|sql|api|cli|mcp|python|docker|deploy\w*|репозитор\w*|тест\w*|код\w*|баз[аыуе]|индекс\w*|поиск\w*|модел\w*|агент\w*|сесс\w*|функци\w*|раннер\w*)\b',re.I)
ARMS = ((256,32),(512,32),(1024,64))
BUDGETS = (16384,65536)


def lang(text):
    ru = len(re.findall('[А-Яа-яЁё]',text))
    en = len(re.findall('[A-Za-z]',text))
    if ru+en < 12:
        return None
    if ru/(ru+en)>=.6:
        return 'ru'
    if en/(ru+en)>=.8:
        return 'en'
    return None


def key(domain,sid,ordinal):
    return hashlib.sha256(f'{domain}:{sid}:{ordinal}'.encode()).digest()


def eligible(rows):
    for i, row in enumerate(rows):
        ordinal,mid,role,cls,t = row
        if role!='user' or cls!='dialogue' or not 20<=len(t)<=400 or '?' not in t or not TECH.search(t):
            continue
        language=lang(t)
        if language is None:
            continue
        for reply in rows[i+1:]:
            if reply[2]=='user' and reply[3]=='dialogue':
                break
            if reply[2]=='assistant' and reply[3]=='dialogue' and reply[4].strip():
                if reply[4]!=t:
                    yield language,row,reply
                break


def rows_for(db,sid):
    return db.execute("SELECT ordinal,message_id,role,search_class,text FROM messages "
                      "WHERE session_id=? AND search_class IN ('dialogue','evidence') "
                      "AND length(text)>0 ORDER BY ordinal",(sid,)).fetchall()


def token_length(tok,text):
    return len(tok('search_document: '+text,truncation=False,verbose=False)['input_ids'])


def select(db,tok):
    sessions = dict(db.execute("SELECT s.session_id,s.coverage_state FROM sessions s "
        "JOIN messages m USING(session_id) WHERE s.coverage_state IN "
        "('COMPLETE_EXPOSED_CONVERSATION','PARTIAL_SESSION_SLICE') "
        "AND m.search_class IN ('dialogue','evidence') AND length(m.text)>0 "
        "GROUP BY s.session_id HAVING count(*) BETWEEN 61 AND 120"))
    cases = []
    counts = Counter()
    for sid, coverage in sessions.items():
        for language,q,a in eligible(rows_for(db,sid)):
            length=token_length(tok,a[4])
            stratum='long' if length>512 else 'short'
            cases.append((key('ss053-case',sid,q[0]),language,stratum,sid,coverage,q,a,length))
            counts[language+':'+stratum]+=1
    chosen=[]
    used=set()
    by_stratum=Counter()
    for case in sorted(cases,key=lambda c:c[0]):
        _,language,stratum,sid,*_=case
        group=language+':'+stratum
        if sid in used or by_stratum[group]>=3:
            continue
        chosen.append(case)
        used.add(sid)
        by_stratum[group]+=1
    return chosen,{"eligible_sessions":len(sessions),"eligible_cases":dict(counts),
                   "selected_cases":dict(by_stratum)}


def pool(db,chosen):
    excluded={c[5][4] for c in chosen}
    selected={c[6][4] for c in chosen if c[6][4] not in excluded}
    for _,_,_,sid,*_ in chosen:
        seen=set()
        for row in sorted(rows_for(db,sid),key=lambda r:key('ss053-distractor',sid,r[0])):
            t=row[4]
            if not t.strip() or t in excluded or t in selected or t in seen:
                continue
            seen.add(t)
            if len(seen)==10:
                break
        selected.update(seen)
    docs=defaultdict(list)
    for _,_,_,sid,*_ in chosen:
        for row in rows_for(db,sid):
            if row[4] in selected:
                docs[row[4]].append((sid,row))
    require(set(docs)==selected,'POOL_ROSTER')
    return docs,[c for c in chosen if c[6][4] in docs]


def verify(root,sid,row):
    ordinal,mid,_,_,text=row
    page=read_session(root,sid,start_ordinal=ordinal,limit=1,max_chars=min(100000,max(1,len(text))))
    offset=0
    while True:
        m=page['messages'][0]
        require(m['ordinal']==ordinal and m['message_id']==mid and text[offset:offset+len(m['text'])]==m['text'],
                'SOURCE_READBACK')
        offset+=len(m['text'])
        if m['complete_message']:
            break
        require(bool(page['next_cursor']),'SOURCE_CURSOR')
        page=read_session(root,sid,cursor=page['next_cursor'],limit=1,max_chars=100000)
    require(offset==len(text),'SOURCE_LENGTH')


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def prepare(root,tok):
    paths=CorpusPaths.from_root(root)
    require(paths.db.is_file() and paths.accepted_ledger.is_dir(),'SOURCE_PREFLIGHT')
    with CorpusMutationLock(paths,'semantic-real-message-pilot'):
        require(verify_projection_consistency(root)['status']=='PROJECTION_CONSISTENT','PROJECTION')
        before=sha(paths.db)
        with closing(sqlite3.connect(paths.db.resolve().as_uri()+'?mode=ro',uri=True)) as db:
            db.execute('PRAGMA query_only=ON')
            chosen,info=select(db,tok)
            require(bool(chosen),'NO_ELIGIBLE_CASES')
            docs,records=pool(db,chosen)
        for _,_,_,sid,_,q,a,_ in records:
            verify(root,sid,q)
            verify(root,sid,a)
        count=0
        for occurrences in docs.values():
            for sid,row in occurrences:
                verify(root,sid,row)
                count+=1
        require(sha(paths.db)==before,'SOURCE_CHANGED')
    info.update(scored_cases=dict(Counter(c[1]+':'+c[2] for c in records)),
                selected_coverage=dict(Counter(c[4] for c in chosen)),
                scored_coverage=dict(Counter(c[4] for c in records)),
                excluded_targets=len(chosen)-len(records),pool_texts=len(docs),pool_occurrences=count,
                question_reply_readbacks=2*len(records),pool_occurrence_readbacks=count,
                target_tokens_min=min(c[-1] for c in records),target_tokens_max=max(c[-1] for c in records))
    return docs,records,info,before


def bounded_prefix(rank,sizes,budget,limit=10):
    result=[]
    used=0
    for i in rank[:limit]:
        if used+sizes[i]>budget:
            break
        result.append(i)
        used+=sizes[i]
    return result,used


def encode_arm(net,tok,full,cap,overlap):
    prefix=tok('search_document:',add_special_tokens=False)['input_ids']
    groups=[]
    for ids in full:
        require(ids[:len(prefix)+1]==[tok.cls_token_id,*prefix] and ids[-1]==tok.sep_token_id,'PREFIX')
        if overlap is None:
            groups.append([ids if len(ids)<=cap else ids[:cap-1]+[ids[-1]]])
            continue
        body=ids[len(prefix)+1:-1]
        rows=representation(body,prefix,tok.cls_token_id,tok.sep_token_id,cap,overlap)
        require(reassemble(rows,len(body),len(prefix)+1)==body,'REASSEMBLY')
        groups.append([w for _,_,w in rows])
    flat=[tuple(w) for group in groups for w in group]
    unique=sorted(set(flat),key=lambda x:(len(x),x))
    vectors,timing=encode_ids(net,tok,unique)
    lookup=dict(zip(unique,vectors,strict=True))
    return [[lookup[tuple(w)] for w in group] for group in groups],{
        **timing,'logical_vectors':len(flat),'logical_tokens':sum(map(len,flat))}


def dense_ranks(groups,qv):
    import numpy as np
    matrix=np.vstack([v for group in groups for v in group]).astype(np.float64)
    starts=np.cumsum([0]+[len(g) for g in groups[:-1]])
    ranks=[]
    for q in qv.astype(np.float64):
        scores=np.maximum.reduceat(matrix@q,starts)
        rank=sorted(range(len(groups)),key=lambda i:(-scores[i],i))
        independent=[max(scalar_dot(v,q) for v in group) for group in groups]
        require(rank==sorted(range(len(groups)),key=lambda i:(-independent[i],i)),'RANK_AUDIT')
        ranks.append(rank)
    return ranks


def lexical(roster,records):
    with closing(sqlite3.connect(':memory:')) as db:
        db.execute('CREATE VIRTUAL TABLE docs USING fts5(body)')
        db.executemany('INSERT INTO docs(rowid,body) VALUES(?,?)',((i+1,t) for i,t in enumerate(roster)))
        return [[row[0]-1 for row in db.execute(
            'SELECT rowid FROM docs WHERE docs MATCH ? ORDER BY bm25(docs),rowid',
            (fts_query(c[5][4],operator='OR'),))] for c in records]


def summarize(ranks,records,ix,sizes):
    metrics=defaultdict(Counter)
    flags={}
    for j,(rank,c) in enumerate(zip(ranks,records,strict=True)):
        target=ix[c[6][4]]
        selections={f'k{k}':(rank[:k],sum(sizes[i] for i in rank[:k])) for k in (1,5,10)}
        selections.update({f'bytes{b}':bounded_prefix(rank,sizes,b) for b in BUDGETS})
        for budget,(selected,used) in selections.items():
            hit=int(target in selected)
            flags[j,budget]=hit
            for scope in ('all',c[1]+':'+c[2]):
                metrics[scope+':'+budget].update(cases=1,hits=hit,bytes=used,groups=len(selected))
    return {k:dict(v) for k,v in metrics.items()},flags


def run(root,model):
    net,tok=model_and_tokenizer(model)
    docs,records,info,before=prepare(root,tok)
    roster=sorted(docs,key=lambda t:(len(t),t))
    ix={t:i for i,t in enumerate(roster)}
    sizes=[len(t.encode('utf-8')) for t in roster]
    full=tok(['search_document: '+t for t in roster],truncation=False,verbose=False)['input_ids']
    heads=tok(['search_document: '+t for t in roster],truncation=True,max_length=512)['input_ids']
    require(all(h==(r if len(r)<=512 else r[:511]+[r[-1]]) for h,r in zip(heads,full,strict=True)),'HEAD_PARITY')
    queries=tok(['search_query: '+c[5][4] for c in records],truncation=True,max_length=512)['input_ids']
    qv,qt=encode_ids(net,tok,queries)
    result={}
    flags={}
    def add(name,ranks,cost):
        result[name],flags[name]=summarize(ranks,records,ix,sizes)
        result[name]['encoding']=cost
    add('bm25',lexical(roster,records),None)
    for cap,overlap in ((512,None),*ARMS):
        name='head512' if overlap is None else f'{cap}_{overlap}'
        vectors,timing=encode_arm(net,tok,full,cap,overlap)
        add(name,dense_ranks(vectors,qv),timing)
        print(name+' complete',file=sys.stderr,flush=True)
    paired={}
    for arm,values in flags.items():
        paired[arm]={}
        for budget in ('k1','k5','k10','bytes16384','bytes65536'):
            paired[arm][budget]=dict(Counter('gain' if v>flags['head512'][k] else
              'loss' if v<flags['head512'][k] else 'tie' for k,v in values.items() if k[1]==budget))
    paths=CorpusPaths.from_root(root)
    with CorpusMutationLock(paths,'semantic-real-message-final'):
        require(sha(paths.db)==before,'SOURCE_CHANGED')
    return {"status":"MEASURED",**info,"query_encoding":qt,"pool_max_tokens":max(map(len,full)),
            "pool_truncated512":sum(len(r)>512 for r in full),"pool_source_bytes":sum(sizes),
            "complete_arms_reassembled":True,"scalar_rank_audits":len(records)*4,
            "source_unchanged":True,"lock_released":not paths.mutation_lock.exists(),
            "metrics":result,"paired_vs_head512":paired,
            "scope":"observed next-reply known-item proxy, closed local pool, not relevance adjudication"}


if __name__=='__main__':
    root,model=map(Path,sys.argv[1:3])
    if len(sys.argv)>3 and sys.argv[3]=='preflight':
        from transformers import AutoTokenizer
        tok=AutoTokenizer.from_pretrained(str(model),local_files_only=True,trust_remote_code=False)
        docs,records,info,_=prepare(root,tok)
        info['pool_max_tokens']=max(token_length(tok,t) for t in docs)
        print(json.dumps(info,sort_keys=True))
    else:
        print(json.dumps(run(root,model),sort_keys=True,indent=2))
