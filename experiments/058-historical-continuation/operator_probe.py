"""Existing operator depth20 -> historical pages5, live synthetic-only Qdrant.

No production API changes, no private text/vector uploads.
"""
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time

from historical import freeze_historical, publish, require, read_historical, remove_expired, encoded
from artifact_reader import bind_links, ref_key
from source_adapter import verified_binding, read_local
from compact import freeze
from session_search.corpus_store import CorpusPaths, ingest_artifact, CorpusMutationLock, accepted_entry_path
from session_search.semantic_operator import operator_search, operator_refresh
from test_corpus_store import _message, _write_capture
from opentelemetry import metrics, trace
from session_search.embedding_service import EmbeddingService
from session_search.local_user2 import User2Encoder
from session_search.qdrant_index import QdrantIndex
from session_search.semantic_transport import QdrantHTTPTransport

HERE=Path(__file__).resolve().parent
prior=runpy.run_path('experiments/044-semantic-search-live/probe.py')
NAME='theseus-ss466-history-058'
COLLECTION='/collections/'+NAME
api,inventory=prior['api'],prior['inventory']


def invoke(root,path,cursor):
    process=subprocess.run([sys.executable,str(HERE/'worker.py')],
        input=encoded({'root':str(root),'path':str(path),'cursor':cursor}),
        stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=45,check=False)
    return process.returncode,json.loads(process.stdout)


def reject(call,code):
    try:
        call()
    except ValueError as exc:
        require(str(exc)==code,'UNEXPECTED_ERROR')
    else:
        raise AssertionError('EXPECTED_REJECTION')


