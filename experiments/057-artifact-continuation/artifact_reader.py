"""Historical source-link reader, not current projection or full derivation verification."""
from contextlib import closing
from functools import lru_cache
import json
from pathlib import Path
import re
import sqlite3
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'056-compact-continuation'))
from compact import require, read_page, live
from source_adapter import binding
from artifact_match import match_message
from session_search.corpus_store import (
    CorpusPaths, CorpusMutationLock, _normalize_accepted_entry, _validate_accepted_entry,
    accepted_entry_digest, accepted_entry_path, read_accepted_ledger,
)
from session_search.strict_json import loads_strict

MAX_ARTIFACT_BYTES=16*1024*1024
MAX_NORMALIZATIONS=100
LINK_SQL="""
SELECT a.sha256 AS artifact_sha256,a.size_bytes,p.member_name,p.capture_sequence,
       ms.page_position,ms.source_object_sha256,ms.source_message_id,
       m.message_id,m.canonical_message_sha256 AS canonical,m.role,m.content_type,m.search_class,m.text
FROM messages m JOIN message_sources ms ON ms.message_row_id=m.row_id
JOIN payload_pages p ON p.page_id=ms.page_id
JOIN artifacts a ON a.artifact_id=p.artifact_id
WHERE m.session_id=? AND m.ordinal=? AND m.message_id IS ?
ORDER BY a.size_bytes,a.sha256,p.capture_sequence,ms.page_position,p.member_name
"""


def ref_key(ref):
    return ref['session_id'],ref['ordinal'],ref['message_id']


class ArtifactReader:
    """Bounded per-page cache; only accepted artifacts with exact ledger identities."""
    def __init__(self,paths):
        self.paths=paths
        self.normalizations=0
        self.artifact_bytes=0
        self._get=lru_cache(maxsize=8)(self._normalize)

    def _normalize(self,digest,entry_digest):
        require(isinstance(digest,str) and re.fullmatch('[a-f0-9]{64}',digest) is not None,'ARTIFACT_ID')
        entry=loads_strict(accepted_entry_path(self.paths,digest).read_text(encoding='utf-8'))
        _validate_accepted_entry(entry)
        require(entry['artifact_sha256']==digest and accepted_entry_digest(entry)==entry_digest,'LEDGER_CHANGED')
        size=entry['size_bytes']
        require(type(size) is int and 0<size<=MAX_ARTIFACT_BYTES,'ARTIFACT_BUDGET')
        require(self.normalizations<MAX_NORMALIZATIONS,'NORMALIZATION_BUDGET')
        self.normalizations+=1
        self.artifact_bytes+=size
        return _normalize_accepted_entry(self.paths,digest,entry)

    def text(self,link):
        artifact=self._get(link['artifact_sha256'],link['ledger_sha256'])
        return match_message(artifact.messages,link)

    def close(self):
        self._get.cache_clear()


def bind_links(root,groups,expected_binding):
    """Capture original source references while the verified projection is pinned."""
    paths=CorpusPaths.from_root(root)
    result={}
    reader=ArtifactReader(paths)
    start=time.monotonic()
    try:
        with CorpusMutationLock(paths,'artifact-link-capture-research'):
            require(binding(paths)==expected_binding,'SOURCE_CHANGED')
            ledger=read_accepted_ledger(paths)
            with closing(sqlite3.connect(paths.db.resolve().as_uri()+'?mode=ro',uri=True)) as db:
                db.row_factory=sqlite3.Row
                db.execute('PRAGMA query_only=ON')
                for group in groups:
                    for ref in group['occurrences']:
                        k=ref_key(ref)
                        require(k not in result,'DUPLICATE_REFERENCE')
                        links=db.execute(LINK_SQL,k).fetchall()
                        selected=None
                        for row in links:
                            link=dict(row)
                            text=link.pop('text')
                            require(text==group['text'] and link['role']==ref['role']
                                    and link['search_class']==ref['search_class'],'PROJECTION_READBACK')
                            if link['source_message_id']!=link['message_id'] or link['size_bytes']>MAX_ARTIFACT_BYTES:
                                continue
                            digest=link['artifact_sha256']
                            require(digest in ledger,'UNACCEPTED_SOURCE')
                            link['ledger_sha256']=accepted_entry_digest(ledger[digest])
                            if reader.text(link)==text:
                                selected=link
                                break
                        require(selected is not None,'NO_EXACT_SOURCE_LINK')
                        result[k]=selected
            require(binding(paths)==expected_binding,'SOURCE_CHANGED')
        return result,{'occurrences':len(result),'normalizations':reader.normalizations,
                       'artifact_bytes':reader.artifact_bytes,'wall_s':round(time.monotonic()-start,6)}
    finally:
        reader.close()


def historical_page(root,doc,cursor,links,*,now=None):
    """Read only selected accepted blobs; no current SQLite equality claim."""
    paths=CorpusPaths.from_root(root)
    clock=(lambda:int(time.time())) if now is None else (lambda:now)
    live(doc,clock())
    # Map representative reference to its entire captured occurrence roster.
    by_rep={ref_key(row['group']['occurrences'][0]):row['group']['occurrences'] for row in doc['rows']}
    reader=ArtifactReader(paths)
    def read(ref):
        texts=[]
        for occurrence in by_rep[ref_key(ref)]:
            k=ref_key(occurrence)
            require(k in links,'MISSING_SOURCE_LINK')
            text=reader.text(links[k])
            require(text is not None,'SOURCE_LINK_MISMATCH')
            texts.append(text)
        require(bool(texts) and all(t==texts[0] for t in texts),'OCCURRENCE_TEXT_MISMATCH')
        return texts[0]
    start=time.monotonic()
    try:
        with CorpusMutationLock(paths,'historical-artifact-page-research'):
            result=read_page(doc,cursor,read,now=clock())
            live(doc,clock())
        # Captured ranking, projected metadata and membership are historical, not rederived.
        result['evidence_scope']='CAPTURED_ARTIFACT_READBACK'
        return result,{'normalizations':reader.normalizations,'artifact_bytes':reader.artifact_bytes,
                       'wall_s':round(time.monotonic()-start,6)}
    finally:
        reader.close()
