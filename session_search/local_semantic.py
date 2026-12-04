"""Opt-in, snapshot-bound local semantic discovery. Source remains authoritative."""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
import hashlib
import json
import math
import os
import re
from pathlib import Path
import sqlite3
import struct
import tempfile

from .search import group_exact_search_rows

DIM = 384
MAX_TEXTS = 2048
RECIPE = 'deepvk/USER2-small@23f65b34cf7632032061f5cc66c14714e6d4cee4:fp32:512:mean:l2:v1'
FORMAT = 'local-semantic-v1'
SOURCE_FILENAME = 'corpus.sqlite3'
SCOPES = "search_class IN ('dialogue','evidence') AND length(CAST(text AS BLOB))>0"


def require(ok, code):
    if not ok:
        raise ValueError(code)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def file_digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def source_identity(path):
    path = path.resolve(strict=True)
    for suffix in ('-wal', '-journal', '-shm'):
        require(not Path(str(path)+suffix).exists(), 'SOURCE_NOT_QUIESCENT')
    def stamp():
        st = path.stat()
        return st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns
    before = stamp()
    sha = file_digest(path)
    require(before == stamp(), 'SOURCE_CHANGED')
    for suffix in ('-wal','-journal','-shm'):
        require(not Path(str(path)+suffix).exists(), 'SOURCE_NOT_QUIESCENT')
    return sha


@contextmanager
def readonly(path):
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA query_only=ON')
        yield db


def scope_clause(session_id):
    if session_id is None:
        return SCOPES, ()
    require(isinstance(session_id, str) and 0 < len(session_id) <= 512, 'SESSION_INVALID')
    return SCOPES+' AND session_id=?', (session_id,)


def roster(db, session_id, cap):
    clause, params = scope_clause(session_id)
    if session_id is not None:
        require(db.execute('SELECT 1 FROM sessions WHERE session_id=?', params).fetchone(), 'SESSION_NOT_FOUND')
    found: dict[str, int] = {}
    for r in db.execute('SELECT row_id,text FROM messages WHERE '+clause+' ORDER BY row_id', params):
        t = r['text']
        if t in found:
            continue
        if len(found) == cap:
            return list(found.items()), 'PARTIAL'
        found[t] = r['row_id']
    return list(found.items()), 'COMPLETE_PROJECTION'


def vector_blob(values):
    require(len(values) == DIM, 'VECTOR_DIMENSION')
    require(all(math.isfinite(x) for x in values), 'VECTOR_NONFINITE')
    require(abs(math.hypot(*values)-1) < .001, 'VECTOR_NORM')
    return struct.pack('<384f', *values)


def unpack(raw):
    require(len(raw) == 4*DIM, 'VECTOR_DIMENSION')
    values = struct.unpack('<384f', raw)
    vector_blob(values)
    return values


def private_index(path, corpus):
    require(os.name == 'posix', 'POSIX_REQUIRED')
    require(not path.resolve().is_relative_to(corpus.resolve()), 'INDEX_INSIDE_SOURCE')
    require(not path.is_symlink() and path.parent.is_dir(), 'INDEX_PATH_INVALID')
    require(path.parent.stat().st_mode & 0o077 == 0, 'INDEX_PARENT_NOT_PRIVATE')
    if path.exists():
        require(path.is_file() and path.stat().st_mode & 0o077 == 0, 'INDEX_NOT_PRIVATE')