def run(model):
    before=inventory();require(NAME not in before,'COLLECTION_EXISTS')
    created=False
    try:
        require(api(COLLECTION,{'vectors':{'size':384,'distance':'Dot'}},'PUT') is True,'CREATE')
        created=True
        require(api(COLLECTION+'/index?wait=true',{'field_name':'generations','field_schema':'keyword'},'PUT')['status']=='completed','INDEX')
        with tempfile.TemporaryDirectory(prefix='ss058-operator-') as scratch:
            root=Path(scratch);corpus=root/'corpus';receipts=root/'receipts';snapshots=root/'snapshots';snapshots.mkdir(mode=0o700)
            texts=[f'Synthetic note {i}: check the integration report for subsystem {i}.' for i in range(25)]
            texts.append('Synthetic unique database verification: PostgreSQL transaction isolation.')
            ingest_artifact(_write_capture(root/'a.zip','synthetic-a',[
                _message('a'+str(i) if i!=25 else None,t,float(i+1),role='user')
                for i,t in enumerate(texts)]),corpus)
            ingest_artifact(_write_capture(root/'b.zip','synthetic-b',[
                _message('b0',texts[25],30,role='assistant')]),corpus)
            tracer,meter=trace.get_tracer('synthetic'),metrics.get_meter('synthetic')
            service=EmbeddingService(lambda:User2Encoder(model),tracer,meter)
            index=QdrantIndex(QdrantHTTPTransport(prior['BASE']+COLLECTION),tracer,meter)
            refreshed=operator_refresh(corpus,receipts,index,service.execute)
            require((refreshed['status'],refreshed['distinct'],refreshed['occurrences'])==('READY',26,27),'READY')
            bound=verified_binding(corpus)
            query=texts[25]
            calls=[]
            def execute(request,**kw):
                calls.append(request['kind'])
                return service.execute(request,**kw)
            result=operator_search(corpus,receipts,index,execute,query,limit=20,max_bytes=1048576,max_occurrences=512)
            require(result['status']=='FOUND' and not result['output_truncated'] and result['candidate_count']==len(result['groups'])==20,'OPERATOR_ROSTER')
            require(calls==['query'],'QUERY_COUNT')
            require(verified_binding(corpus)==bound,'SOURCE_CHANGED')
            groups=[dict(g,source=i) for i,g in enumerate(result['groups'])]
            require(any(r['message_id'] is None for g in groups for r in g['occurrences']),'ANONYMOUS_NOT_FOUND')
            require(any(g['occurrence_count']>1 for g in groups),'DUPLICATE_NOT_FOUND')
            links,_=bind_links(corpus,groups,bound)
            opts=dict(route='user2_current512',candidate_budget=20,page_size=5,max_bytes=16384,max_occurrences=256,binding=bound,
                      query_ref=hashlib.sha256(query.encode()).hexdigest(),now=int(time.time()))
            strict=freeze(groups,**opts);doc=freeze_historical(corpus,groups,links,**opts)
            path=snapshots/'historical.json';strict_path=snapshots/'strict.json';publish(path,doc);publish(strict_path,strict)
            first_status,first=invoke(corpus,path,None)
            require(first_status==0,'FIRST_PAGE')
            seen=[];cursor=None;pages=0
            while True:
                status,res=invoke(corpus,path,cursor);require(status==0,'PAGE_PROCESS')
                p=res['page'];require(p['returned']<=5 and p['group_bytes']<=16384,'PAGE_BUDGET')
                require(p['coverage']=='BOUNDED_CANDIDATES_ONLY' and p['currentness']=='NOT_RECHECKED'
                        and p['evidence_scope']=='CAPTURED_ARTIFACT_READBACK','SCOPE')
                seen.extend(p['groups']);pages+=1;cursor=p['next_cursor']
                if cursor is None:
                    require(p['exhausted'],'EXHAUSTION');break
            require(seen==groups,'ROSTER_PARITY')
            require([{k:v for k,v in g.items() if k!='source'} for g in seen]==result['groups'],'OPERATOR_GROUP_PARITY')
            # Real cooperative writer adds a new accepted artifact, not a change to captured sources.
            ingest_artifact(_write_capture(root/'c.zip','synthetic-c',[_message('c0','New unrelated accepted message.',40)]),corpus)
            reject(lambda:read_local(corpus,strict_path,None),'STALE_SOURCE')
            status,replay=invoke(corpus,path,None)
            require(status==0 and replay['page']==first['page'],'HISTORICAL_AFTER_APPEND')
            # Expiry/cleanup on a separately scoped snapshot, never delete live one.
            expired=snapshots/'expired.json'
            publish(expired,freeze_historical(corpus,groups,links,**{**opts,'now':int(time.time())-901}))
            status,error=invoke(corpus,expired,None)
            require(status!=0 and error.get('code')=='EXPIRED','EXPIRY')
            reject(lambda:remove_expired(corpus,path,now=int(time.time())),'NOT_EXPIRED')
            remove_expired(corpus,expired,now=int(time.time()))
            require(not expired.exists() and path.is_file(),'SCOPED_CLEANUP')
            # Corrupt only synthetic private snapshot; link digest must fail before source read.
            raw=path.read_bytes()
            mutated=json.loads(raw);mutated['source_links'][0]['link']['page_position']+=1
            path.write_bytes(encoded(mutated))
            status,error=invoke(corpus,path,None);require(status!=0 and error.get('code')=='INTEGRITY','LINK_INTEGRITY')
            path.write_bytes(raw)
            # Exact selected ledger identity and blob checks.
            selected=next(iter(links.values()));paths=CorpusPaths.from_root(corpus)
            entry=accepted_entry_path(paths,selected['artifact_sha256']);entry_bytes=entry.read_bytes()
            with CorpusMutationLock(paths,'synthetic-ledger-change'):
                record=json.loads(entry_bytes);record['accepted_at']='2000-01-01T00:00:00Z';entry.write_text(json.dumps(record))
            try:
                status,error=invoke(corpus,path,None);require(status!=0 and error.get('code')=='LEDGER_CHANGED','LEDGER_REJECTION')
            finally:
                with CorpusMutationLock(paths,'synthetic-ledger-restore'):entry.write_bytes(entry_bytes)
            blob=paths.artifacts_sha256/(selected['artifact_sha256']+'.zip');blob_bytes=blob.read_bytes()
            with CorpusMutationLock(paths,'synthetic-blob-change'):blob.write_bytes(bytes([blob_bytes[0]^1])+blob_bytes[1:])
            try:
                status,error=invoke(corpus,path,None);require(status!=0,'BLOB_REJECTION')
            finally:
                with CorpusMutationLock(paths,'synthetic-blob-restore'):blob.write_bytes(blob_bytes)
            require(not paths.mutation_lock.exists(),'LOCK_RELEASE')
            require(calls==['query'],'CONTINUATION_ENCODER_CALL')
            output={'status':'PASS','scope':'live synthetic actual current operator; research adapter only',
                    'distinct':26,'occurrences':27,'captured_groups':len(groups),'captured_occurrences':len(links),
                    'pages':pages,'page_size':5,'initial_query_encoding_calls':len(calls),
                    'exact_operator_group_parity':True,'anonymous_and_duplicate_occurrences':True,
                    'strict_rejects_ingest_historical_replays':True,'expiry_and_scoped_cleanup':True,
                    'corrupt_link_and_ledger_blob_rejection':True,'lock_released':True}
        require(not Path(scratch).exists(),'CLEANUP');output['fixture_removed']=True
    finally:
        if created:
            require(api(COLLECTION,method='DELETE') is True,'DELETE_TEMP_COLLECTION')
            require(inventory()==before,'INVENTORY_RESTORE')
    output['collection_inventory_restored']=True
    return output


if __name__=='__main__':
    print(json.dumps(run(Path(sys.argv[1])),sort_keys=True))
