"""Offline replay of the bounded Azure v3 synthetic-query diagnostic."""
import hashlib
import json
from pathlib import Path
import tempfile
from paraphrase_probe import data, measure
from ranking_probe import build, fusion
from session_search.search import search_corpus_flat

HERE=Path(__file__).resolve().parent
RECEIPT_SHA='98c07ba0acd60a761fe71560827fcfe3e9b2bf70a0cb1199f1e8a33a3b6f8d65'


def require(ok,label):
    if not ok:raise ValueError(label)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def translations(raw):
    require(sha(raw)==RECEIPT_SHA,'receipt digest')
    qs={q['id']:q for q in data()['queries']}
    translated={}
    batches=json.loads(raw)
    require([(b['src'],b['dst']) for b in batches]==[('en','ru'),('ru','en')],'directions')
    for b in batches:
        require(b['status']==200 and sha(b['raw_response'].encode())==b['response_sha'],'response digest')
        require(json.loads(b['raw_response'])==b['response'],'raw response')
        require(sha(json.dumps(b['request'],ensure_ascii=False,separators=(',',':')).encode())==b['request_sha'],'request digest')
        for qid,req,res in zip(b['ids'],b['request'],b['response'],strict=True):
            require(qid not in translated and req['Text']==qs[qid]['text'] and qs[qid]['lang']==b['src'],'query roster')
            result=res['translations']
            require(len(result)==1 and result[0]['to']==b['dst'] and result[0]['text'].strip(),'translation')
            translated[qid]=result[0]['text']
    require(set(translated)==set(qs),'coverage')
    return translated


def compare(root):
    d=data()
    translated=translations((root/'receipt.json').read_bytes())
    old=json.loads((HERE/'result/comparison.json').read_bytes())
    original=old['lexical']['original']['orders']
    orders={}
    with tempfile.TemporaryDirectory() as t:
        corpus=build(Path(t),d['docs'])
        for q,x in translated.items():
            orders[q]=[r['message_id'] for r in search_corpus_flat(corpus,x,['dialogue','evidence'],8,recall=True)]
    bilingual={q:fusion(original[q],o,8) for q,o in orders.items()}
    out={'azure_only':measure(d,orders),'azure_bilingual':measure(d,bilingual)}
    for model in ('nemotron','qwen4','harrier06'):
        out[model+'_azure_bilingual']=measure(d,{q:fusion(o,old[model]['orders'][q],8) for q,o in bilingual.items()})
    return out


if __name__=='__main__':
    print(json.dumps(compare(HERE/'azure-result'),ensure_ascii=False,sort_keys=True,indent=2))
