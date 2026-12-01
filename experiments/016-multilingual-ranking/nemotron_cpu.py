"""Bounded, offline-capable runner experiment for the frozen fixture."""
import gzip
import json
import math
from pathlib import Path
import sys
import time
from urllib.request import Request, build_opener, ProxyHandler
from cloud_embedding_quality import source, validate_vectors, score, aggregate, wire, sha, NoRedirect
from cloud_embedding_audit import independent_ranking

DIM = 4096
MODEL = 'nemotron-q8'
HOST = 'http://127.0.0.1:18089/v1/embeddings'


def batches():
    d = source()
    for prefix, rows in (('passage: ', d['docs'][:18]), ('passage: ', d['docs'][18:]), ('query: ', d['queries'])):
        yield dict(model=MODEL, input=[prefix + r['text'] for r in rows], encoding_format='float')


def admit(response, n):
    if response.get('model') != MODEL or response.get('error'):
        raise ValueError('model')
    rows = response.get('data')
    if not isinstance(rows, list) or len(rows) != n:
        raise ValueError('count')
    if any(not isinstance(r, dict) or type(r.get('index')) is not int for r in rows):
        raise ValueError('index')
    if sorted(r['index'] for r in rows) != list(range(n)):
        raise ValueError('roster')
    vectors = validate_vectors([r.get('embedding') for r in sorted(rows, key=lambda x:x['index'])], n, DIM)
    if any(abs(math.hypot(*v)-1.0)>0.001 for v in vectors):
        raise ValueError('normalization')
    return vectors


def analyze(vectors):
    d=source()
    rows=score(d,vectors)
    order=independent_ranking(vectors,d['docs'],d['queries'])
    if order != {r['query']:r['dense'] for r in rows}:
        raise ValueError('independent ranking')
    docs={x['id']:x['text'] for x in d['docs']}
    metrics={}
    for lang in ('all','ru','en'):
        subset=[dict(r,orders={'dense':r['dense']}) for r in rows if r['lang'] in ('ru','en') and (lang=='all' or lang==r['lang'])]
        metrics[lang]={str(k):aggregate(subset,docs,'dense',k) for k in (3,5,8)}
    return dict(metrics=metrics,rows=rows,independent_rank='PASS')


def replay(root):
    vectors=[]
    for i, body in enumerate(batches()):
        if (root/f'{i}.request.json').read_bytes()!=wire(body):
            raise ValueError('request drift')
        raw=gzip.decompress((root/f'{i}.response.json.gz').read_bytes())
        vectors.extend(admit(json.loads(raw),len(body['input'])))
    return analyze(vectors)


def run(root):
    receipts=[]
    opener=build_opener(ProxyHandler({}), NoRedirect())
    for i, body in enumerate(batches()):
        payload=wire(body)
        with (root/f'{i}.request.json').open('xb') as f:f.write(payload)
        req=Request(HOST,data=payload,headers={'Content-Type':'application/json'})
        start=time.monotonic_ns()
        with opener.open(req,timeout=600) as response:
            raw=response.read(8*1024*1024+1)
            if response.status!=200 or len(raw)>8*1024*1024:raise ValueError('transport')
        elapsed=time.monotonic_ns()-start
        with (root/f'{i}.response.json.gz').open('xb') as f:f.write(gzip.compress(raw,mtime=0))
        admit(json.loads(raw),len(body['input']))
        receipts.append(dict(count=len(body['input']),request_sha=sha(payload),response_sha=sha(raw),latency_ns=elapsed))
    (root/'summary.json').write_bytes(wire(replay(root)))
    (root/'requests.json').write_bytes(wire(receipts))


if __name__=='__main__':
    root=Path.cwd()/'cpu-receipt'
    if sys.argv[1:]==['run']:run(root)
    elif sys.argv[1:]==['verify']:print(wire(replay(root)).decode())
    else:raise SystemExit('run|verify')
