"""Same-host USER2 context length pilot on a frozen dialogue subset."""
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import sys
import time
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/'030-rumba'))
from rumba_probe import load, digest, require, score, accumulate, plain, bm25, KS, LANGS, USER_SHA
from stemming_probe import stem_text


def choose(n,k):
    require(0<k<=n,'cohort size')
    return sorted(sorted(range(n),key=lambda i:digest(f'rumba-context-031:{i}'.encode()))[:k])


def batch_plan(lengths):
    require(all(0<n<=2048 for n in lengths),'length bound')
    order=sorted(range(len(lengths)),key=lambda i:lengths[i]);batches=[];cur=[]
    for i in order:
        width=lengths[i];n=len(cur)+1
        if cur and (n>8 or n*width>4096 or n*width*width>4194304):
            batches.append(cur);cur=[]
        cur.append(i)
    if cur:batches.append(cur)
    return batches


def paired_update(out,a,b):
    for metric in ('hits','complete'):
        d=b[metric]-a[metric];out[metric+'_'+('gain' if d>0 else 'loss' if d<0 else 'tie')]+=1


def encode(net,tokenizer,texts,cap):
    import numpy as np
    import torch
    vectors=np.empty((len(texts),384),dtype=np.float32);truncated=0;tokens=0;count=0;start=time.monotonic()
    for off in range(0,len(texts),128):
        rows=texts[off:off+128]
        full=tokenizer(rows,truncation=False,padding=False,return_attention_mask=False,verbose=False)['input_ids']
        enc=tokenizer(rows,truncation=True,max_length=cap,padding=False,return_attention_mask=True)
        ids=enc['input_ids'];masks=enc['attention_mask'];require(len(ids)==len(full)==len(rows),'roster')
        truncated+=sum(len(x)>cap for x in full);tokens+=sum(map(len,ids))
        for batch in batch_plan(list(map(len,ids))):
            width=max(len(ids[i]) for i in batch);a=np.full((len(batch),width),tokenizer.pad_token_id,dtype=np.int64);m=np.zeros_like(a)
            for j,i in enumerate(batch):
                require(len(ids[i])<=cap and len(ids[i])==len(masks[i]),'token cap');a[j,:len(ids[i])]=ids[i];m[j,:len(ids[i])]=masks[i]
            with torch.inference_mode():h=net(input_ids=torch.from_numpy(a),attention_mask=torch.from_numpy(m)).last_hidden_state.numpy()
            v=(h*m[...,None]).sum(1)/m.sum(1)[:,None];v/=np.linalg.norm(v,axis=1,keepdims=True)
            require(v.shape==(len(batch),384) and np.isfinite(v).all(),'embedding');vectors[[off+i for i in batch]]=v.astype(np.float32);count+=len(batch)
        if off%512==0:print(f'cap {cap}: {min(off+128,len(texts))}/{len(texts)}',file=sys.stderr,flush=True)
    require(count==len(texts) and np.max(np.abs(np.linalg.norm(vectors,axis=1)-1))<.001,'vector coverage')
    return vectors,dict(cap=cap,vectors=count,tokens=tokens,truncated=truncated,seconds=round(time.monotonic()-start,3),process_peak_kib=int(next(x.split()[1] for x in Path('/proc/self/status').read_text().splitlines() if x.startswith('VmHWM'))))


def run(root,threads):
    import numpy as np
    import torch
    import snowballstemmer
    from transformers import AutoModel,AutoTokenizer
    data,counts,parent=load(root);indices=choose(len(data),8);rows=[data[i] for i in indices]
    sample=digest(json.dumps([(i,[(sorted(q['valid']),sorted(q['gold'])) for q in data[i][1]]) for i in indices],separators=(',',':')).encode());dp='search_document: ';qp='search_query: '
    docs=sorted({dp+t for ds,_ in rows for lang in LANGS for t in ds[lang].values()},key=lambda s:(len(s),s));queries=sorted({qp+q[lang] for _,qs in rows for q in qs for lang in LANGS},key=lambda s:(len(s),s));di={t:i for i,t in enumerate(docs)};qi={t:i for i,t in enumerate(queries)}
    require(digest((root/'model/model.safetensors').read_bytes())==USER_SHA,'weights');torch.set_num_threads(threads);torch.set_num_interop_threads(1)
    net=AutoModel.from_pretrained(str(root/'model'),local_files_only=True,trust_remote_code=False,attn_implementation='sdpa').eval();tok=AutoTokenizer.from_pretrained(str(root/'model'),local_files_only=True,trust_remote_code=False);require(tok.pad_token_id==50283,'pad')
    qv,qr=encode(net,tok,queries,512);v512,r512=encode(net,tok,docs,512);v2048,r2048=encode(net,tok,docs,2048)
    totals=defaultdict(lambda:defaultdict(lambda:defaultdict(Counter)));paired=defaultdict(Counter);audits=0
    stemmers={lang:snowballstemmer.stemmer(name) for lang,name in [('ru','russian'),('en','english')]}
    for ds,qs in rows:
        stem={lang:{i:stem_text(stemmers[lang],t) for i,t in ds[lang].items()} for lang in LANGS}
        for q in qs:
            ids=sorted(q['valid'])
            for lang in LANGS:accumulate(totals,bm25(stem[lang],stem_text(stemmers[lang],q[lang]),q['valid']),q,ds['ru'],'stem_'+lang)
            for ql in LANGS:
                query=qv[qi[qp+q[ql]]].astype(np.float64)
                for dl in LANGS:
                    arm=ql+'_'+dl;ix=[di[dp+ds[dl][i]] for i in ids];ranks=[]
                    for cap,v in ((512,v512),(2048,v2048)):
                        matrix=v[ix].astype(np.float64);s=matrix@query;r=sorted(range(len(ids)),key=lambda j:(-s[j],ids[j]));rank=[ids[j] for j in r];ranks.append(rank)
                        if audits<8:
                            alt=sorted(range(len(ids)),key=lambda j:(-math.fsum(float(a)*float(b) for a,b in zip(matrix[j],query,strict=True)),ids[j]));require(alt==r,'independent ranking');audits+=1
                        accumulate(totals,rank,q,ds['ru'],f'{arm}_{cap}')
                    for k in KS:paired_update(paired[f'{arm}@{k}'],score(ranks[0],q['gold'],ds['ru'],k),score(ranks[1],q['gold'],ds['ru'],k))
    return dict(parent_sample=parent,subset_sha=sample,dialogues=len(rows),question_pairs=sum(len(qs) for _,qs in rows),gold=sum(len(q['gold']) for _,qs in rows for q in qs),unique_documents=len(docs),unique_queries=len(queries),threads=threads,model_sha=USER_SHA,query_runtime=qr,document_runtime={'512':r512,'2048':r2048},independent_ranking_checks=audits,metrics=plain(totals),paired={k:dict(v) for k,v in paired.items()})

if __name__=='__main__':
    import os
    root=Path(os.environ['RUMBA_SCRATCH']);require(root.is_dir() and not root.is_symlink() and root.stat().st_mode&0o077==0,'private scratch')
    print(json.dumps(run(root,4),sort_keys=True,indent=2))
