"""Synthetic scope collisions: compare existing native operations, not a production router."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/'022-symbolic-routing'))
from routing_probe import scope_tokens
from ranking_probe import base
from session_search.corpus_store import ingest_artifact, verify_corpus
from session_search.search import search_corpus_flat, group_exact_search_rows
from session_search.session_read import read_session

FIXTURE_SHA='c0772749dcc56ffeea89d3585ed1d7b2bdc86813ff679ba1b7820fd3fbc60319'
K=3
WINDOW=8
SCOPES=['dialogue','evidence']


def fixture():
    raw=(HERE/'fixture.json').read_bytes()
    if hashlib.sha256(raw).hexdigest()!=FIXTURE_SHA:raise ValueError('fixture digest')
    return json.loads(raw)


def resolve_scope(case):
    if case['coverage']!='VERIFIED':return case['coverage'],None
    scope=case['scope']
    if scope is None:return 'UNRESOLVED',None
    matches=[s for s in case['sessions'] if s['session_id']==scope['session_id'] and s['component']==scope['component']]
    if len(matches)!=1:return 'UNRESOLVED',None
    if matches[0]['generation']!=scope['generation']:return 'STALE',None
    return 'VERIFIED',matches[0]['session_id']


def corpus_build(root,case):
    corpus=root/'corpus'
    for i,s in enumerate(case['sessions']):
        capture=base._write_capture(root/f'{i}.zip',s['session_id'],'Synthetic scope fixture',[base._message(m['id'],m['text'],float(j+1)) for j,m in enumerate(s['messages'])])
        ingest_artifact(capture,corpus)
    if verify_corpus(corpus)['status']!='VERIFIED':raise ValueError('corpus verification')
    return corpus


def receipt(rows,case,truth,sid,status):
    selected=rows[:K]
    ids=[r['message_id'] for r in selected]
    gold=set(case['gold'])
    source_ok=all(truth.get((r['session_id'],r['message_id']))==r['text'] for r in selected)
    return dict(ids=ids,complete=bool(gold) and gold<=set(ids),wrong_scope=sum(r['session_id']!=sid for r in selected) if sid is not None else 0,source_readback=source_ok,readback_count=len(selected),bytes=sum(len(r['text'].encode()) for r in selected),status=status,relation='UNADJUDICATED')


def run_case(case,root):
    corpus=corpus_build(root,case)
    truth={}
    for s in case['sessions']:
        page=read_session(corpus,s['session_id'],limit=100,max_chars=100000)
        observed={m['message_id']:m['text'] for m in page['messages'] if m['complete_message']}
        if page['has_more'] or observed!={m['id']:m['text'] for m in s['messages']}:raise ValueError('source readback mismatch')
        truth.update({(s['session_id'],i):t for i,t in observed.items()})
    global_rows=search_corpus_flat(corpus,case['query'],SCOPES,WINDOW,recall=True)
    terms=set(scope_tokens(case['query']))
    literal=[r for r in global_rows if terms<=set(scope_tokens(r['text']))] if case['coverage']=='VERIFIED' else []
    state,sid=resolve_scope(case)
    post=[];native=[];browse=[]
    if sid is not None:
        post=[r for r in global_rows if r['session_id']==sid]
        native=search_corpus_flat(corpus,case['query'],SCOPES,WINDOW,session_id=sid,recall=True)
        page=read_session(corpus,sid,limit=K,max_chars=16000)
        browse=[dict(session_id=sid,message_id=m['message_id'],text=m['text']) for m in page['messages'] if m['complete_message']]
    groups=group_exact_search_rows(global_rows)
    grouped_cross=sum(len({o['session_id'] for o in g['occurrences']})>1 for g in groups)
    expected=sid
    out=dict(id=case['id'],kind=case['kind'],scope_state=state,global_ids=[r['message_id'] for r in global_rows],cross_session_exact_groups=grouped_cross)
    for label,rows in [('literal',literal),('typed_post',post),('native',native),('direct_browse',browse)]:
        status=state if label!='literal' else case['coverage']
        if status=='VERIFIED':status='DISCOVERY' if rows else 'SCOPE_NOT_OBSERVED'
        out[label]=receipt(rows,case,truth,expected,status)
    return out


def run():
    cases=[]
    with tempfile.TemporaryDirectory() as t:
        for c in fixture():
            root=Path(t)/c['id'];root.mkdir()
            cases.append(run_case(c,root))
    metrics={}
    for arm in ('literal','typed_post','native','direct_browse'):
        positive=[c[arm] for c in cases if c['kind']=='positive']
        metrics[arm]=dict(complete=sum(r['complete'] for r in positive),positive=len(positive),wrong_scope=sum(c[arm]['wrong_scope'] for c in cases),positive_bytes=sum(r['bytes'] for r in positive),absent_candidates=sum(len(c[arm]['ids']) for c in cases if c['kind']=='absent'),unresolved_candidates=sum(len(c[arm]['ids']) for c in cases if c['kind'] in ('stale','partial','ambiguous')),source_readback_count=sum(c[arm]['readback_count'] for c in cases),source_readback=all(c[arm]['source_readback'] for c in cases))
    return dict(cases=cases,metrics=metrics)


if __name__=='__main__':print(json.dumps(run(),ensure_ascii=False,sort_keys=True,indent=2))
