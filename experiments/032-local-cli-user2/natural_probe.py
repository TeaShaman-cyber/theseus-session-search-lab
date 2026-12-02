"""Local-only natural question / observed reply diagnostic; emit aggregates only."""
from collections import Counter,defaultdict
import hashlib,json,math,os,re,sqlite3,sys,time
from pathlib import Path
ROOT=Path.cwd();sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'experiments/031-rumba-context'))
from session_search.search import fts_tokens,fts_query
from session_search.session_read import read_session
from context_probe import encode
TECH=re.compile(r'\b(?:git|github|repo(?:sitory)?|test\w*|code|database|sql|api|cli|mcp|python|docker|deploy\w*|репозитор\w*|тест\w*|код\w*|баз[аыуе]|индекс\w*|поиск\w*|модел\w*|агент\w*|сесс\w*|функци\w*|раннер\w*)\b',re.I)

def require(ok,label):
 if not ok:raise ValueError(label)

def sha(path):
 with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def lang(text):
 ru=len(re.findall('[А-Яа-яЁё]',text));en=len(re.findall('[A-Za-z]',text));n=ru+en
 if n<12:return None
 if ru/n>=.6:return 'ru'
 if en/n>=.8:return 'en'
 return None

def eligible(rows):
 for i,(ord_,mid,role,cls,t) in enumerate(rows):
  if role!='user' or cls!='dialogue' or not 20<=len(t)<=400 or '?' not in t or not TECH.search(t):continue
  l=lang(t)
  if l is None:continue
  for a in rows[i+1:]:
   if a[2]=='user' and a[3]=='dialogue':break
   if a[2]=='assistant' and a[3]=='dialogue' and a[4].strip():
    if a[4]!=t:yield l,ord_,mid,t,a
    break

def select(rows_by_session):
 eligible_cases=[]
 for sid,rows in rows_by_session.items():
  for l,o,mid,q,a in eligible(rows):
   key=hashlib.sha256(f'local-user2-032b:{sid}:{o}'.encode()).digest();eligible_cases.append((key,l,sid,o,mid,q,a))
 eligible_cases.sort(key=lambda x:x[0]);chosen=[];used=set();counts=Counter()
 for case in eligible_cases:
  _,l,sid,*_=case
  if sid in used or counts[l]>=6:continue
  chosen.append(case);used.add(sid);counts[l]+=1
 return chosen,Counter(x[1] for x in eligible_cases)

def stem_text(t,stemmer):
 return ' '.join(stemmer.stemWord(x.casefold()) if re.fullmatch('[А-Яа-яЁё]+|[A-Za-z]+',x) else x.casefold() for x in fts_tokens(t))

def verify(corpus,sid,ord_,mid,t):
 page=read_session(corpus,sid,start_ordinal=ord_,limit=1,max_chars=min(100000,max(1,len(t))));m=page['messages'][0]
 require(m['ordinal']==ord_ and m['message_id']==mid and t.startswith(m['text']),'source identity');offset=len(m['text'])
 while not m['complete_message']:
  page=read_session(corpus,sid,cursor=page['next_cursor'],limit=1,max_chars=100000);m=page['messages'][0]
  require(m['ordinal']==ord_ and m['message_id']==mid and t[offset:offset+len(m['text'])]==m['text'],'source continuation');offset+=len(m['text'])
 require(offset==len(t),'source length')

