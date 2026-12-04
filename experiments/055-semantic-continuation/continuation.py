"""Research-only local immutable roster, inspired by Repo Search #159/PR311.

The cursor is an in-process locator, not authorization or a freshness witness.
No database, model, network or persistent snapshot access during paging.
"""
from dataclasses import dataclass
import hashlib
import json
import re


def encoded(value):
    return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode('utf-8')


def require(ok,code):
    if not ok:
        raise ValueError(code)


@dataclass(frozen=True)
class Snapshot:
    digest: str
    route: str
    candidate_budget: int
    rows: tuple
    occurrences: tuple
    starts: tuple
    ends: tuple
    max_bytes: int
    max_occurrences: int
    page_size: int


def capture(groups,*,route,candidate_budget,page_size=5,max_bytes=16384,max_occurrences=256,binding="synthetic"):
    require(isinstance(binding,str) and 0<len(binding)<=128,'BINDING')
    require(isinstance(route,str) and 0<len(route)<=64,'ROUTE')
    for value,lower,upper in ((candidate_budget,1,100),(page_size,1,10),(max_bytes,2,1048576),(max_occurrences,1,512)):
        require(type(value) is int and lower<=value<=upper,'LIMIT')
    require(isinstance(groups,(list,tuple)) and len(groups)<=candidate_budget,'ROSTER')
    seen=set();rows=[];counts=[]
    for g in groups:
        require(isinstance(g,dict) and type(g.get('source')) is int and g['source'] not in seen,'SOURCE_ROSTER')
        require(isinstance(g.get('text'),str) and isinstance(g.get('occurrences'),list),'GROUP')
        require(type(g.get('occurrence_count')) is int and 0<g['occurrence_count']==len(g['occurrences']),'OCCURRENCES')
        seen.add(g['source']);rows.append(encoded(g));counts.append(g['occurrence_count'])
    require(sum(map(len,rows))+len(rows)+2<=8*1024*1024,'SNAPSHOT_BUDGET')
    starts=[];ends=[];start=0
    while start<len(rows):
        end=start;used=2;occ=0
        while end<len(rows) and end-start<page_size:
            addition=len(rows[end])+int(end>start)
            if used+addition>max_bytes or occ+counts[end]>max_occurrences:
                break
            used+=addition;occ+=counts[end];end+=1
        starts.append(start);ends.append(end)
        if end==start:
            break
        start=end
    header=encoded([binding,route,candidate_budget,page_size,max_bytes,max_occurrences])
    digest=hashlib.sha256(header+b'\n'+b'['+b','.join(rows)+b']').hexdigest()
    return Snapshot(digest,route,candidate_budget,tuple(rows),tuple(counts),tuple(starts),tuple(ends),max_bytes,max_occurrences,page_size)


def page(snapshot,cursor=None):
    offset=0
    if cursor is not None:
        require(isinstance(cursor,str) and len(cursor)<=80,'CURSOR')
        match=re.fullmatch(r'v1\.([a-f0-9]{64})\.([1-9][0-9]{0,2})',cursor)
        require(match is not None and match[1]==snapshot.digest,'CURSOR')
        offset=int(match[2]);require(offset in snapshot.starts,'CURSOR')
    total=len(snapshot.rows)
    end=snapshot.ends[snapshot.starts.index(offset)] if total else 0
    blocked=end==offset and offset<total
    exhausted=end==total
    groups=[json.loads(row) for row in snapshot.rows[offset:end]]
    return {'status':'BLOCKED_GROUP_BUDGET' if blocked else ('FOUND' if groups else 'EMPTY_ROSTER'),
            'route':snapshot.route,'coverage':'BOUNDED_CANDIDATES_ONLY','currentness':'NOT_RECHECKED',
            'candidate_budget':snapshot.candidate_budget,'captured_count':total,
            'offset':offset,'returned':len(groups),'exhausted':exhausted,
            'group_bytes':len(encoded(groups)),'groups':groups,
            'next_cursor':None if blocked or exhausted else f'v1.{snapshot.digest}.{end}'}
