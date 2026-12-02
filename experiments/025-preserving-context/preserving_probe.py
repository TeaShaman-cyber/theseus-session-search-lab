"""Bounded native context expansion on new long mixed synthetic sessions."""
import hashlib
from itertools import zip_longest
import json
from pathlib import Path
import sys
import tempfile
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/'024-session-discovery'))
from discovery_probe import build, rank_sessions, wire
from session_search.search import search_corpus, group_exact_search_rows
from session_search.session_read import read_session

CAP=4096
K=5
SCOPES=['dialogue','evidence']
FIXTURE_SHA='2a8185f2bf30456e865d05f26dd2317a5676676314d28230b6222187dff0401a'


def require(ok,label):
    if not ok:raise ValueError(label)


def fixture():
    raw=(HERE/'fixture.json').read_bytes()
    require(hashlib.sha256(raw).hexdigest()==FIXTURE_SHA,'fixture digest')
    return json.loads(raw)


def compact(g):
    pairs=sorted({(o['session_id'],o['message_id']) for o in g['occurrences']})
    return dict(text=g['text'],occurrences=[dict(session_id=s,message_id=m) for s,m in pairs])


def ids(groups):
    return {(o['session_id'],o['message_id']) for g in groups for o in g['occurrences']}


def fits(groups):
    return len(groups)<=K and len(wire(groups))<=CAP


def extend(seeds,more):
    out=[compact(g) for g in seeds]
    require(fits(out) and len({g['text'] for g in out})==len(out),'seed budget or identity')
    for group in more:
        g=compact(group)
        idx=next((i for i,x in enumerate(out) if x['text']==g['text']),None)
        proposed=out+[g] if idx is None else out[:idx]+[compact(dict(text=g['text'],occurrences=out[idx]['occurrences']+g['occurrences']))]+out[idx+1:]
        if fits(proposed):out=proposed
    require(ids(seeds)<=ids(out),'seed preservation')
    return out


def combine(pages):
    rows=[dict(text=g['text'],**o) for batch in zip_longest(*pages) for g in batch if g is not None for o in g['occurrences']]
    return group_exact_search_rows(rows)


def page_groups(corpus,sid,ordinal):
    p=read_session(corpus,sid,limit=K,max_chars=16000,start_ordinal=ordinal)
    require(p['session_id']==sid,'session identity')
    return group_exact_search_rows([dict(m,session_id=sid) for m in p['messages'] if m['complete_message']])


def payload_bytes(pages):
    return sum(len(wire([compact(g) for g in p])) for p in pages)


def measure(packet,seed,gold,truth,calls,intermediate):
    found=ids(packet)
    require(all(truth.get((o['session_id'],o['message_id']))==g['text'] for g in packet for o in g['occurrences']),'source readback')
    selected={m for s,m in found}
    return dict(hits=len(gold&selected),complete=bool(gold) and gold<=selected,noise=sum(not any(o['message_id'] in gold for o in g['occurrences']) for g in packet),groups=len(packet),bytes=len(wire(packet)),calls=calls,intermediate_bytes=intermediate,seed_loss=len(ids(seed)-found),packet=packet)


def run():
    d=fixture();truth={(s['id'],m['id']):m['text'] for s in d['sessions'] for m in s['messages']}
    cases=[]
    with tempfile.TemporaryDirectory() as t:
        corpus=build(Path(t),d)
        for s in d['sessions']:
            p=read_session(corpus,s['id'],limit=100,max_chars=100000)
            require(not p['has_more'] and {m['message_id']:m['text'] for m in p['messages'] if m['complete_message']}=={m['id']:m['text'] for m in s['messages']},'native source readback')
        for q in d['queries']:
            global_groups=search_corpus(corpus,q['text'],SCOPES,K,recall=True)
            direct=extend([],global_groups);seed=direct[:3];gold=set(q['gold']);arms={}
            base_bytes=payload_bytes([global_groups]);sessions=rank_sessions(global_groups[:3])[:2]
            arms['direct5']=measure(direct,seed,gold,truth,1,base_bytes)
            arms['seed3']=measure(seed,seed,gold,truth,1,base_bytes)
            for method in ('first','near','scoped'):
                pages=[]
                for sid in sessions:
                    if method=='scoped':
                        p=search_corpus(corpus,q['text'],SCOPES,K,session_id=sid,recall=True)
                    else:
                        first=next(o for g in global_groups[:3] for o in g['occurrences'] if o['session_id']==sid)
                        ordinal=0 if method=='first' else max(0,first['ordinal']-1)
                        p=page_groups(corpus,sid,ordinal)
                    pages.append(p)
                candidates=combine(pages);calls=1+len(pages);intermediate=base_bytes+payload_bytes(pages)
                arms['replace_'+method]=measure(extend([],candidates),seed,gold,truth,calls,intermediate)
                if method!='first':arms['preserve_'+method]=measure(extend(seed,candidates),seed,gold,truth,calls,intermediate)
            cases.append(dict(id=q['id'],lang=q['lang'],sessions=sessions,arms=arms))
    metrics={}
    for name in cases[0]['arms']:
        pos=[c['arms'][name] for c in cases if c['lang'] in ('en','ru')]
        metrics[name]={key:sum(a[key] for a in pos) for key in ('hits','complete','noise','groups','bytes','calls','intermediate_bytes','seed_loss')}
        metrics[name]['absent_groups']=sum(c['arms'][name]['groups'] for c in cases if c['lang']=='control')
    return dict(messages=len(truth),cases=cases,metrics=metrics)


if __name__=='__main__':print(json.dumps(run(),ensure_ascii=False,sort_keys=True,indent=2))
