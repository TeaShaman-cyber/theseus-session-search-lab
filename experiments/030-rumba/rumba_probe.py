"""Paired Russian/English session retrieval on upstream RUMBA; aggregate output only."""
from collections import Counter, defaultdict
from datetime import datetime
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys
import time
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[1]))
from session_search.search import fts_tokens

REVISION='da9cf5baf5ccc43ec098d00df2355e07b2964372'
FILES={'ru':('data_locomo_format.json','60d5d3c8f16f61282e5e0c71eae96a013575376b49add4fc6ef888b25dfd3e9e'),'en':('data_locomo_format_en.json','75e3eb236c916af3c906cd872a97a24141fc94c8a853912a0821ba4ca812010b')}
KS=(1,3,5,10)
LANGS=('ru','en')
E5_SHA='dd476dd0c2514e9b9be83aeb3853fac0763e0bdf4a71645407587d77c48a2d88'
E5_TOK_SHA='0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39'
USER_SHA='f4fb765b2302192d3ac2315fd3ee0951f23efca4ad4ad19636b637e81d790529'

def require(ok,label):
    if not ok:raise ValueError(label)

def digest(raw):return hashlib.sha256(raw).hexdigest()

def evidence(values):
    out=set()
    for value in values:
        m=re.fullmatch(r'[Dd](\d+)',value) if isinstance(value,str) else None
        require(m is not None,'evidence identity')
        out.add(int(m.group(1)))
    require(bool(out),'empty evidence')
    return out

def available(dates,cut):
    stamp=datetime.fromisoformat(cut.replace('Z','+00:00'))
    return {i for i,t in dates.items() if datetime.fromisoformat(t.replace('Z','+00:00'))<stamp}

def sessions(row):
    c=row['conversation'];ids=sorted(int(k[8:]) for k in c if re.fullmatch(r'session_\d+',k))
    texts={i:'\n'.join(m['text'] for m in c[f'session_{i}']) for i in ids}
    dates={i:c[f'session_{i}_date_time'] for i in ids}
    identities={i:[m['dia_id'] for m in c[f'session_{i}']] for i in ids}
    return texts,dates,identities

def load(root):
    data={}
    for lang,(name,sha) in FILES.items():
        raw=(root/name).read_bytes();require(digest(raw)==sha,'source digest');data[lang]=json.loads(raw)
    require(len(data['ru'])==len(data['en'])==85,'dialogue roster')
    count=Counter();out=[];sample=[]
    for a,b in zip(data['ru'],data['en'],strict=True):
        require(a['dialogue_id']==b['dialogue_id'],'dialogue alignment')
        ru,dates,ids=sessions(a);en,dates2,ids2=sessions(b)
        require(dates==dates2 and ids==ids2 and ru.keys()==en.keys(),'session alignment')
        count['sessions']+=len(ru);count['messages']+=sum(map(len,ids.values()));queries=[]
        for j,(x,y) in enumerate(zip(a['qa'],b['qa'],strict=True)):
            count['questions']+=1
            require(x['category']==y['category'] and x['question_date']==y['question_date'],'question alignment')
            gold=evidence(x['evidence']);gold_en=evidence(y['evidence']);valid=available(dates,x['question_date'])
            require(gold<=ru.keys() and gold_en<=en.keys(),'source evidence')
            if gold!=gold_en:count['label_mismatch']+=1;continue
            if not gold<=valid:count['cutoff_excluded']+=1;continue
            category,scope,temporal=x['category'].split(', ')
            if category=='Abstention':count['abstention_excluded']+=1;continue
            count['eligible']+=1;count[scope]+=1;sample.append((a['dialogue_id'],j,sorted(gold),sorted(valid)))
            queries.append(dict(ru=x['question'],en=y['question'],gold=gold,valid=valid,scope=scope,category=category,temporal=temporal))
        out.append(({'ru':ru,'en':en},queries))
    require(count['questions']==1543 and count['eligible']==1388 and count['sessions']==4031,'sample roster')
    return out,dict(count),digest(json.dumps(sample,separators=(',',':'),ensure_ascii=False).encode())

def bm25(documents,query,valid):
    terms=list(dict.fromkeys(fts_tokens(query)))
    if not terms:return []
    expr=' OR '.join('"'+t.replace('"','""')+'"' for t in terms)
    # Index only available history: no future documents affect IDF.
    with sqlite3.connect(':memory:') as con:
        con.execute('CREATE VIRTUAL TABLE idx USING fts5(body)')
        con.executemany('INSERT INTO idx(rowid,body) VALUES(?,?)',((i,documents[i]) for i in sorted(valid)))
        return [r[0] for r in con.execute('SELECT rowid FROM idx WHERE idx MATCH ? ORDER BY bm25(idx),rowid',(expr,))]

