"""Bounded local embedding reranking, aggregate-only external dialogue evaluation."""
from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
import time
from urllib.request import Request, build_opener, ProxyHandler
from urllib.error import HTTPError, URLError
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/'027-groupassist-budget'))
sys.path.insert(0,str(HERE.parent/'020-evidence-retrieval'))
from budget_probe import cases, rank_lexical, compact_metrics, SAMPLE_SHA
from evidence_probe import PROFILES, admit as validate
from cloud_embedding_quality import NoRedirect
from groupassist_probe import require, digest

KS=(5,10,20)
CAP=20
HOST='http://127.0.0.1:18089'
RUNTIME_SHA='a2030e4080284c345ff31209ca4db1221ff31c3e9fa418a326f5740682d73ed2'

def profiles():return {k:PROFILES[k] for k in ('harrier06','nemotron')}

def rerank(ranks,scores):
    require(len(set(ranks))==len(ranks) and all(math.isfinite(scores[i]) for i in ranks),'ranking roster')
    return sorted(ranks,key=lambda i:-scores[i])

def rank_groups(ranks,texts,positions,k):
    groups={}
    for i in ranks:groups.setdefault(texts[i],set()).add(positions[i])
    return list(groups.values())[:k]

def plan(root,name):
    p=profiles()[name]; rows=[]; docs=set()
    for cell,texts,pos,q,gold in cases(root):
        rank=rank_lexical(texts,q,True,20)[:CAP]
        docs.update(texts[i] for i in rank);rows.append((cell,texts,pos,q,gold,rank))
    ordered=sorted(docs,key=lambda t:(len(t),t))
    roster=[p['doc_prefix']+t for t in ordered]+[p['query_prefix']+r[3] for r in rows]
    require(len(ordered)==599 and len(rows)==32,'fixed shortlist roster')
    return rows,ordered,roster

def request(opener,path,body):
    data=json.dumps(body,ensure_ascii=False,separators=(',',':')).encode()
    try:
        with opener.open(Request(HOST+path,data=data,headers={'Content-Type':'application/json'}),timeout=120) as r:
            raw=r.read(8*1024*1024+1);require(r.status==200 and len(raw)<=8*1024*1024,'response bound')
    except HTTPError as exc:
        # Never emit response text: a server error may quote the input.
        try: message=str(json.loads(exc.read(65536)).get('error',{}).get('message','')).casefold()
        except (ValueError,TypeError,AttributeError): message=''
        category=next((x for x in ('context','batch','too large','tokens','memory') if x in message),'other')
        raise ValueError(f'local inference HTTP {exc.code}: {category}') from None
    except (URLError,TimeoutError) as exc:
        raise ValueError(f'local inference transport: {type(exc).__name__}') from None
    return json.loads(raw)

