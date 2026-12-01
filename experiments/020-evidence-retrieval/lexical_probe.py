"""Native lexical control on the frozen evidence fixture."""
import json
from pathlib import Path
import tempfile
from evidence_probe import fixture, evaluate
from ranking_probe import build
from session_search.search import search_corpus_flat


def run():
    d=fixture()
    arms={a:{} for a in ('strict','recall')}
    with tempfile.TemporaryDirectory() as t:
        c=build(Path(t),d['docs'])
        for q in d['queries']:
            for a in arms:
                rows=search_corpus_flat(c,q['text'],['dialogue','evidence'],8,recall=(a=='recall'))
                arms[a][q['id']]=[r['message_id'] for r in rows]
    return dict(metrics={a:evaluate(d,o) for a,o in arms.items()},orders=arms)


if __name__=='__main__':
    print(json.dumps(run(),sort_keys=True,ensure_ascii=False,indent=2))
