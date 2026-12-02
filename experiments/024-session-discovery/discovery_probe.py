"""Bounded navigation diagnostic on frozen 019 grouped candidate receipts."""
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from itertools import zip_longest

HERE=Path(__file__).resolve().parent
OLD=HERE.parent/'019-cli-semantic-sidecar'
sys.path.insert(0,str(OLD))
from probe import build, fixture, inventory, wire, validate_groups
from session_search.session_read import read_session
from session_search.search import group_exact_search_rows

BYTE_CAP=4096
K=5
ARMS=('recall','anchor','semantic')


def rank_sessions(groups):
    scores={}
    for rank,g in enumerate(groups,1):
        for sid in {o['session_id'] for o in g['occurrences']}:
            scores[sid]=scores.get(sid,Fraction(0))+Fraction(1,rank)
    return sorted(scores,key=lambda s:(-scores[s],s))


def plan(groups,limit,coverage):
    if coverage!='VERIFIED':return dict(status=coverage,sessions=[])
    if type(limit) is not int or not 1<=limit<=2:raise ValueError('browse limit')
    sessions=rank_sessions(groups)[:limit]
    return dict(status='CANDIDATES_ONLY' if sessions else 'NO_CANDIDATE_OBSERVED',sessions=sessions)


def pack(groups):
    out=[]
    for g in groups:
        occurrences=sorted({(o['session_id'],o['message_id']) for o in g['occurrences']})
        item=dict(text=g['text'],occurrences=[dict(session_id=s,message_id=m) for s,m in occurrences])
        if len(out)==K:break
        if len(wire(out+[item]))<=BYTE_CAP:out.append(item)
    return out


def browse(corpus,sessions):
    pages=[]
    for sid in sessions:
        page=read_session(corpus,sid,limit=K,max_chars=16000)
        if page['session_id']!=sid:raise ValueError('session identity')
        pages.append([dict(m,session_id=sid) for m in page['messages'] if m['complete_message']])
    # Interleave to avoid allowing a long first session to consume the whole output.
    rows=[r for batch in zip_longest(*pages) for r in batch if r is not None]
    return group_exact_search_rows(rows)


def measure(groups,gold,truth,sessions=(),status='CANDIDATES_ONLY'):
    p=pack(groups)
    ids={o['message_id'] for g in p for o in g['occurrences']}
    readback=all(truth.get((o['session_id'],o['message_id']))==g['text'] for g in p for o in g['occurrences'])
    if not readback:raise ValueError('source readback')
    return dict(hits=len(ids&gold),complete=bool(gold) and gold<=ids,noise=sum(not any(o['message_id'] in gold for o in g['occurrences']) for g in p),groups=len(p),bytes=len(wire(p)),browse_calls=len(sessions),sessions=list(sessions),status=status,readback=readback,packet=p)


def run():
    d=fixture()
    raw=(OLD/'result/result.json').read_bytes()
    if hashlib.sha256(raw).hexdigest()!='21ae9031607c974ce45546580c36100bd63f9c0038b2f1a8c3a28d464b2a4128':raise ValueError('archive hash')
    recorded=json.loads(raw)
    if recorded['source_sha']!=hashlib.sha256(wire(d)).hexdigest():raise ValueError('source hash')
    truth={(s['id'],m['id']):m['text'] for s in d['sessions'] for m in s['messages']}
    cases=[]
    with tempfile.TemporaryDirectory() as t:
        corpus=build(Path(t),d)
        groups=inventory(corpus)
        validate_groups(groups,truth)
        if {(o['session_id'],o['message_id']):g['text'] for g in groups for o in g['occurrences']}!=truth:raise ValueError('inventory')
        # Independent native readback before measuring; this verification is not a navigation operation.
        for s in d['sessions']:
            page=read_session(corpus,s['id'],limit=100,max_chars=100000)
            if page['has_more'] or {m['message_id']:m['text'] for m in page['messages'] if m['complete_message']}!={m['id']:m['text'] for m in s['messages']}:raise ValueError('readback')
        for q,r in zip(d['queries'],recorded['rows'],strict=True):
            if q['id']!=r['query'] or q['gold']!=r['gold']:raise ValueError('query roster')
            gold=set(q['gold']);arms={}
            for name in ARMS:
                seeds=r['arms'][name]
                validate_groups(seeds,truth)
                status=plan(seeds,1,'VERIFIED')['status']
                arms[name+'_direct']=measure(seeds,gold,truth,status=status)
                first=[seeds[0]['occurrences'][0]['session_id']] if seeds else []
                arms[name+'_first']=measure(browse(corpus,first),gold,truth,first,status)
                for n in (1,2):
                    selected=plan(seeds,n,'VERIFIED')['sessions']
                    arms[name+f'_vote{n}']=measure(browse(corpus,selected),gold,truth,selected,status)
            cases.append(dict(id=q['id'],lang=q['lang'],arms=arms))
    metrics={}
    for name in cases[0]['arms']:
        pos=[c['arms'][name] for c in cases if c['lang'] in ('ru','en')]
        metrics[name]={key:sum(a[key] for a in pos) for key in ('hits','complete','noise','groups','bytes','browse_calls')}
        metrics[name]['absent_groups']=next(c['arms'][name]['groups'] for c in cases if c['id']=='absent')
    return dict(cases=cases,metrics=metrics)


if __name__=='__main__':print(json.dumps(run(),ensure_ascii=False,sort_keys=True,indent=2))