def encode(root,name,start,end):
    import os
    p=profiles()[name];_,_,roster=plan(root,name)
    require(0<=start<end<=len(roster),'chunk')
    model=root/'model.gguf';runtime=root/'runtime/llama-b12900/llama-server'
    require(model.stat().st_size==p['size'] and hashlib.file_digest(model.open('rb'),'sha256').hexdigest()==p['sha'],'weights')
    threads=2 if name=='harrier06' else 4
    env=dict(os.environ,LD_LIBRARY_PATH=str(runtime.parent))
    args=[str(runtime),'--model',str(model),'--alias',name,'--embedding','--pooling',p['pooling'],'--embd-normalize','2','--ctx-size','4096','--batch-size','2048','--ubatch-size','512','--parallel','4','--threads',str(threads),'--threads-batch',str(threads),'--n-gpu-layers','0','--host','127.0.0.1','--port','18089','--no-webui','--log-disable']
    opener=build_opener(ProxyHandler({}),NoRedirect());proc=subprocess.Popen(args,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    vectors=[];trunc=0;tokens=0;peak=0;started=time.monotonic()
    try:
        for _ in range(90):
            require(proc.poll() is None,'server exited')
            try:
                with opener.open(HOST+'/health',timeout=1) as r:
                    if r.status==200:break
            except OSError:pass
            time.sleep(1)
        else:raise ValueError('server readiness')
        ready=time.monotonic();
        for off in range(start,end,4):
            batch=[]
            for t in roster[off:min(end,off+4)]:
                ids=request(opener,'/tokenize',dict(content=t,add_special=True,parse_special=False))['tokens']
                require(isinstance(ids,list) and ids and all(type(i) is int and i>=0 for i in ids),'token roster')
                trunc+=len(ids)>512;batch.append(ids[:512]);tokens+=len(batch[-1])
            response=request(opener,'/v1/embeddings',dict(model=name,input=batch,encoding_format='float'))
            vectors.extend(validate(name,response,len(batch)))
            peak=max(peak,int(next(x.split()[1] for x in Path(f'/proc/{proc.pid}/status').read_text().splitlines() if x.startswith('VmHWM'))))
    finally:
        proc.terminate()
        try:proc.wait(timeout=10)
        except subprocess.TimeoutExpired:proc.kill();proc.wait()
    require(len(vectors)==end-start,'coverage')
    raw=json.dumps(vectors,separators=(',',':')).encode();vpath=root/f'{name}-vectors-{start}-{end}.json'
    with vpath.open('xb') as f:f.write(raw)
    receipt=dict(start=start,end=end,vector_sha=digest(raw),roster_sha=digest(json.dumps(roster[start:end],ensure_ascii=False,separators=(',',':')).encode()),truncated=trunc,tokens=tokens,server_peak_kib=peak,load_seconds=round(ready-started,3),seconds=round(time.monotonic()-ready,3))
    with (root/f'{name}-chunk-{start}-{end}.json').open('x') as f:json.dump(receipt,f,sort_keys=True)
    print(json.dumps({k:v for k,v in receipt.items() if not k.endswith('_sha')}))

def evaluate(root,name):
    p=profiles()[name];rows,docs,roster=plan(root,name);vectors=[];chunks=[];cursor=0
    for path in sorted(root.glob(f'{name}-chunk-*.json'),key=lambda p:int(p.stem.split('-')[-2])):
        r=json.loads(path.read_bytes());a,b=r['start'],r['end'];require(a==cursor and b>a,'contiguous coverage')
        raw=(root/f'{name}-vectors-{a}-{b}.json').read_bytes();require(digest(raw)==r['vector_sha'] and digest(json.dumps(roster[a:b],ensure_ascii=False,separators=(',',':')).encode())==r['roster_sha'],'chunk identity')
        v=json.loads(raw);require(len(v)==b-a and all(len(x)==p['dim'] and abs(math.hypot(*x)-1)<.001 for x in v),'vector integrity');vectors.extend(v);cursor=b
        chunks.append({k:v for k,v in r.items() if not k.endswith('_sha')})
    require(cursor==len(roster),'incomplete vector coverage');index={t:i for i,t in enumerate(docs)}
    totals=defaultdict(Counter);paired=defaultdict(Counter);cells=defaultdict(lambda:defaultdict(Counter));shortlist_hits=0
    for j,(cell,texts,pos,q,gold,rank) in enumerate(rows):
        query=vectors[len(docs)+j];scores={i:math.fsum(a*b for a,b in zip(vectors[index[texts[i]]],query,strict=True)) for i in rank}
        ranked=rerank(rank,scores);require(set(ranked)==set(rank),'rerank scope');shortlist_hits+=len({pos[i] for i in rank}&gold)
        for k in KS:
            r={arm:compact_metrics(rank_groups(order,texts,pos,k),gold,dict(zip(pos,texts,strict=True))) for arm,order in [('cjk',rank),('dense_rerank',ranked)]}
            for arm,v in r.items():totals[f'{arm}@{k}'].update(v);cells[cell][f'{arm}@{k}'].update(v)
            delta=r['dense_rerank']['hits']-r['cjk']['hits'];paired[str(k)]['gain' if delta>0 else 'loss' if delta<0 else 'tie']+=1
    require(shortlist_hits==32,'shortlist gold ceiling')
    return dict(model=name,profile={k:v for k,v in p.items() if k!='url'},runtime_sha=RUNTIME_SHA,sample_sha=SAMPLE_SHA,unique_documents=len(docs),queries=len(rows),shortlist_gold=shortlist_hits,vector_count=len(vectors),chunks=chunks,metrics={k:dict(v) for k,v in totals.items()},by_cell={c:{k:dict(v) for k,v in m.items()} for c,m in cells.items()},paired={k:dict(v) for k,v in paired.items()})

if __name__=='__main__':
    import os
    root=Path(os.environ['GROUPASSIST_SCRATCH']);require(root.is_dir() and not root.is_symlink() and root.stat().st_mode&0o077==0,'private scratch')
    mode,name=sys.argv[1:3];p=profiles()[name]
    if mode=='profile':print(json.dumps(p))
    elif mode=='encode':encode(root,name,int(sys.argv[3]),int(sys.argv[4]))
    elif mode=='evaluate':print(json.dumps(evaluate(root,name),sort_keys=True,indent=2))
    else:raise SystemExit('profile|encode|evaluate MODEL')
