"""Owner-private historical cursor; one digest binds source links and page roster."""
from pathlib import Path
import re
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/'056-compact-continuation'))
sys.path.insert(0,str(HERE.parent/'057-artifact-continuation'))
from compact import freeze, validate, encoded, sha, require, live, load, publish, MAX_FILE
from artifact_match import ref_key

MODE='CAPTURED_ARTIFACT_READBACK_V1'
LINK_FIELDS={'artifact_sha256','ledger_sha256','canonical','source_object_sha256',
             'message_id','source_message_id','role','content_type','search_class',
             'size_bytes','member_name','capture_sequence','page_position'}


def root_identity(root):
    return sha(str(Path(root).resolve()).encode('utf-8'))


def ordered_refs(doc):
    refs=[ref for row in doc['rows'] for ref in row['group']['occurrences']]
    keys=[ref_key(ref) for ref in refs]
    require(len(keys)==len(set(keys)), 'DUPLICATE_REFERENCE')
    return refs,keys


def check_link(ref,link):
    require(isinstance(link,dict) and set(link)==LINK_FIELDS,'LINK_SCHEMA')
    require(all(isinstance(link[k],str) and re.fullmatch('[a-f0-9]{64}',link[k])
                for k in ('artifact_sha256','ledger_sha256','canonical','source_object_sha256')),'LINK_DIGEST')
    require(link['message_id']==ref['message_id']==link['source_message_id']
            and link['role']==ref['role'] and link['search_class']==ref['search_class'],'LINK_REFERENCE')
    require(all(type(link[k]) is int and link[k]>=0 for k in ('capture_sequence','page_position'))
            and type(link['size_bytes']) is int and 0<link['size_bytes']<=16*1024*1024,'LINK_BOUNDS')
    require(all(isinstance(link[k],str) and 0<len(link[k])<=4096 for k in ('member_name','content_type')),'LINK_SCHEMA')


def unpack(root,doc):
    validate(doc)
    require(doc.get('mode')==MODE,'HISTORICAL_MODE')
    require(doc.get('source_root_sha256')==root_identity(root),'ROOT_MISMATCH')
    refs,keys=ordered_refs(doc)
    rows=doc.get('source_links')
    require(isinstance(rows,list) and len(rows)==len(keys),'LINK_ROSTER')
    result={}
    for row,ref,key in zip(rows,refs,keys,strict=True):
        require(isinstance(row,dict) and set(row)=={'ref','link'} and row['ref']==list(key),'LINK_ROSTER')
        check_link(ref,row['link']);result[key]=row['link']
    return result


def freeze_historical(root,groups,links,**options):
    doc=freeze(groups,**options)
    _,keys=ordered_refs(doc)
    require(set(links)==set(keys),'LINK_ROSTER')
    doc.update(mode=MODE,source_root_sha256=root_identity(root),
               source_links=[{'ref':list(k),'link':dict(links[k])} for k in keys])
    doc['sha256']=sha(encoded({k:v for k,v in doc.items() if k!='sha256'}))
    require(len(encoded(doc))<=MAX_FILE,'SNAPSHOT_BUDGET')
    unpack(root,doc)
    return doc


def _existing_private_dir(path,root):
    from session_search.semantic_operator import _existing_private_dir as resolve_private
    return resolve_private(path,root)


def historical_page(*args,**kwargs):
    from artifact_reader import historical_page as read
    return read(*args,**kwargs)


def read_historical(root,path,cursor,*,now=None):
    root=Path(root);path=Path(path)
    require(_existing_private_dir(path.parent,root)==path.parent.resolve(),'PRIVATE_PARENT')
    doc=load(path)
    clock=(lambda:int(time.time())) if now is None else (lambda:now)
    live(doc,clock())
    links=unpack(root,doc)
    result,timing=historical_page(root,doc,cursor,links,now=now)
    live(doc,clock())
    return result,timing


def remove_expired(root,path,*,now):
    """Explicit owner cleanup of one validated, expired historical snapshot."""
    root=Path(root);path=Path(path)
    require(_existing_private_dir(path.parent,root)==path.parent.resolve(),'PRIVATE_PARENT')
    doc=load(path)
    unpack(root,doc)
    require(type(now) is int and now>=doc['expires_at'],'NOT_EXPIRED')
    path.unlink()
    require(not path.exists(),'CLEANUP')
