"""Matched source-budget window retrieval; no raw dataset or vectors in output."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys
import time
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/'027-groupassist-budget'))
from budget_probe import SAMPLE_SHA, MODEL_SHA, TOKENIZER_SHA, rank_lexical
from groupassist_probe import load, mask, require, digest

ARMS=('zh1','zh5','en1','en5')
CAPS=tuple((n,b) for n in (5,20,50) for b in (4096,16384))
RANK_CAP=150


def units(rows,width,stride):
    require(1<=stride<=width,'window')
    return [(tuple(r[0] for r in rows[i:i+width]),'\n'.join(r[2] for r in rows[i:i+width])) for i in range(0,len(rows),stride)]


def pack(ranks,blocks,source,limit,byte_cap):
    found=set();size=0
    for i in ranks:
        extra=set(blocks[i][0])-found
        added=sum(len(source[j].encode()) for j in extra)
        if len(found)+len(extra)<=limit and size+added<=byte_cap:
            found.update(extra);size+=added
    return found


def metrics(found,gold,source):
    require(found<=set(source),'source identity')
    hits=len(found&gold)
    return dict(hits=hits,required=len(gold),complete=int(gold<=found),no_hits=int(not hits),messages=len(found),text_bytes=sum(len(source[i].encode()) for i in found),queries=1)


def cases(root,arm):
    require(arm in ARMS,'arm');zh,_,_,sample=load(root)
    en=json.loads((root/'contexts_en.json').read_bytes())
    require(digest(json.dumps([f['iid'] for _,f,_,_ in sample],separators=(',',':')).encode())==SAMPLE_SHA,'sample identity')
    width=int(arm[-1]);out=[]
    for cell,f,item,(idx,gold) in sample:
        g=f['gid'];original=zh[g];ref=en[g] if arm.startswith('en') else original
        rows=[(i,mask(original[i][2]),mask(ref[i][2])) for i in idx if original[i][2].strip()]
        require(all(r[2].strip() for r in rows),'empty projection')
        source={i:t for i,t,_ in rows};require(gold<=set(source),'gold identity')
        blocks=units(rows,width,width)
        require([i for ids,_ in blocks for i in ids]==list(source),'partition')
        out.append((cell,source,blocks,mask(item['query']),gold))
    return out


def evaluate(rows,rankings):
    sums=defaultdict(Counter);cells=defaultdict(lambda:defaultdict(Counter));unit_counts=defaultdict(Counter)
    for (cell,source,blocks,q,gold),ranks in zip(rows,rankings,strict=True):
        require(len(set(ranks))==len(ranks) and all(0<=i<len(blocks) for i in ranks),'rank roster')
        for n,b in CAPS:
            name=f'm{n}_b{b}';value=metrics(pack(ranks[:RANK_CAP],blocks,source,n,b),gold,source)
            sums[name].update(value);cells[cell][name].update(value)
        for k in (5,20,50):
            found={i for j in ranks[:k] for i in blocks[j][0]};unit_counts[str(k)].update(metrics(found,gold,source))
    return dict(budgets={k:dict(v) for k,v in sums.items()},by_cell={c:{k:dict(v) for k,v in m.items()} for c,m in cells.items()},equal_units_diagnostic={k:dict(v) for k,v in unit_counts.items()})


def lexical(root):
    result={}
    for arm in ('zh1','zh5'):
        rows=cases(root,arm);ranks=[rank_lexical([t for _,t in blocks],q,True,50) for _,_,blocks,q,_ in rows]
        result[arm]=evaluate(rows,ranks)
    return dict(sample_sha=SAMPLE_SHA,arms=result)


def dense(root,arm,threads):
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer
    rows=cases(root,arm)
    docs=sorted({'passage: '+t for _,_,blocks,_,_ in rows for _,t in blocks},key=lambda t:(len(t),t))
    roster=docs+['query: '+q for _,_,_,q,_ in rows]
    model=root/'model/model.onnx';tok=root/'model/tokenizer.json'
    require(digest(model.read_bytes())==MODEL_SHA and digest(tok.read_bytes())==TOKENIZER_SHA,'weights')
    opts=ort.SessionOptions();opts.intra_op_num_threads=threads;opts.inter_op_num_threads=1
    session=ort.InferenceSession(str(model),opts,providers=['CPUExecutionProvider']);tokenizer=Tokenizer.from_file(str(tok));tokenizer.enable_truncation(max_length=512)
    require(tokenizer.token_to_id('<pad>')==1,'pad identity')
    vectors=np.empty((len(roster),384),dtype=np.float32);truncated=0;tokens=0;started=time.monotonic();batch_count=0
    for start in range(0,len(roster),1024):
        enc=tokenizer.encode_batch(roster[start:start+1024]);ordered=sorted(range(len(enc)),key=lambda i:len(enc[i].ids));offset=0
        truncated+=sum(bool(x.overflowing) for x in enc);tokens+=sum(len(x.ids) for x in enc)
        while offset<len(ordered):
            # Bound padded token count and attention work; longest input determines batch.
            width=len(enc[ordered[offset]].ids);cap=32 if width<=64 else 16 if width<=128 else 8 if width<=256 else 4
            ids=ordered[offset:offset+cap];width=max(len(enc[i].ids) for i in ids)
            # Do not let a batch straddle a length class.
            max_batch=32 if width<=64 else 16 if width<=128 else 8 if width<=256 else 4
            ids=ids[:max_batch];width=max(len(enc[i].ids) for i in ids)
            token_ids=np.full((len(ids),width),1,dtype=np.int64);attention=np.zeros_like(token_ids);types=np.zeros_like(token_ids)
            for j,i in enumerate(ids):
                e=enc[i];n=len(e.ids);token_ids[j,:n]=e.ids;attention[j,:n]=e.attention_mask;types[j,:n]=e.type_ids
            hidden=session.run(None,{'input_ids':token_ids,'attention_mask':attention,'token_type_ids':types})[0];m=attention[...,None]
            v=(hidden*m).sum(1)/m.sum(1);v/=np.linalg.norm(v,axis=1,keepdims=True)
            require(v.shape==(len(ids),384) and np.isfinite(v).all(),'vector')
            vectors[[start+i for i in ids]]=v.astype(np.float32);offset+=len(ids);batch_count+=1
        print(f'encoded {min(start+1024,len(roster))}/{len(roster)}',file=sys.stderr,flush=True)
    elapsed=time.monotonic()-started
    require(np.isfinite(vectors).all() and np.max(np.abs(np.linalg.norm(vectors,axis=1)-1))<.001,'vector integrity')
    index={t:i for i,t in enumerate(docs)};rankings=[];audit_pairs=0
    for j,(_,_,blocks,_,_) in enumerate(rows):
        matrix=vectors[[index['passage: '+t] for _,t in blocks]].astype(np.float64);q=vectors[len(docs)+j].astype(np.float64)
        s=matrix@q;r=sorted(range(len(blocks)),key=lambda i:(-s[i],i));rankings.append(r[:RANK_CAP])
        if j==0:
            import math
            independent=sorted(range(len(blocks)),key=lambda i:(-math.fsum(float(a)*float(b) for a,b in zip(matrix[i],q,strict=True)),i));require(independent==r,'independent ranking');audit_pairs=len(blocks)
    result=evaluate(rows,rankings)
    return dict(sample_sha=SAMPLE_SHA,arm=arm,model_sha=MODEL_SHA,tokenizer_sha=TOKENIZER_SHA,unique_documents=len(docs),queries=len(rows),vector_count=len(vectors),dimensions=384,truncated=truncated,input_tokens=tokens,batches=batch_count,threads=threads,seconds=round(elapsed,3),peak_kib=int(next(x.split()[1] for x in Path('/proc/self/status').read_text().splitlines() if x.startswith('VmHWM'))),independent_rank_pairs=audit_pairs,metrics=result)

if __name__=='__main__':
    import os
    root=Path(os.environ['GROUPASSIST_SCRATCH']);require(root.is_dir() and not root.is_symlink() and root.stat().st_mode&0o077==0,'private scratch')
    if sys.argv[1:]==['lexical']:result=lexical(root)
    elif len(sys.argv)==4 and sys.argv[1]=='dense':result=dense(root,sys.argv[2],int(sys.argv[3]))
    else:raise SystemExit('lexical|dense ARM THREADS')
    print(json.dumps(result,sort_keys=True,indent=2))
