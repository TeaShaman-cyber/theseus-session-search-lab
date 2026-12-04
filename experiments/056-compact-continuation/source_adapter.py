"""Local-only adapter for research 056. No encoder or retrieval index in continuation."""
from pathlib import Path
import time

from compact import encoded, sha, require, live, load, read_page
from session_search.corpus_store import CorpusPaths, CorpusMutationLock, verify_projection_consistency
from session_search.semantic_generation import _optional_byte_witness
from session_search.semantic_operator import _existing_private_dir
from session_search.session_read import read_session


def binding(paths):
    value=_optional_byte_witness(paths)
    require(value is not None,'SOURCE_WITNESS_UNAVAILABLE')
    path,identity,ledger=value
    return sha(encoded([str(path),identity,ledger]))


def verified_binding(root):
    paths=CorpusPaths.from_root(root)
    with CorpusMutationLock(paths,'compact-capture-research'):
        require(verify_projection_consistency(root)['status']=='PROJECTION_CONSISTENT','PROJECTION')
        return binding(paths)


def exact_text(root,ref):
    result=read_session(root,ref['session_id'],start_ordinal=ref['ordinal'],limit=1,max_chars=100000)
    pieces=[]; total=0
    while True:
        require(len(result['messages'])==1,'SOURCE_CHANGED')
        msg=result['messages'][0]
        require(msg['ordinal']==ref['ordinal'] and msg['message_id']==ref['message_id'],'SOURCE_CHANGED')
        require(all(msg[k]==ref[k] for k in ('role','search_class') if k in ref),'SOURCE_CHANGED')
        pieces.append(msg['text']);total+=len(msg['text'].encode('utf-8'))
        require(total<=1048576,'SOURCE_TEXT_LIMIT')
        if msg['complete_message']:
            break
        require(bool(result['next_cursor']),'SOURCE_CURSOR')
        result=read_session(root,ref['session_id'],cursor=result['next_cursor'],limit=1,max_chars=100000)
    return ''.join(pieces)


def read_local(root,path,cursor,*,now=None):
    root=Path(root);path=Path(path)
    require(_existing_private_dir(path.parent,root)==path.parent.resolve(),'PRIVATE_PARENT')
    doc=load(path)
    clock=(lambda:int(time.time())) if now is None else (lambda:now)
    live(doc,clock())
    paths=CorpusPaths.from_root(root)
    start=time.monotonic()
    with CorpusMutationLock(paths,'compact-page-research'):
        require(binding(paths)==doc['binding'],'STALE_SOURCE')
        witness_s=time.monotonic()-start
        result=read_page(doc,cursor,lambda ref:exact_text(root,ref),now=clock())
        live(doc,clock())
    return result,{'witness_s':round(witness_s,6),'total_s':round(time.monotonic()-start,6)}
