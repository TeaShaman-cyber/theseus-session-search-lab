"""Matched monolingual stemming diagnostic on the frozen RUMBA cohort."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import time
from rumba_probe import accumulate, bm25, fts_tokens, fuse, load, plain, require


def stem_text(stemmer,text):
    return ' '.join(stemmer.stemWords([t.casefold() for t in fts_tokens(text)]))


def run(root):
    import snowballstemmer
    from importlib.metadata import version
    data,count,sample=load(root)
    totals=defaultdict(lambda:defaultdict(lambda:defaultdict(Counter)))
    stemmers={lang:snowballstemmer.stemmer(name) for lang,name in [('ru','russian'),('en','english')]}
    start=time.monotonic()
    for docs,qs in data:
        stemmed={lang:{i:stem_text(stemmers[lang],t) for i,t in docs[lang].items()} for lang in stemmers}
        for q in qs:
            for lang,stemmer in stemmers.items():
                exact=bm25(docs[lang],q[lang],q['valid'])
                stem=bm25(stemmed[lang],stem_text(stemmer,q[lang]),q['valid'])
                for name,rank in [('literal',exact),('stem',stem),('fused',fuse(exact,stem))]:
                    accumulate(totals,rank,q,docs['ru'],lang+'_'+name)
    return dict(sample_sha=sample,counts=count,snowballstemmer=version('snowballstemmer'),metrics=plain(totals),seconds=round(time.monotonic()-start,3))

if __name__=='__main__':
    import os
    root=Path(os.environ['RUMBA_SCRATCH']);require(root.is_dir() and not root.is_symlink() and root.stat().st_mode&0o077==0,'private scratch')
    print(json.dumps(run(root),sort_keys=True,indent=2))
