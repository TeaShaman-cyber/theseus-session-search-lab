"""Fixed RRF diagnostic; no fitted weights or relevance threshold."""
import json
from pathlib import Path
from evidence_probe import fixture, evaluate
from ranking_probe import fusion


def run(root, models):
    d=fixture()
    lex=json.loads((root/'lexical.json').read_bytes())['orders']['recall']
    out={}
    for name in models:
        o=json.loads((root/name/'summary.json').read_bytes())['order']
        order={q:fusion(lex[q],r,8) for q,r in o.items()}
        out[name]=dict(metrics=evaluate(d,order),orders=order)
    return out


if __name__=='__main__':
    root=Path(__file__).resolve().parent/'result'
    print(json.dumps(run(root,('nemotron','qwen4','qwen8','harrier06','kalm')),sort_keys=True,ensure_ascii=False,indent=2))
