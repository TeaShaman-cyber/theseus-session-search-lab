"""Bounded synthetic experiment; existing cluster only, no corpus input."""
import hashlib,json,math,sqlite3,statistics,struct,time,uuid
from pathlib import Path
from urllib.request import Request,build_opener,HTTPRedirectHandler
from urllib.error import HTTPError
from session_search.local_user2 import User2Encoder
from session_search.local_semantic import RECIPE,vector_blob

ROOT=Path(__file__).resolve().parents[2]
SOURCE=ROOT/'experiments/016-multilingual-ranking/result/receipt.json'
COLLECTION='theseus-ss412-user2-pilot-034'
BASE='https://qdrant.int.exe.xyz'
P='/collections/'+COLLECTION
TIMES={}
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def require(ok,message):
    if not ok: raise ValueError(message)


def call(label,path,body=None,method=None):
    raw=None if body is None else json.dumps(body,allow_nan=False).encode()
    require(raw is None or len(raw)<2_000_000,'request bound')
    start=time.monotonic()
    try:
        with build_opener(NoRedirect()).open(Request(BASE+path,data=raw,method=method,headers={'Content-Type':'application/json'}),timeout=15) as r:
            data=json.loads(r.read(4_000_001))
    except HTTPError as exc:
        raise ValueError(f'{label}: HTTP {exc.code}: {exc.read(2048).decode(errors="replace")}') from None
    TIMES.setdefault(label,[]).append(round((time.monotonic()-start)*1000,3))
    require(data['status']=='ok','qdrant status')
    return data['result']


def content_id(text):
    return str(uuid.uuid5(uuid.NAMESPACE_URL,RECIPE+'\0'+hashlib.sha256(text.encode()).hexdigest()))


def canonical(v):return list(struct.unpack('<384f',vector_blob(v)))


def encode(encoder,items,query):
    return [canonical(v) for i in range(0,len(items),8) for v in encoder.encode(items[i:i+8],query=query)]


def filter_gen(g):return {'must':[{'key':'generations','match':{'value':g}}]}


def readback(points):
    got=call('readback',P+'/points',{'ids':list(points),'with_payload':True,'with_vector':True})
    require(len(got)==len(points),'roster size');by={p['id']:p for p in got}
    require(set(by)==set(points),'roster ids')
    for i,p in points.items():
        require(by[i]['payload']==p['payload'],'payload mismatch')
        require(vector_blob(by[i]['vector'])==vector_blob(p['vector']),'FP32 mismatch')


def count(g,n):
    require(call('count',P+'/points/count',{'exact':True,'filter':filter_gen(g)})['count']==n,'membership count')


def upsert(points):
    require(call('upsert',P+'/points?wait=true',{'points':list(points)},'PUT')['status']=='completed','upsert')


def update_payload(p):
    require(call('payload_update',P+'/points/payload?wait=true',{'points':[p['id']],'payload':p['payload']},'POST')['status']=='completed','payload update')


def compare(db,queries,g,expected):
    checks=0;max_error=0.;local_ms=[];overlap=[]
    for q in queries:
        start=time.monotonic();scores=[(math.fsum(a*b for a,b in zip(q,struct.unpack('<384f',v),strict=True)),i) for i,v in db.execute('select id,vector from vectors where '+('g1=1' if g=='g1' else 'g2=1'))];scores.sort(reverse=True);local_ms.append((time.monotonic()-start)*1000)
        truth=scores[:5];require(len(scores)==expected,'local membership')
        for exact in (True,False):
            hits=call('exact_query' if exact else 'default_query',P+'/points/query',{'query':q,'filter':filter_gen(g),'limit':5,'params':{'exact':exact},'with_payload':True})['points']
            require(len(hits)==len(truth),'query count');ids={i for _,i in truth};got={h['id'] for h in hits};overlap.append(len(ids&got)/len(ids));require(got==ids,'top5 set mismatch')
            for h in hits:
                require(g in h['payload']['generations'],'wrong generation')
                score=dict((i,s) for s,i in truth)[h['id']];err=abs(score-h['score']);max_error=max(max_error,err);require(err<=1e-5,'score error')
            require(all(hits[i]['score']>=hits[i+1]['score'] for i in range(len(hits)-1)),'score order');checks+=1
    return {'checks':checks,'min_top5_overlap':min(overlap),'max_abs_score_error':max_error,'local_median_ms':statistics.median(local_ms)}


