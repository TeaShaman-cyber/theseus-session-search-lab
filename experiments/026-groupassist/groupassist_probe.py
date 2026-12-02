"""Local, aggregate-only GroupAssistBench retrieval pilot; no inference/egress."""
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys
import tempfile

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(HERE.parent/'016-multilingual-ranking'))
from ranking_probe import base
from session_search.corpus_store import ingest_artifact, verify_corpus
from session_search.search import search_corpus, fts_tokens
from session_search.session_read import read_session

REVISION='a2f96cdc11087b4f8c18a2ebb2cab76f3ab77e4e'
FILES={
 'contexts.json':'e92559be90323cbee2a2d5eacab8cab8c8c7938d345728c0388424140fbcfb9f',
 'contexts_en.json':'f22b0e33be42fb69fdf4e4dcd80c90c7de61ace8d1be7e1ea1780b41032bfe2a',
 'cutoffs.json':'467ee0cea8e3c486e93b1727f696cfde36307ca100ee40f8d1c5b52f4db3cb9e',
 'dataset_meta.json':'ca07b64d848160439b9ae82bfb8983e7aca50b754c77f0f599ef44b5dbb29905',
 'items.jsonl':'3bfea2e0ec259b0eaf7681ffb622b736aff17b62e3422e8c65ffd17dce0f3ad8',
 'items_full.jsonl':'6364f1b3ec16c4b31b36e222bd50e618b23051f876a08007b4603abc13602a8a',
}
LIMIT=5
WINDOW=15
CONTACT=re.compile(r'https?://[^\s<>]+|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|(?<!\d)\+?\d(?:[ -]?\d){8,14}(?!\d)',re.I)
HAN=r'\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff'
TOKENS=re.compile(r'['+HAN+r']+|[^\W_'+HAN+r']+',re.UNICODE)


def require(ok,label):
    if not ok:raise ValueError(label)


def digest(raw):return hashlib.sha256(raw).hexdigest()


def mask(text):return CONTACT.sub(' [CONTACT] ',text)


def eligible(rows,cutoff,anchors):
    indices=[i for i,r in enumerate(rows) if r[0]<cutoff]
    by=defaultdict(list)
    for i in indices:by[rows[i][0]].append(i)
    gold=set()
    for a in anchors:
        hits=by[a['turn']]
        if len(hits)!=1 or not a['evidence_span'] or a['evidence_span'] not in rows[hits[0]][2]:return None
        gold.add(hits[0])
    return (indices,gold) if gold else None


def cjk_terms(text):
    result=[]
    for token in TOKENS.findall(text.casefold()):
        if re.fullmatch('['+HAN+']+',token) and len(token)>1:
            result.extend(token[i:i+2] for i in range(len(token)-1))
        else:result.append(token)
    return result


def rank_bm25(texts,query,tokenize):
    # Use identical BM25/rank and candidate cap for both tokenization arms.
    terms=list(dict.fromkeys(tokenize(query)))
    if not terms:return []
    expression=' OR '.join('"'+t.replace('"','""')+'"' for t in terms)
    with sqlite3.connect(':memory:') as con:
        con.execute('CREATE VIRTUAL TABLE idx USING fts5(body)')
        con.executemany('INSERT INTO idx(rowid,body) VALUES(?,?)',((i+1,' '.join(tokenize(t))) for i,t in enumerate(texts)))
        return [r[0]-1 for r in con.execute('SELECT rowid FROM idx WHERE idx MATCH ? ORDER BY bm25(idx),rowid LIMIT ?', (expression,WINDOW))]


def rank_bigrams(texts,query):return rank_bm25(texts,query,cjk_terms)


def grouped(ranks,texts,positions):
    groups={}
    for i in ranks:groups.setdefault(texts[i],set()).add(positions[i])
    return list(groups.values())[:LIMIT]


def score(groups,gold):
    found=set().union(*groups)
    hits=len(found&gold)
    return dict(hits=hits,required=len(gold),complete=int(gold<=found),no_hits=int(hits==0),groups=len(groups))


def oracle_limit(texts,positions,gold):
    groups=Counter(t for i,t in zip(positions,texts,strict=True) if i in gold)
    return dict(max_hits=sum(sorted(groups.values(),reverse=True)[:LIMIT]),complete_possible=int(len(groups)<=LIMIT))


