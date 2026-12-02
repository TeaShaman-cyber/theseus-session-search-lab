"""Bounded synthetic storage benchmark for the existing disposable lab only."""
import argparse
import json
import statistics
import time
from pathlib import Path
from urllib.request import Request, build_opener, HTTPRedirectHandler
import numpy as np

BASE='https://qdrant.int.exe.xyz'
NAME='theseus-ss412-scale-035'
P='/collections/'+NAME
CAP=106071
BATCH=256
SEED=412035
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

def require(ok,message):
    if not ok: raise ValueError(message)

def call(path,body=None,method=None):
    raw=None if body is None else json.dumps(body,separators=(',',':'),allow_nan=False).encode()
    require(raw is None or len(raw)<=2_000_000,'request bound')
    t=time.monotonic()
    with build_opener(NoRedirect()).open(Request(BASE+path,data=raw,method=method,headers={'Content-Type':'application/json'}),timeout=30) as r:
        data=json.loads(r.read(4_000_001))
    require(data['status']=='ok','qdrant status')
    return data['result'],time.monotonic()-t,len(raw or b'')

def roster():
    rng=np.random.default_rng(SEED)
    centers=rng.standard_normal((128,384),dtype=np.float32)
    x=rng.standard_normal((CAP,384),dtype=np.float32)
    for i in range(0,CAP,4096):
        x[i:i+4096]+=2*centers[np.arange(i,min(i+4096,CAP))%128]
    x/=np.linalg.norm(x,axis=1,keepdims=True)
    return x

def collections(): return {p['name'] for p in call('/collections')[0]['collections']}
def info():
    r=call(P)[0]
    return {k:r.get(k) for k in ('status','optimizer_status','points_count','indexed_vectors_count','segments_count')}
def count(): return call(P+'/points/count',{'exact':True})[0]['count']
def save(path,data):
    tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(data,indent=2)+'\n');tmp.replace(path)

