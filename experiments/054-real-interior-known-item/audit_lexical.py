"""Post-hoc aggregate-only diagnosis of strict FTS misses on the frozen 054 pool."""
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import runpy
import sqlite3
import sys

from transformers import AutoTokenizer


def run(root,model):
    m=runpy.run_path(str(Path(__file__).with_name('probe.py')))
    tok=AutoTokenizer.from_pretrained(str(model),local_files_only=True,trust_remote_code=False)
    docs,_,_,before=m['prepare'](root,tok)
    roster=sorted(docs,key=lambda t:(len(t),t))
    full=tok([m['DP']+t for t in roster],truncation=False,verbose=False)['input_ids']
    queries,_=m['build_queries'](roster,tok,full)
    counts=Counter()
    require=m['require']
    with closing(sqlite3.connect(':memory:')) as db:
        db.execute('CREATE VIRTUAL TABLE docs USING fts5(body)')
        db.executemany('INSERT INTO docs(rowid,body) VALUES(?,?)',((i+1,t) for i,t in enumerate(roster)))
        for i,_,_,_,q,_ in queries:
            def match(query):
                return db.execute('SELECT count(*) FROM docs WHERE rowid=? AND docs MATCH ?',
                                  (i+1,query)).fetchone()[0]
            if match(m['fts_query'](q,operator='AND')):
                continue
            counts['and_misses']+=1
            terms=m['fts_tokens'](q)
            missing=[j for j,t in enumerate(terms) if not match('"'+t.replace('"','""')+'"')]
            counts['missing_term_count']+=len(missing)
            counts['misses_with_only_edge_terms_missing']+=int(bool(missing) and all(j in (0,len(terms)-1) for j in missing))
            counts['misses_with_interior_terms_missing']+=int(any(j not in (0,len(terms)-1) for j in missing))
            if missing:
                text=roster[i]
                loc=text.find(q)
                require(loc>=0,'SOURCE_EXCERPT_EXACT')
                left=loc>0 and text[loc-1].isalnum() and q[0].isalnum()
                right=loc+len(q)<len(text) and text[loc+len(q)].isalnum() and q[-1].isalnum()
                counts['misses_with_observed_clipped_edge_and_missing_edge_term']+=int(
                    (left and 0 in missing) or (right and len(terms)-1 in missing))
    require(m['sha'](m['CorpusPaths'].from_root(root).db)==before,'SOURCE_CHANGED')
    return {'scope':'posthoc lexical AND diagnostic, aggregate only','queries':len(queries),
            'counts':dict(counts),'source_unchanged':True}


if __name__=='__main__':
    print(json.dumps(run(*map(Path,sys.argv[1:3])),sort_keys=True,indent=2))
