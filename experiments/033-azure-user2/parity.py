"""Synthetic-only CPU model parity probe. No corpus access."""
import argparse
import json
import math
from pathlib import Path
import time

DIM=384
DOCS=(
    'Локальный индекс хранит ссылки на исходные сообщения, а дубликаты текста используют один вектор.',
    'The CI pipeline runs unit tests and rejects stale review commits.',
    'A greenhouse controller measures humidity and temperature every five seconds.',
    'Нормализация векторов и морфологический поиск. '*600,
)
QUERIES=('Как не вычислять повторно вектор одинакового сообщения?', 'How do we check CI and review status?', 'Контроль влажности в теплице')


def checked(rows):
    for row in rows:
        if len(row)!=DIM or not all(math.isfinite(x) for x in row) or abs(math.hypot(*row)-1)>0.001:
            raise ValueError('INVALID_VECTOR')


def dot(a,b):
    return math.fsum(x*y for x,y in zip(a,b,strict=True))


def ranks(rows,n):
    return [sorted(range(n),key=lambda i:(-dot(rows[i],q),i)) for q in rows[n:]]


def compare(reference,observed,n):
    if len(reference)!=len(observed) or not 0<n<len(reference):
        raise ValueError('VECTOR_ROSTER')
    checked(reference);checked(observed)
    cosine=min(dot(a,b)/(math.hypot(*a)*math.hypot(*b)) for a,b in zip(reference,observed,strict=True))
    error=max(abs(x-y) for a,b in zip(reference,observed,strict=True) for x,y in zip(a,b,strict=True))
    if cosine<0.99999 or error>0.0001 or ranks(reference,n)!=ranks(observed,n):
        raise ValueError('PARITY_MISMATCH')
    return {'status':'PASS','vectors':len(reference),'min_cosine':cosine,'max_abs_error':error,'rank_checks':len(reference)-n}


def main():
    from session_search.local_user2 import User2Encoder
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--model',type=Path,required=True);p.add_argument('--reference',type=Path);args=p.parse_args()
    start=time.monotonic();encoder=User2Encoder(args.model);loaded=time.monotonic()
    rows=encoder.encode(list(DOCS),query=False)+encoder.encode(list(QUERIES),query=True)
    if args.reference is None:
        checked(rows);print(json.dumps(rows,allow_nan=False));return
    result=compare(json.loads(args.reference.read_bytes()),rows,len(DOCS));result.update(load_s=round(loaded-start,3),encode_s=round(time.monotonic()-loaded,3));print('USER2_PARITY '+json.dumps(result,allow_nan=False),flush=True)


if __name__=='__main__':
    main()