def run(corpus,model,include_partial=False):
 import numpy as np
 import torch
 from transformers import AutoModel,AutoTokenizer
 import snowballstemmer
 expected=(corpus/'db.sha256').read_text().split()[0];require(sha(corpus/'corpus.sqlite3')==expected,'snapshot')
 conn=sqlite3.connect((corpus/'corpus.sqlite3').as_uri()+'?mode=ro',uri=True)
 scope=('COMPLETE_EXPOSED_CONVERSATION','PARTIAL_SESSION_SLICE') if include_partial else ('COMPLETE_EXPOSED_CONVERSATION',)
 coverage=dict(conn.execute("select s.session_id,s.coverage_state from sessions s join messages m using(session_id) where s.coverage_state in ("+",".join("?" for _ in scope)+") and m.search_class in ('dialogue','evidence') and length(m.text)>0 group by s.session_id having count(*) between 12 and 60",scope));sids=list(coverage)
 rows_by={sid:conn.execute("select ordinal,message_id,role,search_class,text from messages where session_id=? and search_class in ('dialogue','evidence') and length(text)>0 order by ordinal",(sid,)).fetchall() for sid in sids};conn.close()
 chosen,possible=select(rows_by);require(bool(chosen),'no eligible cases');excluded={x[5] for x in chosen};docs={}
 for _,_,sid,*_ in chosen:
  for o,mid,role,cls,t in rows_by[sid]:
   if t not in excluded:docs.setdefault(t,{})[(sid,o)]=mid
 records=[x for x in chosen if x[-1][4] in docs];require(bool(records),'all targets excluded')
 roster=sorted(docs,key=lambda t:(len(t),t));ix={t:i for i,t in enumerate(roster)}
 torch.set_num_threads(2);torch.set_num_interop_threads(1);require(sha(model/'model.safetensors')=='f4fb765b2302192d3ac2315fd3ee0951f23efca4ad4ad19636b637e81d790529','model')
 net=AutoModel.from_pretrained(str(model),local_files_only=True,trust_remote_code=False,attn_implementation='sdpa').eval();tok=AutoTokenizer.from_pretrained(str(model),local_files_only=True,trust_remote_code=False);require(tok.pad_token_id==50283,'pad')
 v,dr=encode(net,tok,['search_document: '+t for t in roster],512);qv,qr=encode(net,tok,['search_query: '+x[5] for x in records],512)
 mem=sqlite3.connect(':memory:');stems={l:snowballstemmer.stemmer(n) for l,n in [('ru','russian'),('en','english')]}
 for name in ('exact','ru','en'):
  mem.execute('create virtual table '+name+' using fts5(body)');mem.executemany('insert into '+name+'(rowid,body) values(?,?)',((i+1,t if name=='exact' else stem_text(t,stems[name])) for i,t in enumerate(roster)))
 totals=defaultdict(Counter);checks=set();target_checks=0;audits=0
 for j,(_,l,sid,o,mid,q,a) in enumerate(records):
  target=a[4];verify(corpus,sid,o,mid,q);verify(corpus,sid,a[0],a[1],target);target_checks+=2
  s=v.astype(np.float64)@qv[j].astype(np.float64);rank=sorted(range(len(roster)),key=lambda i:(-s[i],i));alt=sorted(range(len(roster)),key=lambda i:(-math.fsum(float(x)*float(y) for x,y in zip(v[i],qv[j],strict=True)),i));require(rank==alt,'independent dense rank');audits+=1
  arms={'dense':[roster[i] for i in rank]}
  for name,query,label in [('exact',q,'bm25'),(l,stem_text(q,stems[l]),'stem')]:
   sql='select rowid from '+name+' where '+name+' match ? order by bm25('+name+'),rowid limit 10'
   arms[label]=[roster[x[0]-1] for x in mem.execute(sql,(fts_query(query,operator='OR'),))]
  scores=defaultdict(float)
  for arm in ('stem','dense'):
   for pos,t in enumerate(arms[arm][:10],1):scores[t]+=1/(60+pos)
  arms['fused']=sorted(scores,key=lambda t:(-scores[t],ix[t]))
  for arm,r in arms.items():
   for k in (1,5,10):
    selected=r[:k];checks.update(selected)
    for scope in ('all',l):
     z=totals[f'{scope}:{arm}@{k}'];z['queries']+=1;z['reply_hits']+=target in selected;z['session_hits']+=any(any(s==sid for s,_ in docs[t]) for t in selected);z['returned']+=len(selected);z['text_bytes']+=sum(len(t.encode()) for t in selected)
  checks.add(target)
 verified=0
 for t in checks:
  for (sid,o),mid in docs[t].items():verify(corpus,sid,o,mid,t);verified+=1
 require(sha(corpus/'corpus.sqlite3')==expected,'unchanged source')
 return dict(coverage_mode="complete_and_partial" if include_partial else "complete_only",eligible_sessions=len(sids),selected_coverage=dict(Counter(coverage[x[2]] for x in chosen)),eligible_questions=dict(possible),selected_questions=dict(Counter(x[1] for x in chosen)),scored_questions=dict(Counter(x[1] for x in records)),excluded_targets=len(chosen)-len(records),pool_unique_texts=len(roster),pool_occurrences=sum(map(len,docs.values())),document_runtime=dr,query_runtime=qr,independent_dense_rank_checks=audits,question_and_reply_readbacks=target_checks,verified_returned_groups=len(checks),verified_returned_occurrences=verified,source_unchanged=True,metrics={k:dict(v) for k,v in totals.items()})

if __name__=='__main__':
 corpus=Path(os.environ['LOCAL_CORPUS_ROOT']);model=Path(os.environ['LOCAL_USER2_MODEL']);print(json.dumps(run(corpus,model,os.environ.get("LOCAL_INCLUDE_PARTIAL")=="1"),sort_keys=True,indent=2))
