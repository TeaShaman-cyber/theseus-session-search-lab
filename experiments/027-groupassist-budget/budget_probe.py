"""Aggregate-only local retrieval budget comparison, fixed GroupAssistBench sample."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/'026-groupassist'))
from groupassist_probe import load, mask, require, digest, cjk_terms, fts_tokens, score, base
from session_search.corpus_store import ingest_artifact, verify_corpus
from session_search.search import search_corpus
from session_search.session_read import read_session

KS=(5,10,20,50)
MODEL_SHA='dd476dd0c2514e9b9be83aeb3853fac0763e0bdf4a71645407587d77c48a2d88'
TOKENIZER_SHA='0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39'
SAMPLE_SHA='35d815e9e120a2d95d22ec918f41c27fef427394c86ea896119f58274d273302'

def grouped_budget(ranks,texts,positions,k):
    groups={}
    for i in ranks[:min(300,3*k)]:groups.setdefault(texts[i],set()).add(positions[i])
    return list(groups.values())[:k]

def ceiling(texts,positions,gold,k):
    groups=Counter(t for i,t in zip(positions,texts,strict=True) if i in gold)
    return dict(max_hits=sum(sorted(groups.values(),reverse=True)[:k]),complete_possible=int(len(groups)<=k))

def rank_lexical(texts,query,cjk,k):
    tokenize=cjk_terms if cjk else fts_tokens
    terms=list(dict.fromkeys(tokenize(query)))
    if not terms:return []
    expression=' OR '.join('"'+t.replace('"','""')+'"' for t in terms)
    with sqlite3.connect(':memory:') as con:
        con.execute('CREATE VIRTUAL TABLE idx USING fts5(body)')
        con.executemany('INSERT INTO idx(rowid,body) VALUES(?,?)',((i+1,' '.join(tokenize(t))) for i,t in enumerate(texts)))
        return [r[0]-1 for r in con.execute('SELECT rowid FROM idx WHERE idx MATCH ? ORDER BY bm25(idx),rowid LIMIT ?', (expression,min(300,3*k)))]

def rrf(left,right,limit):
    from fractions import Fraction
    scores=defaultdict(Fraction)
    for ranking in (left,right):
        for rank,i in enumerate(ranking,1):scores[i]+=Fraction(1,60+rank)
    return sorted(scores,key=lambda i:(-scores[i],i))[:limit]


def compact_metrics(groups,gold,roster):
    return dict(score(groups,gold),text_bytes=sum(len(roster[min(g)].encode()) for g in groups),queries=1)

def cases(root):
    c,_,_,sample=load(root)
    require(digest(json.dumps([f['iid'] for _,f,_,_ in sample],separators=(',',':')).encode())==SAMPLE_SHA,'sample identity')
    result=[]
    for cell,f,item,(idx,gold) in sample:
        rows=c[f['gid']];pos=[i for i in idx if rows[i][2].strip()];require(gold<=set(pos),'gold')
        result.append((cell,[mask(rows[i][2]) for i in pos],pos,mask(item['query']),gold))
    return result

def native_all(root,texts,positions,query):
    out={};roster=dict(zip(positions,texts,strict=True))
    with tempfile.TemporaryDirectory(dir=root) as t:
        p=Path(t);corpus=p/'corpus'
        capture=base._write_capture(p/'capture.zip','scope','Research-only local conversation',[base._message(str(i),text,float(j+1)) for j,(i,text) in enumerate(zip(positions,texts,strict=True))])
        ingest_artifact(capture,corpus);require(verify_corpus(corpus)['status']=='VERIFIED','corpus')
        for k in KS:
            groups=search_corpus(corpus,query,['dialogue','evidence'],k,session_id='scope',recall=True,candidate_budget=min(300,3*k)) if fts_tokens(query) else []
            selected=[]
            for g in groups:
                ids=set()
                for o in g['occurrences']:
                    i=int(o['message_id']);require(o['session_id']=='scope' and roster[i]==g['text'],'source identity')
                    page=read_session(corpus,'scope',start_ordinal=o['ordinal'],limit=1,max_chars=max(16000,len(g['text'])+1))
                    require(len(page['messages'])==1 and page['messages'][0]['message_id']==str(i) and page['messages'][0]['text']==g['text'] and page['messages'][0]['complete_message'],'source readback')
                    ids.add(i)
                selected.append(ids)
            out[k]=selected
    return out

def lexical(root):
    totals=defaultdict(Counter); ceilings=defaultdict(Counter)
    for _,texts,pos,q,gold in cases(root):
        roster=dict(zip(pos,texts,strict=True));native=native_all(root,texts,pos,q)
        for k in KS:
            ceilings[str(k)].update(ceiling(texts,pos,gold,k))
            for name,groups in [('native',native[k]),('unicode',grouped_budget(rank_lexical(texts,q,False,k),texts,pos,k)),('cjk',grouped_budget(rank_lexical(texts,q,True,k),texts,pos,k))]:
                totals[f'{name}@{k}'].update(compact_metrics(groups,gold,roster))
    return dict(sample_sha=SAMPLE_SHA,metrics={k:dict(v) for k,v in totals.items()},ceiling={k:dict(v) for k,v in ceilings.items()})

def roster_for(root):
    # Deterministic length sort reduces padding; prefix is part of model recipe.
    rows=cases(root)
    docs=sorted({'passage: '+t for _,ts,_,_,_ in rows for t in ts},key=lambda t:(len(t),t))
    queries=['query: '+q for _,_,_,q,_ in rows]
    return docs+queries,len(docs)

def encode_chunk(root,start,end):
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer
    roster,n=roster_for(root);require(0<=start<end<=len(roster),'chunk bounds')
    model=root/'model/model.onnx';tokenizer=root/'model/tokenizer.json'
    require(digest(model.read_bytes())==MODEL_SHA and digest(tokenizer.read_bytes())==TOKENIZER_SHA,'weights')
    so=ort.SessionOptions();so.intra_op_num_threads=2;so.inter_op_num_threads=1
    session=ort.InferenceSession(str(model),so,providers=['CPUExecutionProvider']);t=Tokenizer.from_file(str(tokenizer));t.enable_truncation(max_length=512);t.enable_padding(pad_id=1,pad_token='<pad>')
    vectors=[];truncated=0;started=time.monotonic()
    batch_size=32 if end<=18000 else 4
    for off in range(start,end,batch_size):
        e=t.encode_batch(roster[off:min(end,off+batch_size)]);truncated+=sum(bool(x.overflowing) for x in e)
        inp={'input_ids':np.array([x.ids for x in e],dtype=np.int64),'attention_mask':np.array([x.attention_mask for x in e],dtype=np.int64),'token_type_ids':np.array([x.type_ids for x in e],dtype=np.int64)}
        hidden=session.run(None,inp)[0];m=inp['attention_mask'][...,None];v=(hidden*m).sum(1)/m.sum(1);v/=np.linalg.norm(v,axis=1,keepdims=True)
        require(v.shape==(len(e),384) and np.isfinite(v).all(),'vector validation');vectors.append(v.astype(np.float32))
    arr=np.concatenate(vectors);p=root/f'vectors-{start}-{end}.npy'
    with p.open('xb') as f:np.save(f,arr,allow_pickle=False)
    receipt=dict(start=start,end=end,batch_size=batch_size,roster_sha=digest(json.dumps(roster[start:end],ensure_ascii=False,separators=(',',':')).encode()),vector_sha=digest(p.read_bytes()),truncated=truncated,seconds=round(time.monotonic()-started,3),peak_kib=int(next(x.split()[1] for x in Path('/proc/self/status').read_text().splitlines() if x.startswith('VmHWM'))))
    with (root/f'chunk-{start}-{end}.json').open('x') as f:json.dump(receipt,f,sort_keys=True)
    print(json.dumps({k:v for k,v in receipt.items() if not k.endswith('_sha')}))

def dense(root):
    import numpy as np
    roster,n=roster_for(root);chunks=[];receipts=[];cursor=0
    for p in sorted(root.glob('chunk-*.json'),key=lambda p:int(p.stem.split('-')[1])):
        r=json.loads(p.read_bytes());a,b=r['start'],r['end'];require(a==cursor and b>a,'contiguous coverage')
        require(r['roster_sha']==digest(json.dumps(roster[a:b],ensure_ascii=False,separators=(',',':')).encode()),'roster')
        vec=root/f'vectors-{a}-{b}.npy';require(digest(vec.read_bytes())==r['vector_sha'],'vector hash');v=np.load(vec,allow_pickle=False)
        require(v.shape==(b-a,384) and np.isfinite(v).all() and np.max(np.abs(np.linalg.norm(v,axis=1)-1))<.001,'vector integrity')
        chunks.append(v);receipts.append(r);cursor=b
    require(cursor==len(roster),'incomplete vector coverage');v=np.concatenate(chunks).astype(np.float64);index={t:i for i,t in enumerate(roster[:n])}
    totals=defaultdict(Counter);pairs=0;cells=defaultdict(lambda:defaultdict(Counter));paired=defaultdict(Counter)
    for j,(cell,texts,pos,q,gold) in enumerate(cases(root)):
        rows=v[[index['passage: '+t] for t in texts]];query=v[n+j];scores=rows@query
        # Independent scalar dot products verify the complete ranking for one case.
        ranks=sorted(range(len(texts)),key=lambda i:(-scores[i],i))
        if j==0:
            import math
            audit=sorted(range(len(texts)),key=lambda i:(-math.fsum(float(a)*float(b) for a,b in zip(rows[i],query,strict=True)),i));require(audit==ranks,'independent ranking');pairs=len(rows)
        for k in KS:
            cap=min(300,3*k)
            lexical_rank=rank_lexical(texts,q,True,k)
            docmap=dict(zip(pos,texts,strict=True))
            arms={name:compact_metrics(grouped_budget(order,texts,pos,k),gold,docmap) for name,order in [('e5',ranks),('cjk',lexical_rank),('rrf',rrf(lexical_rank,ranks[:cap],cap))]}
            for name in ('e5','rrf'):
                key=f'{name}@{k}';totals[key].update(arms[name]);cells[cell][key].update(arms[name])
                delta=arms[name]['hits']-arms['cjk']['hits']
                paired[key]['gain' if delta>0 else 'loss' if delta<0 else 'tie']+=1
    return dict(sample_sha=SAMPLE_SHA,model_sha=MODEL_SHA,tokenizer_sha=TOKENIZER_SHA,unique_documents=n,queries=len(roster)-n,vector_count=len(v),dimensions=384,chunk_count=len(receipts),truncated=sum(r['truncated'] for r in receipts),encode_seconds=round(sum(r['seconds'] for r in receipts),3),peak_kib=max(r['peak_kib'] for r in receipts),independent_rank_pairs=pairs,metrics={k:dict(v) for k,v in totals.items()},by_cell={c:{k:dict(v) for k,v in m.items()} for c,m in cells.items()},paired_vs_cjk={k:dict(v) for k,v in paired.items()})

if __name__=='__main__':
    import os
    root=Path(os.environ['GROUPASSIST_SCRATCH']);require(root.is_dir() and not root.is_symlink() and root.stat().st_mode&0o077==0,'private scratch')
    if sys.argv[1:]==['lexical']:print(json.dumps(lexical(root),sort_keys=True,indent=2))
    elif sys.argv[1:]==['dense']:print(json.dumps(dense(root),sort_keys=True,indent=2))
    elif len(sys.argv)==4 and sys.argv[1]=='encode':encode_chunk(root,int(sys.argv[2]),int(sys.argv[3]))
    else:raise SystemExit('lexical|dense|encode START END')