def build(corpus, index, encoder, *, max_texts, session_id=None, resume_from=None):
    corpus, index = Path(corpus), Path(index)
    require(type(max_texts) is int and 1 <= max_texts <= MAX_TEXTS, 'INDEX_LIMIT_INVALID')
    private_index(index, corpus)
    require(not index.exists(), 'INDEX_EXISTS')
    source = (corpus / SOURCE_FILENAME).resolve(strict=True)
    identity = source_identity(source)
    with readonly(source) as db:
        rows, coverage = roster(db, session_id, max_texts)
        previous = checkpoint_rows(db, corpus, resume_from, identity, session_id, max_texts, rows)
    metadata = dict(format=FORMAT, recipe=RECIPE, source_sha256=identity,
                    session=json.dumps(session_id), coverage=coverage,
                    cap=str(max_texts), count=str(len(rows)))
    with tempfile.TemporaryDirectory(prefix='.semantic-', dir=index.parent) as directory:
        tmp = Path(directory) / 'index.sqlite3'
        tmp.touch(mode=0o600, exist_ok=False)
        with closing(sqlite3.connect(tmp)) as db:
            db.execute('CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)')
            db.execute('CREATE TABLE vectors(row_id INTEGER PRIMARY KEY, text_sha TEXT NOT NULL, vector BLOB NOT NULL, vector_sha TEXT NOT NULL)')
            db.executemany('INSERT INTO meta VALUES (?,?)', metadata.items())
            db.executemany('INSERT INTO vectors VALUES (?,?,?,?)', previous)
            for offset in range(len(previous), len(rows), 8):
                batch = rows[offset:offset+8]
                vectors = encoder.encode([t for t, _ in batch], query=False)
                require(len(vectors) == len(batch), 'VECTOR_ROSTER')
                for (text, row_id), vector in zip(batch, vectors, strict=True):
                    raw = vector_blob(vector)
                    db.execute('INSERT INTO vectors VALUES (?,?,?,?)', (row_id,digest(text.encode()),raw,digest(raw)))
            db.commit()
        require((corpus/SOURCE_FILENAME).resolve(strict=True)==source and source_identity(source)==identity, 'SOURCE_CHANGED')
        # Atomic create, never replace an existing index (including concurrent builders).
        try:
            os.link(tmp, index)
        except FileExistsError:
            raise ValueError('INDEX_EXISTS') from None
    return dict(coverage=coverage, indexed_texts=len(rows), reused_texts=len(previous), scope='session' if session_id is not None else 'global', evidence_status='UNADJUDICATED')


def checked_meta(db, identity):
    meta = dict(db.execute('SELECT key,value FROM meta'))
    require(meta.get('format') == FORMAT, 'INDEX_FORMAT')
    require(meta.get('recipe') == RECIPE, 'RECIPE_MISMATCH')
    require(meta.get('source_sha256') == identity, 'SOURCE_MISMATCH')
    require(set(meta) == {'format','recipe','source_sha256','session','coverage','cap','count'}, 'INDEX_META')
    return meta


def checked_vectors(index_db, rows):
    by_id = {i: t for t, i in rows}
    found = {}
    for r in index_db.execute('SELECT row_id,text_sha,vector,vector_sha FROM vectors'):
        i = r['row_id']
        require(i in by_id and digest(by_id[i].encode()) == r['text_sha'], 'INDEX_ROSTER')
        require(digest(r['vector']) == r['vector_sha'], 'VECTOR_DIGEST')
        unpack(r['vector'])
        found[i] = tuple(r)
    require(set(found) == set(by_id), 'INDEX_ROSTER')
    return [found[i] for _,i in rows]


def checkpoint_rows(db, corpus, resume_from, identity, session_id, cap, rows):
    if resume_from is None:
        return []
    prior = Path(resume_from)
    private_index(prior, corpus)
    with readonly(prior) as idx:
        idx.execute('BEGIN')
        meta = checked_meta(idx, identity)
        require(json.loads(meta['session']) == session_id, 'RESUME_SCOPE')
        old_cap = int(meta['cap'])
        require(1 <= old_cap < cap, 'RESUME_LIMIT')
        old_rows, coverage = roster(db, session_id, old_cap)
        require(meta['coverage'] == coverage and int(meta['count']) == len(old_rows), 'INDEX_COVERAGE')
        require(coverage == 'PARTIAL', 'RESUME_COMPLETE')
        require(rows[:len(old_rows)] == old_rows, 'RESUME_PREFIX')
        return checked_vectors(idx, old_rows)


def ranked_rows(index_db, rows, query):
    ranks = []
    for i,_,raw,_ in checked_vectors(index_db, rows):
        v = struct.unpack('<384f', raw)
        ranks.append((math.fsum(a*b for a,b in zip(v,query,strict=True)),i))
    return sorted(ranks, key=lambda x: (-x[0],x[1]))


def source_groups(db, selected, session_id):
    if not selected:
        return []
    clause, params = scope_clause(session_id)
    scores = dict(selected)
    placeholders = ','.join('?' for _ in selected)
    sql = ('SELECT m.session_id,s.title AS session_title,s.coverage_state AS session_coverage,'
           'm.ordinal,m.message_id,m.role,m.content_type,m.search_class,m.create_time,m.text '
           'FROM messages m JOIN sessions s ON m.session_id=s.session_id WHERE '+
           clause.replace('session_id=?','m.session_id=?')+' AND m.text IN ('+placeholders+') ORDER BY m.session_id,m.ordinal')
    rows = [dict(r, score=scores[r['text']]) for r in db.execute(sql, (*params,*scores))]
    groups = {g['text']:g for g in group_exact_search_rows(rows)}
    require(set(groups)==set(scores), 'SOURCE_READBACK')
    return [groups[text] for text,_ in selected]


