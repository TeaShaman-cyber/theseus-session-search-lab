"""Offline policy diagnostic, not an evidence admission or production router."""
import json
from pathlib import Path
import re
import sys
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/'021-paraphrase-retrieval'))
from paraphrase_probe import data, fixture, evaluate

TOKEN=re.compile(r'(?<!\w)(?:[A-Za-z]+\d+|\d+(?:\.\d+)?)(?!\w)')


def scope_tokens(text):
    return tuple(dict.fromkeys(x.casefold() for x in TOKEN.findall(text)))


def route(scope,docs,lexical,dense,k,coverage='VERIFIED'):
    if coverage!='VERIFIED':
        return dict(status=coverage,scope='UNRESOLVED',evidence='UNADJUDICATED',candidates=[],operations=[])
    if not 1<=k<=8:raise ValueError('budget')
    if scope:
        candidates=[x for x in dict.fromkeys(lexical) if set(scope)<=set(scope_tokens(docs[x]))][:k]
        return dict(status='DISCOVERY' if candidates else 'SCOPE_NOT_OBSERVED',scope='LITERAL_MATCH_ONLY' if candidates else 'UNRESOLVED',evidence='UNADJUDICATED',candidates=candidates,operations=['recall','literal_scope_filter'])
    order=lexical if dense is None else dense
    return dict(status='DEGRADED' if dense is None else 'DISCOVERY',scope='UNRESOLVED',evidence='UNADJUDICATED',candidates=list(dict.fromkeys(order))[:k],operations=['recall'] if dense is None else ['dense'])


def read(path):return json.loads(path.read_bytes())


def metrics(d,orders,k):
    docs={x['id']:x['text'] for x in d['docs']}
    bounded={q:ids[:k] for q,ids in orders.items()}
    out=evaluate(d,bounded)[str(k)]
    out['candidate_count']=sum(map(len,bounded.values()))
    out['text_bytes']=sum(len(docs[i].encode()) for ids in bounded.values() for i in ids)
    return out


def run():
    old=HERE.parent/'020-evidence-retrieval'/'result'
    new=HERE.parent/'021-paraphrase-retrieval'
    a=read(old/'lexical.json')['orders']['recall']
    b=read(new/'result/comparison.json')
    az=read(new/'azure-result/comparison.json')
    fixtures=[('anchored',fixture(),a,read(old/'nemotron/summary.json')['order'],read(old/'harrier06/summary.json')['order'],None),('paraphrase',data(),b['lexical']['original']['orders'],b['nemotron']['orders'],b['harrier06']['orders'],az['harrier06_azure_bilingual']['orders'])]
    out={}
    for name,d,lex,dense,small,hybrid in fixtures:
        docs={x['id']:x['text'] for x in d['docs']}
        out[name]={}
        for k in (3,5,8):
            receipts={q['id']:route(scope_tokens(q['text']),docs,lex[q['id']],dense[q['id']],k) for q in d['queries']}
            routed={q:r['candidates'] for q,r in receipts.items()}
            arms=dict(recall=lex,nemotron=dense,harrier=small,policy=routed)
            if hybrid is not None:arms['harrier_azure']=hybrid
            out[name][str(k)]=dict(metrics={arm:metrics(d,orders,k) for arm,orders in arms.items()},receipts=receipts)
    return out


if __name__=='__main__':print(json.dumps(run(),ensure_ascii=False,sort_keys=True,indent=2))
