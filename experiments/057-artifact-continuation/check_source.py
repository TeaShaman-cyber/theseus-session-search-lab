"""Synthetic fault and scope checks using the actual accepted-artifact reader."""
import json
from pathlib import Path
import sqlite3
import tempfile

from artifact_reader import bind_links, historical_page, ref_key
from compact import freeze, publish, require
from source_adapter import verified_binding, read_local
from session_search.corpus_store import CorpusPaths, CorpusMutationLock, ingest_artifact, accepted_entry_path
from session_search.session_read import read_session
from test_corpus_store import _message, _write_capture


def reject(call,kind,code=None):
    try:
        call()
    except kind as exc:
        require(code is None or str(exc)==code,'UNEXPECTED_ERROR')
    else:
        raise AssertionError('EXPECTED_REJECTION')


def run():
    checks=[]
    with tempfile.TemporaryDirectory(prefix='ss057-check-') as scratch:
        root=Path(scratch)
        corpus=root/'corpus'
        snapshots=root/'snapshots';snapshots.mkdir(mode=0o700)
        text='Evidence: чай 🍵; original message.'
        ingest_artifact(_write_capture(root/'source.zip','synthetic',[
            _message('m1',text,1,role='user'),
            _message('m2','second fact',2),
            _message('m3',text,3,role='assistant'),
            _message('m4','unrelated',4)]),corpus)
        paths=CorpusPaths.from_root(corpus)
        observed=read_session(corpus,'synthetic',limit=10,max_chars=10000)['messages']
        refs=[{'session_id':'synthetic','ordinal':m['ordinal'],'message_id':m['message_id'],
               'role':m['role'],'search_class':m['search_class']} for m in observed]
        groups=[{'source':0,'score':0.8,'text':text,'occurrences':[refs[0],refs[2]],'occurrence_count':2},
                {'source':1,'score':0.6,'text':'second fact','occurrences':[refs[1]],'occurrence_count':1}]
        bound=verified_binding(corpus)
        links,receipt=bind_links(corpus,groups,bound)
        require(receipt['occurrences']==3 and receipt['normalizations']==1,'BINDING')
        doc=freeze(groups,route='dense',candidate_budget=2,page_size=1,binding=bound,now=100)
        path=snapshots/'snapshot.json';publish(path,doc)

        def historic(cursor=None,roster=links,now=101):
            result,_=historical_page(corpus,doc,cursor,roster,now=now)
            require(result.pop('evidence_scope')=='CAPTURED_ARTIFACT_READBACK','SCOPE')
            require(result['currentness']=='NOT_RECHECKED','CURRENTNESS')
            return result

        first=historic()
        second=historic(first['next_cursor'])
        require(first==historic() and first['groups']+second['groups']==groups and second['exhausted'],'PARITY')
        strict,_=read_local(corpus,path,None,now=101)
        require(first==strict,'STRICT_PARITY')
        checks.append('exact text, duplicate occurrence provenance and replay')
        reject(lambda:historic(now=1000),ValueError,'EXPIRED')
        checks.append('fixed TTL enforced')
        missing=dict(links);missing.pop(ref_key(refs[2]))
        reject(lambda:historic(roster=missing),ValueError,'MISSING_SOURCE_LINK')
        corrupted={**links,ref_key(refs[2]):dict(links[ref_key(refs[2])],page_position=999)}
        reject(lambda:historic(roster=corrupted),ValueError,'SOURCE_LINK_MISMATCH')
        checks.append('missing and wrong duplicate occurrence link rejected')

        selected=links[ref_key(refs[0])]
        digest=selected['artifact_sha256']
        entry=accepted_entry_path(paths,digest);raw=entry.read_bytes()
        record=json.loads(raw);record['accepted_at']='2000-01-01T00:00:00Z'
        with CorpusMutationLock(paths,'synthetic-ledger-drift'):
            entry.write_text(json.dumps(record))
        try:
            reject(historic,ValueError,'LEDGER_CHANGED')
        finally:
            with CorpusMutationLock(paths,'synthetic-ledger-restore'):
                entry.write_bytes(raw)
        checks.append('selected ledger metadata drift rejected')
        with CorpusMutationLock(paths,'synthetic-ledger-missing'):
            entry.unlink()
        try:
            reject(historic,FileNotFoundError)
        finally:
            with CorpusMutationLock(paths,'synthetic-ledger-restore'):
                entry.write_bytes(raw)
        checks.append('missing selected ledger rejected')

        blob=paths.artifacts_sha256/(digest+'.zip')
        original=blob.read_bytes()
        with CorpusMutationLock(paths,'synthetic-blob-drift'):
            blob.write_bytes(bytes([original[0]^1])+original[1:])
        try:
            reject(historic,RuntimeError)
        finally:
            with CorpusMutationLock(paths,'synthetic-blob-restore'):
                blob.write_bytes(original)
        checks.append('same-size corrupt selected artifact rejected')

        with CorpusMutationLock(paths,'synthetic-projection-drift'):
            with sqlite3.connect(paths.db) as db:
                db.execute("UPDATE messages SET text='changed' WHERE message_id='m4'")
        reject(lambda:read_local(corpus,path,None,now=101),ValueError,'STALE_SOURCE')
        require(historic()==first,'HISTORICAL_STABILITY')
        checks.append('unrelated projection drift rejects strict cursor, historical scope remains explicit')
        with CorpusMutationLock(paths,'synthetic-selected-projection-drift'):
            with sqlite3.connect(paths.db) as db:
                db.execute("UPDATE messages SET text='changed' WHERE message_id='m1'")
        require(historic()==first,'HISTORICAL_STABILITY')
        reject(lambda:bind_links(corpus,groups,bound),ValueError,'SOURCE_CHANGED')
        checks.append('selected projection drift cannot be recaptured under old binding; historical source unchanged')
        require(not paths.mutation_lock.exists(),'LOCK_RELEASE')
    require(not root.exists(),'CLEANUP')
    return {'status':'PASS','checks':checks,'fixture_removed':True,'lock_released':True}


if __name__=='__main__':
    print(json.dumps(run(),sort_keys=True))
