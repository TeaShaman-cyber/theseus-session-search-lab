import os,sys,sqlite3,json,hashlib,time,re,math
from pathlib import Path
from collections import Counter,defaultdict
ROOT=Path.cwd();sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'experiments/031-rumba-context'))
from session_search.search import search_corpus,fts_tokens,fts_query
from session_search.session_read import read_session
from context_probe import encode
import numpy as np
import torch
from transformers import AutoModel,AutoTokenizer
import snowballstemmer
CORPUS=Path(os.environ['LOCAL_CORPUS_ROOT'])
# Known-item proxy: literal anchor selects a real source group, not a relevance judgment.
PAIRS=tuple(tuple(p) for p in json.loads(Path(os.environ['LOCAL_ANCHOR_PAIRS']).read_bytes()))
SCOPES=['dialogue','evidence'];K=5

def require(ok,label):
 if not ok:raise ValueError(label)

def sha(path):
 with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def main():
 expected=(CORPUS/'db.sha256').read_text().split()[0];require(sha(CORPUS/'corpus.sqlite3')==expected,'snapshot')
 torch.set_num_threads(2);torch.set_num_interop_threads(1)
 model=Path(os.environ['LOCAL_USER2_MODEL']);require(sha(model/'model.safetensors')=='f4fb765b2302192d3ac2315fd3ee0951f23efca4ad4ad19636b637e81d790529','model')
 net=AutoModel.from_pretrained(str(model),local_files_only=True,trust_remote_code=False,attn_implementation='sdpa').eval();tok=AutoTokenizer.from_pretrained(str(model),local_files_only=True,trust_remote_code=False);require(tok.pad_token_id==50283,'pad')
 docs={};records=[];native_seconds=0.0
 def add(g):
  t=g['text'];o=docs.setdefault(t,{})
  for x in g['occurrences']:o[(x['session_id'],x['ordinal'])]=x['message_id']
 def retrieve(q,recall,k):
  nonlocal native_seconds
  start=time.monotonic();g=search_corpus(CORPUS,q,SCOPES,k,recall=recall);native_seconds+=time.monotonic()-start
  for x in g:add(x)
  return [x['text'] for x in g]
 for anchor,q in PAIRS:
  a=retrieve(anchor,False,10);r=retrieve(q,True,10);s=retrieve(q,False,10)
  if not a:
   print('anchor not observed: case excluded from scoring',file=sys.stderr,flush=True);continue
  records.append((anchor,q,a[0],a,r,s))
  print('anchor case prepared',len(records),'strict',len(s),'recall',len(r),file=sys.stderr,flush=True)
 # Deterministic corpus-wide sample, independent of the query. No hidden or trace rows.
 c=sqlite3.connect((CORPUS/'corpus.sqlite3').as_uri()+'?mode=ro',uri=True)
 total,distinct=c.execute("select count(*),count(distinct text) from messages where search_class in ('dialogue','evidence')").fetchone()
 session_count=c.execute('select count(*) from sessions').fetchone()[0]
 max_id=c.execute('select max(row_id) from messages').fetchone()[0]
 sampled=0
 for j in range(512):
  n=1+int.from_bytes(hashlib.sha256(f'local-user2-032:{j}'.encode()).digest()[:8],'big')%max_id
  row=c.execute("select session_id,ordinal,message_id,text from messages where row_id>=? and search_class in ('dialogue','evidence') and length(text)>0 order by row_id limit 1",(n,)).fetchone()
  if row is not None:
   sid,ordinal,mid,t=row
   if t not in docs:sampled+=1
   docs.setdefault(t,{})[(sid,ordinal)]=mid
  if sampled>=256:break
 require(sampled==256,'sample coverage');c.close()
 roster=sorted(docs,key=lambda t:(len(t),t));ix={t:i for i,t in enumerate(roster)}
 # Local dense inference: all source text stays in process memory on this VM.
 v,dr=encode(net,tok,['search_document: '+t for t in roster],512)
 qroster=[q for _,q,*_ in records];qv,qr=encode(net,tok,['search_query: '+q for q in qroster],512)
 # Matched-pool lexical control (same FTS5 BM25, query OR). Russian-only stemming
 # leaves Latin terms and mixed code identifiers untouched before FTS parsing.
 stem=snowballstemmer.stemmer('russian')
 def stemmed(t):
  return ' '.join(stem.stemWord(x.casefold()) if re.fullmatch('[А-Яа-яЁё]+',x) else x.casefold() for x in fts_tokens(t))
 mem=sqlite3.connect(':memory:');mem.execute('create virtual table exact using fts5(body)');mem.execute('create virtual table morph using fts5(body)');mem.executemany('insert into exact(rowid,body) values(?,?)',((i+1,t) for i,t in enumerate(roster)));mem.executemany('insert into morph(rowid,body) values(?,?)',((i+1,stemmed(t)) for i,t in enumerate(roster)))
 totals=defaultdict(Counter);target_readback=set();checks=set();rank_audits=0
 for j,(anchor,q,target,a,r,s) in enumerate(records):
  scores=v.astype(np.float64)@qv[j].astype(np.float64);rank=sorted(range(len(roster)),key=lambda i:(-scores[i],i));independent=sorted(range(len(roster)),key=lambda i:(-math.fsum(float(x)*float(y) for x,y in zip(v[i],qv[j],strict=True)),i));require(rank==independent,'dense audit');rank_audits+=1
  arms={'native_strict':s,'native_recall':r,'pool_dense':[roster[i] for i in rank]}
  for name,query in [('exact',q),('morph',stemmed(q))]:
   sql='select rowid from '+name+' where '+name+' match ? order by bm25('+name+'),rowid limit 10'
   arms['pool_'+name]=[roster[x[0]-1] for x in mem.execute(sql,(fts_query(query,operator='OR'),))]
  # Within identical pool, fixed rank fusion, no gold-aware selection.
  rs=defaultdict(float)
  for arm in ('pool_morph','pool_dense'):
   for pos,t in enumerate(arms[arm][:10],1):rs[t]+=1/(60+pos)
  arms['pool_fused']=sorted(rs,key=lambda t:(-rs[t],ix[t]))
  target_readback.add(target)
  for name,arr in arms.items():
   for k in (1,5,10):
    z=totals[f'{name}@{k}'];z['hits']+=target in arr[:k];z['queries']+=1;z['returned']+=len(arr[:k]);z['text_bytes']+=sum(len(t.encode()) for t in arr[:k]);checks.update(arr[:k])
 # Independent bounded native source readback of every occurrence of returned
 # groups included in the observed candidate pool; not all corpus duplicates.
 checks.update(target_readback);occ=0
 for t in checks:
  for (sid,ordinal),mid in docs[t].items():
   page=read_session(CORPUS,sid,start_ordinal=ordinal,limit=1,max_chars=min(100000,max(1,len(t))))
   m=page['messages'][0];require(m['ordinal']==ordinal and m['message_id']==mid and t.startswith(m['text']),'source identity')
   offset=len(m['text'])
   while not m['complete_message']:
    page=read_session(CORPUS,sid,cursor=page['next_cursor'],limit=1,max_chars=100000);m=page['messages'][0];require(m['ordinal']==ordinal and m['message_id']==mid and t[offset:offset+len(m['text'])]==m['text'],'source continuation');offset+=len(m['text'])
   require(offset==len(t),'source length');occ+=1
 require(sha(CORPUS/'corpus.sqlite3')==expected,'unchanged source')
 result=dict(corpus_sessions=session_count,eligible_occurrences=total,distinct_texts=distinct,predeclared_queries=len(PAIRS),unobserved_anchors=len(PAIRS)-len(records),queries=len(records),proxy_targets=len(target_readback),pool_unique_texts=len(roster),pool_sampled=sampled,observed_pool_occurrences=sum(map(len,docs.values())),document_runtime=dr,query_runtime=qr,independent_dense_rank_checks=rank_audits,verified_returned_groups=len(checks),verified_returned_occurrences=occ,source_unchanged=True,native_search_seconds=round(native_seconds,3),metrics={k:dict(v) for k,v in totals.items()})
 print(json.dumps(result,sort_keys=True,indent=2))

if __name__=='__main__':main()