def native(root,texts,positions,query):
    with tempfile.TemporaryDirectory(dir=root) as t:
        p=Path(t); corpus=p/'corpus'
        capture=base._write_capture(p/'capture.zip','scope','Research-only local conversation',
                   [base._message(str(i),text,float(j+1)) for j,(i,text) in enumerate(zip(positions,texts,strict=True))])
        ingest_artifact(capture,corpus)
        require(verify_corpus(corpus)['status']=='VERIFIED','corpus integrity')
        if not fts_tokens(query):return []
        groups=search_corpus(corpus,query,['dialogue','evidence'],LIMIT,session_id='scope',recall=True,candidate_budget=WINDOW)
        roster=dict(zip(positions,texts,strict=True))
        result=[]
        for g in groups:
            selected=set()
            for o in g['occurrences']:
                i=int(o['message_id']);require(o['session_id']=='scope' and roster[i]==g['text'],'source identity')
                page=read_session(corpus,'scope',start_ordinal=o['ordinal'],limit=1,max_chars=max(16000,len(g['text'])+1))
                require(len(page['messages'])==1 and page['messages'][0]['message_id']==str(i) and page['messages'][0]['text']==g['text'] and page['messages'][0]['complete_message'],'native readback')
                selected.add(i)
            result.append(selected)
        return result


def load(root):
    raw={name:(root/name).read_bytes() for name in FILES}
    require(all(digest(raw[name])==sha for name,sha in FILES.items()),'file identity')
    c=json.loads(raw['contexts.json']); en=json.loads(raw['contexts_en.json']);cut=json.loads(raw['cutoffs.json'])
    full=[json.loads(line) for line in raw['items_full.jsonl'].splitlines()]
    items={x['iid']:x for x in map(json.loads,raw['items.jsonl'].splitlines())}
    meta=json.loads(raw['dataset_meta.json'])
    require(all(meta['sha256'][name]==FILES[name] for name in ('contexts.json','cutoffs.json','items.jsonl','items_full.jsonl')),'publisher manifest')
    require(len(c)==50 and set(c)==set(en) and all([x[0] for x in c[k]]==[x[0] for x in en[k]] for k in c),'translation alignment')
    strata=defaultdict(list);counts=Counter()
    for f in full:
        if f['layer']!='L1':continue
        counts['L1']+=1
        item=items[f['iid']]; bound=cut[f['iid']]
        if item['cut_idx']!=bound or f['cut_turn']!=bound or item['group']!=f['gid']:
            counts['cut_or_scope_mismatch']+=1;continue
        e=eligible(c[f['gid']],bound,f['anchors'])
        if e is None:counts['anchor_unverified']+=1;continue
        counts['eligible']+=1
        strata[f['difficulty']+'_'+f['query_origin']].append((f,item,e))
    sample=[]
    for cell,rows in sorted(strata.items()):
        sample.extend((cell,*r) for r in sorted(rows,key=lambda a:digest(a[0]['iid'].encode()))[:6])
    return c,counts,strata,sample


def run(root):
    require(root.is_dir() and not root.is_symlink() and root.stat().st_mode&0o077==0,'private scratch required')
    c,counts,strata,sample=load(root)
    metrics=defaultdict(Counter);cells=defaultdict(lambda:defaultdict(Counter));seen=set();mask_count=0;query_masks=0;masked_gold=0;ceiling=Counter();prefix_lengths=[]
    for cell,f,item,(indices,gold) in sample:
        rows=c[f['gid']];seen.add(f['gid']);positions=[i for i in indices if rows[i][2].strip()]
        require(gold<=set(positions),'empty gold source')
        texts=[mask(rows[i][2]) for i in positions]
        mask_count+=sum(text!=rows[i][2] for i,text in zip(positions,texts,strict=True))
        q=mask(item['query']);query_masks+=q!=item['query']
        masked_gold+=sum(mask(rows[i][2])!=rows[i][2] for i in gold)
        ceiling.update(oracle_limit(texts,positions,gold));prefix_lengths.append(len(indices))
        arms={'native':native(root,texts,positions,q),
              'unicode_bm25':grouped(rank_bm25(texts,q,fts_tokens),texts,positions),
              'cjk_bigrams':grouped(rank_bigrams(texts,q),texts,positions)}
        for name,groups in arms.items():
            value=score(groups,gold);value['queries']=1
            metrics[name].update(value);cells[cell][name].update(value)
    return dict(source_revision=REVISION,source_sha256=FILES,counts=dict(counts),eligible_strata={k:len(v) for k,v in sorted(strata.items())},sample_count=len(sample),sample_groups=len(seen),sample_digest=digest(json.dumps([f['iid'] for _,f,_,_ in sample],separators=(',',':')).encode()),masked_message_occurrences=mask_count,masked_queries=query_masks,masked_gold_occurrences=masked_gold,oracle_top5=dict(ceiling),prefix_occurrences=sum(prefix_lengths),prefix_min=min(prefix_lengths),prefix_max=max(prefix_lengths),metrics={k:dict(v) for k,v in metrics.items()},by_cell={k:{a:dict(v) for a,v in m.items()} for k,m in cells.items()})


if __name__=='__main__':
    # Fixed environment-provided scratch path, no raw data printed or committed.
    import os
    root=Path(os.environ['GROUPASSIST_SCRATCH'])
    print(json.dumps(run(root),sort_keys=True,ensure_ascii=False,indent=2))
