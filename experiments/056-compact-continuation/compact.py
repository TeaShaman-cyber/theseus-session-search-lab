"""Research-only compact private roster. Digest is integrity, not authorization."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'055-semantic-continuation'))
from continuation import capture, encoded, require

MAX_FILE=8*1024*1024
TTL=900
SCHEMA='theseus.session-search.compact-research.v1'


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def freeze(groups,*,route,candidate_budget,page_size=5,max_bytes=16384,
           max_occurrences=256,binding,now,query_ref="synthetic"):
    require(type(now) is int and now>=0,'CLOCK')
    require(isinstance(query_ref,str) and 0<len(query_ref)<=128,'QUERY_REF')
    full=capture(groups,route=route,candidate_budget=candidate_budget,page_size=page_size,
                 max_bytes=max_bytes,max_occurrences=max_occurrences,binding=binding)
    rows=[]
    for group,raw in zip(groups,full.rows,strict=True):
        ref=dict(group)
        text=ref.pop('text')
        refs=ref['occurrences']
        require(all(isinstance(r,dict) and isinstance(r.get('session_id'),str)
                    and type(r.get('ordinal')) is int and r['ordinal']>=0
                    and 'message_id' in r and (r['message_id'] is None or isinstance(r['message_id'],str)) for r in refs),'REFERENCE')
        rows.append({'group':ref,'text_sha256':sha(text.encode('utf-8')),
                     'text_chars':len(text),'group_sha256':sha(raw),'group_bytes':len(raw)})
    body={'schema':SCHEMA,'binding':binding,'query_ref':query_ref,'created_at':now,'expires_at':now+TTL,
          'route':route,'candidate_budget':candidate_budget,'page_size':page_size,
          'max_bytes':max_bytes,'max_occurrences':max_occurrences,
          'rows':rows,'starts':list(full.starts),'ends':list(full.ends)}
    doc={**body,'sha256':sha(encoded(body))}
    require(len(encoded(doc))<=MAX_FILE,'SNAPSHOT_BUDGET')
    return doc


def validate(doc):
    require(isinstance(doc,dict) and doc.get('schema')==SCHEMA,'SCHEMA')
    body={k:v for k,v in doc.items() if k!='sha256'}
    require(doc.get('sha256')==sha(encoded(body)),'INTEGRITY')
    require(type(doc['created_at']) is int and doc['expires_at']==doc['created_at']+TTL,'CLOCK')
    # This is an internally generated, same-owner immutable artifact, not untrusted input.
    return doc


def live(doc,now):
    require(type(now) is int and doc['created_at']<=now,'CLOCK')
    require(now<doc['expires_at'],'EXPIRED')


def read_page(doc,cursor,read_text,*,now):
    validate(doc)
    live(doc,now)
    rows=doc['rows']; total=len(rows)
    offset=0
    if cursor is not None:
        require(isinstance(cursor,str) and len(cursor)<=80,'CURSOR')
        match=re.fullmatch(r'v1\.([a-f0-9]{64})\.([1-9][0-9]{0,2})',cursor)
        require(match is not None and match[1]==doc['sha256'],'CURSOR')
        offset=int(match[2]);require(offset in doc['starts'],'CURSOR')
    end=doc['ends'][doc['starts'].index(offset)] if total else 0
    blocked=end==offset and offset<total
    groups=[]
    for row in rows[offset:end]:
        group=row['group']
        text=read_text(group['occurrences'][0])
        require(isinstance(text,str) and len(text)==row['text_chars']
                and sha(text.encode('utf-8'))==row['text_sha256'],'SOURCE_CHANGED')
        restored={**group,'text':text}
        raw=encoded(restored)
        require(len(raw)==row['group_bytes'] and sha(raw)==row['group_sha256'],'GROUP_CHANGED')
        groups.append(restored)
    exhausted=end==total
    used=len(encoded(groups))
    require(used<=doc['max_bytes'] and len(groups)<=doc['page_size']
            and sum(g['occurrence_count'] for g in groups)<=doc['max_occurrences'],'PAGE_BUDGET')
    result={'status':'BLOCKED_GROUP_BUDGET' if blocked else ('FOUND' if groups else 'EMPTY_ROSTER'),
            'route':doc['route'],'coverage':'BOUNDED_CANDIDATES_ONLY',
            'currentness':'NOT_RECHECKED','candidate_budget':doc['candidate_budget'],
            'captured_count':total,'offset':offset,'returned':len(groups),'exhausted':exhausted,
            'group_bytes':used,'groups':groups,
            'next_cursor':None if blocked or exhausted else f"v1.{doc['sha256']}.{end}"}
    if blocked:
        result['blocked_reference']=rows[offset]['group']['occurrences'][0]
    return result


def private_parent(path):
    parent=path.parent
    info=parent.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid==os.getuid()
            and info.st_mode&0o077==0,'PRIVATE_PARENT')


def load(path):
    private_parent(path)
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as f:
        info=os.fstat(f.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid==os.getuid()
                and info.st_mode&0o077==0,'PRIVATE_FILE')
        raw=f.read(MAX_FILE+1)
    require(len(raw)<=MAX_FILE,'SNAPSHOT_BUDGET')
    doc=json.loads(raw)
    require(encoded(doc)==raw,'INTEGRITY')
    return validate(doc)


def publish(path,doc):
    private_parent(path)
    raw=encoded(validate(doc))
    require(len(raw)<=MAX_FILE,'SNAPSHOT_BUDGET')
    with tempfile.NamedTemporaryFile(dir=path.parent,prefix='.compact-',delete=True) as f:
        os.fchmod(f.fileno(),0o600)
        f.write(raw);f.flush();os.fsync(f.fileno())
        os.link(f.name,path)
    directory=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    require(load(path)==doc,'READBACK')