def retrieve(corpus, index, encoder, query, *, limit=8):
    require(isinstance(query,str) and 0 < len(query.strip()) and len(query) <= 8192, 'QUERY_INVALID')
    require(type(limit) is int and 1 <= limit <= 20, 'RESULT_LIMIT_INVALID')
    corpus,index = Path(corpus),Path(index)
    private_index(index, corpus)
    source = (corpus / SOURCE_FILENAME).resolve(strict=True)
    identity = source_identity(source)
    with readonly(index) as idx, readonly(source) as db:
        meta = checked_meta(idx,identity)
        session_id = json.loads(meta['session'])
        cap = int(meta['cap'])
        require(1 <= cap <= MAX_TEXTS, 'INDEX_LIMIT_INVALID')
        rows,coverage = roster(db,session_id,cap)
        require(meta['coverage'] == coverage and int(meta['count']) == len(rows), 'INDEX_COVERAGE')
        vectors = encoder.encode([query],query=True)
        require(len(vectors)==1,'VECTOR_ROSTER')
        ranks = ranked_rows(idx,rows,unpack(vector_blob(vectors[0])))
        by_id = {i:t for t,i in rows}
        groups = source_groups(db,[(by_id[i],score) for score,i in ranks[:limit]],session_id)
    require((corpus/SOURCE_FILENAME).resolve(strict=True)==source and source_identity(source)==identity,'SOURCE_CHANGED')
    return dict(coverage=coverage,indexed_texts=len(rows),scope='session' if session_id is not None else 'global',evidence_status='UNADJUDICATED',groups=groups)


def index_name(value):
    require(isinstance(value,str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}\.sqlite3',value), 'INDEX_NAME_INVALID')
    return value


def configured_paths(name):
    corpus = Path(os.environ['SESSION_SEARCH_LOCAL_CORPUS']).resolve(strict=True)
    model = Path(os.environ['SESSION_SEARCH_LOCAL_MODEL']).resolve(strict=True)
    root = Path(os.environ['SESSION_SEARCH_LOCAL_INDEX_DIR']).resolve(strict=True)
    index = root / index_name(name)
    if not index.resolve().is_relative_to(root):
        raise ValueError('INDEX_OUTSIDE_ROOT')
    return corpus,index,model


def main(argv=None):
    from .local_user2 import User2Encoder
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--index',required=True,help='Index filename in operator-configured directory')
    parser.add_argument('--representation',choices=('head','windows'),default='head')
    sub = parser.add_subparsers(dest='command',required=True)
    b = sub.add_parser('build')
    b.add_argument('--max-texts',type=int,required=True)
    b.add_argument('--session')
    b.add_argument('--resume-from',help='Existing checkpoint filename in the same index directory')
    s = sub.add_parser('search')
    s.add_argument('query')
    s.add_argument('--limit',type=int,default=8)
    args = parser.parse_args(argv)
    try:
        corpus,index,model = configured_paths(args.index)
        encoder = User2Encoder(model)
        if args.representation=='windows':
            from . import local_window_semantic
            if args.command=='build':
                require(args.resume_from is None, 'WINDOW_RESUME_UNSUPPORTED')
                result = local_window_semantic.build(corpus,index,encoder,max_texts=args.max_texts,session_id=args.session)
            else:
                result = local_window_semantic.retrieve(corpus,index,encoder,args.query,limit=args.limit)
        elif args.command=='build':
            prior = index.parent / index_name(args.resume_from) if args.resume_from is not None else None
            result = build(corpus,index,encoder,max_texts=args.max_texts,session_id=args.session,resume_from=prior)
        else:
            result = retrieve(corpus,index,encoder,args.query,limit=args.limit)
    except (ValueError,OSError,sqlite3.Error,RuntimeError,ImportError,KeyError) as exc:
        # No model exceptions, source data, paths or query texts in diagnostics.
        parser.exit(1,'LOCAL_SEMANTIC_FAILED: '+type(exc).__name__+'\n')
    print(json.dumps(result,ensure_ascii=False))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