def fuse(left,right):
    scores=defaultdict(Fraction)
    for r in (left,right):
        for n,i in enumerate(r,1):scores[i]+=Fraction(1,60+n)
    return sorted(scores,key=lambda i:(-scores[i],i))

def score(rank,gold,source,k):
    r=rank[:k];require(len(r)==len(set(r)) and set(r)<=source.keys(),'result roster')
    n=len(set(r)&gold)
    return dict(hits=n,required=len(gold),complete=int(gold<=set(r)),no_hits=int(n==0),sessions=len(r),source_bytes=sum(len(source[i].encode()) for i in r),queries=1)

def accumulate(totals,rank,q,source,arm):
    require(set(rank)<=q['valid'],'future result')
    for k in KS:
        m=score(rank,q['gold'],source,k)
        for group in ('all',q['scope'],q['temporal']):totals[arm][group][str(k)].update(m)

def plain(totals):return {a:{g:{k:dict(v) for k,v in ks.items()} for g,ks in groups.items()} for a,groups in totals.items()}

def lexical(root):
    data,count,sample=load(root);totals=defaultdict(lambda:defaultdict(lambda:defaultdict(Counter)))
    start=time.monotonic()
    for docs,qs in data:
        for q in qs:
            ranks={}
            for ql in LANGS:
                for dl in LANGS:
                    arm=ql+'_'+dl;r=bm25(docs[dl],q[ql],q['valid']);ranks[arm]=r;accumulate(totals,r,q,docs['ru'],arm)
            for dl in LANGS:
                accumulate(totals,fuse(ranks['ru_'+dl],ranks['en_'+dl]),q,docs['ru'],f'paired_query_{dl}')
    return dict(source_revision=REVISION,source_sha256=FILES,counts=count,sample_sha=sample,metrics=plain(totals),seconds=round(time.monotonic()-start,3))

def reference_batch(reference,texts):
    full=reference(texts,truncation=False,padding=False,return_attention_mask=False,verbose=False)['input_ids']
    bounded=reference(texts,truncation=True,max_length=512,padding=False,return_attention_mask=True)
    rows=[(ids,mask,[0]*len(ids)) for ids,mask in zip(bounded['input_ids'],bounded['attention_mask'],strict=True)]
    require(len(rows)==len(full)==len(texts) and all(0<len(ids)<=512 and len(mask)==len(ids) for ids,mask,_ in rows),'reference tokenizer roster')
    return rows,sum(len(ids)>512 for ids in full)