def run(model):
    raw=SOURCE.read_bytes();data=json.loads(raw);docs=data['docs'];queries=data['queries'];require(len(docs)==36 and len(queries)==18,'fixture roster')
    require(not call('list', '/collections')['collections'],'expected empty cluster')
    e=User2Encoder(model);start=time.monotonic();vectors=encode(e,[d['text'] for d in docs[:18]],False);first_s=time.monotonic()-start
    start=time.monotonic();more=encode(e,[d['text'] for d in docs[18:]],False);second_s=time.monotonic()-start
    q=encode(e,[x['text'] for x in queries],True);points={}
    for i,(doc,vec) in enumerate(zip(docs,vectors+more,strict=True)):
        key=content_id(doc['text']);require(key not in points,'duplicate fixture');points[key]={'id':key,'vector':vec,'payload':{'recipe':RECIPE,'synthetic_id':doc['id'],'occurrences':[doc['id']],'generations':['g1'] if i<18 else ['g2']}}
    before=list(points)[:18];after=list(points)[18:];db=sqlite3.connect(':memory:');db.execute('create table vectors(id text primary key,vector blob,g1 int,g2 int)');db.executemany('insert into vectors values(?,?,?,?)',[(i,vector_blob(p['vector']),int(i in before),int(i!=before[0])) for i,p in points.items()]);require(call('create',P,{'vectors':{'size':384,'distance':'Dot'}},'PUT') is True,'create')
    result=None
    try:
        require(call('index',P+'/index?wait=true',{'field_name':'generations','field_schema':'keyword'},'PUT')['status']=='completed','generation index')
        upsert(points[i] for i in before);readback({i:points[i] for i in before});count('g1',18);initial=compare(db,q,'g1',18)
        upsert(points[i] for i in after)
        for i in before[1:]:points[i]['payload']['generations'].append('g2');update_payload(points[i])
        duplicate=points[before[1]];duplicate['payload']['occurrences'].append('synthetic-duplicate-occurrence');update_payload(duplicate);update_payload(duplicate)
        readback(points);count('g1',18);count('g2',35);require(call('total_count',P+'/points/count',{'exact':True})['count']==36,'total count');final=compare(db,q,'g2',35);old=compare(db,q,'g1',18)
        result={'source_sha256':hashlib.sha256(raw).hexdigest(),'recipe':RECIPE,'documents':36,'queries':18,'stage1_encoded':18,'stage2_encoded':18,'reused_stage2':17,'removed_from_g2':1,'duplicate_new_vectors':0,'raw_vector_readback':36,'g1':initial,'g2':final,'g1_after':old,'encoding_seconds':[first_s,second_s],'timing_ms':{k:{'n':len(v),'median':statistics.median(v),'max':max(v)} for k,v in TIMES.items()},'vector_digest':hashlib.sha256(b''.join(vector_blob(p['vector']) for p in points.values())).hexdigest()}
        # Durable local receipt before deleting only this experiment's collection.
        Path('experiments/034-qdrant-user2/result.json').write_text(json.dumps(result,indent=2)+'\n')
    finally:
        require(call('delete',P,method='DELETE') is True,'delete');require(not call('list','/collections')['collections'],'cleanup')
    result['cleanup_verified']=True;Path('experiments/034-qdrant-user2/result.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result))

if __name__=='__main__':
    import sys
    run(Path(sys.argv[1]))