def stage(path,target):
    require(target in (8192,32768,106071),'stage bound')
    if path.exists(): state=json.loads(path.read_bytes())
    else:
        require(not collections(),'nonempty cluster');require(target==8192,'first stage')
        state={'seed':SEED,'collection':NAME,'stages':[],'written':0,'pending':'create'};save(path,state)
        require(call(P,{'vectors':{'size':384,'distance':'Dot'}},'PUT')[0] is True,'create')
        require(call(P+'/index?wait=true',{'field_name':'generation','field_schema':'keyword'},'PUT')[0]['status']=='completed','index')
        state['pending']=None;save(path,state)
    require(not state['pending'] and collections()=={NAME},'reconcile pending or inventory')
    start=state['written'];require(count()==start and start<target,'count or target')
    x=roster();elapsed=[];wire=0;t=time.monotonic()
    for i in range(start,target,BATCH):
        j=min(i+BATCH,target)
        # 7 decimal places; readback/reference use the same rounded FP32 values.
        rows=np.round(x[i:j].astype(np.float64),7).tolist()
        points=[{'id':k,'vector':v,'payload':{'generation':'g1'}} for k,v in zip(range(i,j),rows,strict=True)]
        state['pending']=[i,j];save(path,state)
        r,dt,n=call(P+'/points?wait=true',{'points':points},'PUT');require(r['status']=='completed','upsert')
        elapsed.append(dt);wire+=n;state.update(written=j,pending=None);save(path,state)
    require(count()==target,'count readback')
    sample=sorted({0,start,target-1,target//2})
    rows=call(P+'/points',{'ids':sample,'with_vector':True,'with_payload':True})[0]
    require({p['id'] for p in rows}==set(sample),'sample roster')
    for p in rows:
        expected=np.round(x[p['id']].astype(np.float64),7).astype(np.float32)
        require(np.array_equal(np.asarray(p['vector'],dtype=np.float32),expected),'sample FP32')
        require(p['payload']=={'generation':'g1'},'payload')
    state['stages'].append({'n':target,'added':target-start,'batches':len(elapsed),'upload_s':round(time.monotonic()-t,3),'http_median_ms':round(statistics.median(elapsed)*1000,3),'wire_bytes':wire,'sample_exact':len(sample),'info':info()});save(path,state)
    print(json.dumps(state['stages'][-1]),flush=True)

def benchmark(path):
    state=json.loads(path.read_bytes());n=state['written'];require(not state['pending'] and count()==n,'pending or count')
    x=np.round(roster()[:n].astype(np.float64),7).astype(np.float32)
    rng=np.random.default_rng(SEED+1);ids=rng.choice(n,16,replace=False);queries=x[ids].copy()
    queries+=0.012*rng.standard_normal(queries.shape,dtype=np.float32);queries/=np.linalg.norm(queries,axis=1,keepdims=True)
    result={'n':n,'info':info(),'arms':{}}
    for exact in (True,False):
        lat=[];overlap=[];local=[]
        for q in queries:
            t=time.monotonic();scores=x@q;top=set(np.argsort(-scores)[:10].tolist());local.append(time.monotonic()-t)
            r,dt,_=call(P+'/points/query',{'query':q.tolist(),'filter':{'must':[{'key':'generation','match':{'value':'g1'}}]},'limit':10,'params':{'exact':exact},'with_payload':True})
            hits=r['points'];require(len(hits)==10 and all(h['payload']=={'generation':'g1'} for h in hits),'result membership')
            overlap.append(len(top&{h['id'] for h in hits})/10);lat.append(dt)
        result['arms']['exact' if exact else 'default']={'queries':16,'mean_recall_at10':statistics.mean(overlap),'min_recall_at10':min(overlap),'http_median_ms':statistics.median(lat)*1000,'http_max_ms':max(lat)*1000,'local_median_ms':statistics.median(local)*1000}
    require(result['arms']['exact']['min_recall_at10']==1,'exact mismatch')
    state.setdefault('benchmarks',[]).append(result);save(path,state);print(json.dumps(result),flush=True)

def delta(path):
    state=json.loads(path.read_bytes());require(not state['pending'] and state['written']==CAP and count()==CAP,'delta precondition')
    # Add 128 synthetic vectors, mark 128 old points outside active membership.
    rng=np.random.default_rng(SEED+2);x=rng.standard_normal((128,384),dtype=np.float32);x/=np.linalg.norm(x,axis=1,keepdims=True)
    x=np.round(x.astype(np.float64),7).astype(np.float32)
    points=[{'id':CAP+i,'vector':np.round(v.astype(np.float64),7).tolist(),'payload':{'generation':'g1'}} for i,v in enumerate(x)]
    removed=list(range(128));patch={'points':removed,'payload':{'generation':'retired'}}
    state['pending']='delta';save(path,state)
    t=time.monotonic();a,dt,wire=call(P+'/points?wait=true',{'points':points},'PUT');require(a['status']=='completed','delta upsert')
    b,dt2,wire2=call(P+'/points/payload?wait=true',patch,'POST');require(b['status']=='completed','delta membership')
    elapsed=time.monotonic()-t
    # Replay identical changes: counts must stay unchanged.
    require(call(P+'/points?wait=true',{'points':points},'PUT')[0]['status']=='completed','replay upsert')
    require(call(P+'/points/payload?wait=true',patch,'POST')[0]['status']=='completed','replay payload')
    require(count()==CAP+128,'delta physical count')
    def member_count(g):return call(P+'/points/count',{'exact':True,'filter':{'must':[{'key':'generation','match':{'value':g}}]}})[0]['count']
    require(member_count('g1')==CAP and member_count('retired')==128,'delta membership count')
    rows=call(P+'/points',{'ids':removed+list(range(CAP,CAP+128)),'with_vector':True,'with_payload':True})[0];require(len(rows)==256,'delta readback')
    original=roster();by={p['id']:p for p in rows};require(set(by)==set(removed+list(range(CAP,CAP+128))),'delta ids')
    for i,p in by.items():
        expected=np.round(original[i].astype(np.float64),7).astype(np.float32) if i<CAP else np.asarray(points[i-CAP]['vector'],dtype=np.float32)
        require(np.array_equal(np.asarray(p['vector'],dtype=np.float32),expected),'delta FP32');require(p['payload']=={'generation':'retired' if i<CAP else 'g1'},'delta payload')
    state['delta']={'new':128,'retired_memberships':128,'physical':CAP+128,'active':CAP,'replay_verified':True,'readback_vectors':256,'first_apply_s':elapsed,'wire_bytes':wire+wire2,'upsert_ms':dt*1000,'membership_ms':dt2*1000,'info':info()};state['pending']=None;save(path,state);print(json.dumps(state['delta']),flush=True)

def after_delta(path):
    state=json.loads(path.read_bytes());require(not state['pending'] and state['delta']['replay_verified'] and count()==CAP+128,'delta receipt')
    raw=roster();rng=np.random.default_rng(SEED+2);new=rng.standard_normal((128,384),dtype=np.float32);new/=np.linalg.norm(new,axis=1,keepdims=True)
    x=np.concatenate((np.round(raw[128:].astype(np.float64),7).astype(np.float32),np.round(new.astype(np.float64),7).astype(np.float32)))
    # Four retired, four newly inserted, eight retained synthetic query vectors.
    queries=np.concatenate((raw[:4],new[:4],raw[128:136]))
    result={}
    for exact in (True,False):
        overlap=[];lat=[]
        for q in queries:
            top=set((np.argsort(-(x@q))[:10]+128).tolist())
            hits,dt,_=call(P+'/points/query',{'query':q.tolist(),'filter':{'must':[{'key':'generation','match':{'value':'g1'}}]},'limit':10,'params':{'exact':exact},'with_payload':True})
            rows=hits['points'];require(len(rows)==10 and all(r['id']>=128 and r['payload']=={'generation':'g1'} for r in rows),'retired point returned');overlap.append(len(top&{r['id'] for r in rows})/10);lat.append(dt)
        result['exact' if exact else 'default']={'queries':16,'mean_recall_at10':statistics.mean(overlap),'min_recall_at10':min(overlap),'http_median_ms':statistics.median(lat)*1000,'http_max_ms':max(lat)*1000}
    require(result['exact']['min_recall_at10']==1,'post-delta exact mismatch');state['after_delta']=result;save(path,state);print(json.dumps(result),flush=True)

def retire(path):
    state=json.loads(path.read_bytes());require(state['collection']==NAME and collections()=={NAME},'cleanup ownership')
    require(call(P,method='DELETE')[0] is True,'delete');require(not collections(),'cleanup readback');state['cleanup_verified']=True;save(path,state);print('CLEANUP_VERIFIED',flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('action',choices=['stage','benchmark','delta','after-delta','retire']);p.add_argument('receipt',type=Path);p.add_argument('--target',type=int);a=p.parse_args()
    if a.action=='stage':stage(a.receipt,a.target)
    elif a.action=='benchmark':benchmark(a.receipt)
    elif a.action=='delta':delta(a.receipt)
    elif a.action=='after-delta':after_delta(a.receipt)
    else:retire(a.receipt)