def encode(root,model,roster,threads):
    import numpy as np
    from tokenizers import Tokenizer
    t=Tokenizer.from_file(str(root/'model/tokenizer.json'));t.enable_truncation(max_length=512)
    pad=t.token_to_id('<pad>' if model=='e5' else '[PAD]');require(pad==(1 if model=='e5' else 50283),'pad identity')
    if model=='e5':
        import onnxruntime as ort
        require(digest((root/'model/model.onnx').read_bytes())==E5_SHA and digest((root/'model/tokenizer.json').read_bytes())==E5_TOK_SHA,'model digest')
        opts=ort.SessionOptions();opts.intra_op_num_threads=threads;opts.inter_op_num_threads=1
        session=ort.InferenceSession(str(root/'model/model.onnx'),opts,providers=['CPUExecutionProvider'])
        def forward(ids,mask,types):return session.run(None,{'input_ids':ids,'attention_mask':mask,'token_type_ids':types})[0]
    elif model=='user2':
        import torch
        from transformers import AutoModel, AutoTokenizer
        require(digest((root/'model/model.safetensors').read_bytes())==USER_SHA,'model digest');torch.set_num_threads(threads);torch.set_num_interop_threads(1)
        net=AutoModel.from_pretrained(str(root/'model'),local_files_only=True,trust_remote_code=False,attn_implementation='sdpa').eval()
        reference=AutoTokenizer.from_pretrained(str(root/'model'),local_files_only=True,trust_remote_code=False)
        require(reference.pad_token_id==pad,'reference pad identity')
        def forward(ids,mask,types):
            with torch.inference_mode():return net(input_ids=torch.from_numpy(ids),attention_mask=torch.from_numpy(mask)).last_hidden_state.numpy()
    else:raise ValueError('model')
    v=np.empty((len(roster),384),dtype=np.float32);truncated=0;tokens=0;start=time.monotonic()
    for off in range(0,len(roster),256):
        if model=='user2':
            enc,ntrunc=reference_batch(reference,roster[off:off+256])
        else:
            raw=t.encode_batch(roster[off:off+256]);ntrunc=sum(bool(x.overflowing) for x in raw);enc=[(x.ids,x.attention_mask,x.type_ids) for x in raw]
        order=sorted(range(len(enc)),key=lambda i:len(enc[i][0]));truncated+=ntrunc;tokens+=sum(len(x[0]) for x in enc)
        cur=0
        while cur<len(order):
            indices=order[cur:cur+8];width=max(len(enc[i][0]) for i in indices);n=len(indices)
            ids=np.full((n,width),pad,dtype=np.int64);mask=np.zeros_like(ids);types=np.zeros_like(ids)
            for j,i in enumerate(indices):
                token_ids,attention,token_types=enc[i];m=len(token_ids);ids[j,:m]=token_ids;mask[j,:m]=attention;types[j,:m]=token_types
            hidden=forward(ids,mask,types);m=mask[...,None];vec=(hidden*m).sum(1)/m.sum(1);vec/=np.linalg.norm(vec,axis=1,keepdims=True)
            require(vec.shape==(n,384) and np.isfinite(vec).all(),'vector');v[[off+i for i in indices]]=vec.astype(np.float32);cur+=n
        if off%1024==0:print(f'encoded {min(off+256,len(roster))}/{len(roster)}',file=sys.stderr,flush=True)
    require(np.max(np.abs(np.linalg.norm(v,axis=1)-1))<.001,'norm')
    return v,dict(vectors=len(v),tokens=tokens,truncated=truncated,seconds=round(time.monotonic()-start,3),peak_kib=int(next(x.split()[1] for x in Path('/proc/self/status').read_text().splitlines() if x.startswith('VmHWM'))))

def dense(root,model,threads):
    import math
    import numpy as np
    data,count,sample=load(root);dp,qp=('passage: ','query: ') if model=='e5' else ('search_document: ','search_query: ')
    docs=sorted({dp+t for ds,_ in data for lang in LANGS for t in ds[lang].values()},key=lambda s:(len(s),s));queries=sorted({qp+q[lang] for _,qs in data for q in qs for lang in LANGS},key=lambda s:(len(s),s))
    roster=docs+queries;v,runtime=encode(root,model,roster,threads);index={s:i for i,s in enumerate(roster)};require(len(index)==len(roster),'prefix collision')
    totals=defaultdict(lambda:defaultdict(lambda:defaultdict(Counter)));audit=0
    for ds,qs in data:
        for q in qs:
            ranks={}
            for ql in LANGS:
                for dl in LANGS:
                    ids=sorted(q['valid']);matrix=v[[index[dp+ds[dl][i]] for i in ids]].astype(np.float64);query=v[index[qp+q[ql]]].astype(np.float64);values=matrix@query
                    rank=sorted(range(len(ids)),key=lambda j:(-values[j],ids[j]));r=[ids[j] for j in rank]
                    if audit==0:
                        other=sorted(range(len(ids)),key=lambda j:(-math.fsum(float(a)*float(b) for a,b in zip(matrix[j],query,strict=True)),ids[j]));require(other==rank,'independent ranking');audit=len(ids)
                    arm=ql+'_'+dl;ranks[arm]=r;accumulate(totals,r,q,ds['ru'],arm)
            for dl in LANGS:accumulate(totals,fuse(ranks['ru_'+dl],ranks['en_'+dl]),q,ds['ru'],f'paired_query_{dl}')
    return dict(source_revision=REVISION,source_sha256=FILES,counts=count,sample_sha=sample,model=model,threads=threads,unique_documents=len(docs),unique_queries=len(queries),runtime=runtime,independent_rank_pairs=audit,metrics=plain(totals))

if __name__=='__main__':
    import os
    root=Path(os.environ['RUMBA_SCRATCH']);require(root.is_dir() and not root.is_symlink() and root.stat().st_mode&0o077==0,'private scratch')
    if sys.argv[1:]==['lexical']:result=lexical(root)
    elif len(sys.argv)==4 and sys.argv[1]=='dense':result=dense(root,sys.argv[2],int(sys.argv[3]))
    else:raise SystemExit('lexical|dense MODEL THREADS')
    print(json.dumps(result,sort_keys=True,indent=2))
