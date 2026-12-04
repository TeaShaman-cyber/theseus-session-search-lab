"""Synthetic real-reader integration checks. No external calls."""
import json
from pathlib import Path
import sqlite3
import tempfile
from unittest.mock import patch

from compact import freeze, publish, require
from source_adapter import verified_binding, read_local, exact_text
from session_search.corpus_store import CorpusPaths, CorpusMutationLock, ingest_artifact
from session_search.session_read import read_session
from test_corpus_store import _message, _write_capture


def reject(call, code):
    try:
        call()
    except ValueError as exc:
        require(str(exc)==code,'UNEXPECTED_ERROR')
    else:
        raise AssertionError('EXPECTED_REJECTION')


def run():
    checks=[]
    with tempfile.TemporaryDirectory(prefix='ss056-synthetic-') as scratch:
        root=Path(scratch)
        corpus=root/'corpus'
        snapshots=root/'snapshots'
        snapshots.mkdir(mode=0o700)
        text='Evidence: чай 🍵; original message.'
        ingest_artifact(_write_capture(root/'source.zip','synthetic',[
            _message('m1',text,1,role='user'),
            _message('m2','second fact',2),
            _message('m3',text,3,role='assistant')]),corpus)
        paths=CorpusPaths.from_root(corpus)
        observed=read_session(corpus,'synthetic',limit=10,max_chars=10000)['messages']
        refs=[{'session_id':'synthetic','ordinal':m['ordinal'],'message_id':m['message_id'],
               'role':m['role'],'search_class':m['search_class']} for m in observed]
        groups=[{'source':0,'score':0.8,'text':text,'occurrences':[refs[0],refs[2]],'occurrence_count':2},
                {'source':1,'score':0.6,'text':'second fact','occurrences':[refs[1]],'occurrence_count':1}]
        initial=verified_binding(corpus)
        doc=freeze(groups,route='dense',candidate_budget=2,page_size=1,binding=initial,now=100)
        path=snapshots/'snapshot.json'
        publish(path,doc)
        first,_=read_local(corpus,path,None,now=101)
        second,_=read_local(corpus,path,first['next_cursor'],now=102)
        replay,_=read_local(corpus,path,None,now=103)
        require(first==replay and first['groups']+second['groups']==groups and second['exhausted'],'PARITY')
        checks.append('real reader exact replay and duplicate provenance')
        with patch('source_adapter.exact_text',side_effect=AssertionError('unexpected readback')):
            reject(lambda:read_local(corpus,path,None,now=1000),'EXPIRED')
        checks.append('expiry before readback')
        blocked_path=snapshots/'blocked.json'
        publish(blocked_path,freeze(groups,route='dense',candidate_budget=2,page_size=1,
                                    max_bytes=2,binding=initial,now=100))
        with patch('source_adapter.exact_text',side_effect=AssertionError('unexpected readback')):
            blocked,_=read_local(corpus,blocked_path,None,now=101)
        require(blocked['status']=='BLOCKED_GROUP_BUDGET' and not blocked['exhausted']
                and blocked['next_cursor'] is None and blocked['offset']==0,'BLOCKED')
        require(exact_text(corpus,blocked['blocked_reference'])==text,'DIRECT_REFERENCE')
        checks.append('oversized group explicit block and valid direct reference')
        for suffix in ('-wal','-journal','-shm'):
            sidecar=Path(str(paths.db)+suffix)
            sidecar.touch(exist_ok=False)
            try:
                with patch('source_adapter.exact_text',side_effect=AssertionError('unexpected readback')):
                    reject(lambda:read_local(corpus,path,None,now=101),'SOURCE_WITNESS_UNAVAILABLE')
            finally:
                sidecar.unlink()
            require(not paths.mutation_lock.exists(),'LOCK_RELEASE')
        checks.append('non-quiescent source rejected before text')
        ledger=next(paths.accepted_ledger.glob('*.json'))
        original=ledger.read_bytes()
        record=json.loads(original)
        record['accepted_at']='2000-01-01T00:00:00Z'
        with CorpusMutationLock(paths,'synthetic-ledger-change'):
            ledger.write_text(json.dumps(record))
        try:
            with patch('source_adapter.exact_text',side_effect=AssertionError('unexpected readback')):
                reject(lambda:read_local(corpus,path,None,now=101),'STALE_SOURCE')
        finally:
            with CorpusMutationLock(paths,'synthetic-ledger-restore'):
                ledger.write_bytes(original)
        checks.append('same-membership ledger drift rejected')
        require(verified_binding(corpus)==initial,'RESTORE')
        with CorpusMutationLock(paths,'synthetic-physical-change'):
            with sqlite3.connect(paths.db) as db:
                db.execute('PRAGMA user_version=1')
        with patch('source_adapter.exact_text',side_effect=AssertionError('unexpected readback')):
            reject(lambda:read_local(corpus,path,None,now=101),'STALE_SOURCE')
        checks.append('physical-only DB drift conservatively rejected')
        refreshed=verified_binding(corpus)
        changed_path=snapshots/'changed.json'
        publish(changed_path,freeze(groups,route='dense',candidate_budget=2,page_size=1,
                                    binding=refreshed,now=100))
        with CorpusMutationLock(paths,'synthetic-semantic-change'):
            with sqlite3.connect(paths.db) as db:
                db.execute("UPDATE messages SET text='changed' WHERE message_id='m1'")
        with patch('source_adapter.exact_text',side_effect=AssertionError('unexpected readback')):
            reject(lambda:read_local(corpus,changed_path,None,now=101),'STALE_SOURCE')
        checks.append('semantic DB drift rejected before readback')
        require(not paths.mutation_lock.exists(),'LOCK_RELEASE')
    require(not root.exists(),'CLEANUP')
    return {'status':'PASS','checks':checks,'fixture_removed':True,'lock_released':True}


if __name__=='__main__':
    print(json.dumps(run(),sort_keys=True))
