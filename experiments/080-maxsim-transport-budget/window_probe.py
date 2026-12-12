import json, time, resource
from collections import Counter
from contextlib import closing
from pathlib import Path
from session_search.semantic_generation import _build_plan, _readonly, ELIGIBLE
from session_search.maxsim_cloud_refresh import validate_plan
from session_search.local_user2 import verify_tokenizer_files
from session_search.user2_windows import plan_stream_document, body_intervals
from transformers import AutoTokenizer

started=time.monotonic()
doc=json.loads(Path('/qualified-plan.json').read_text())
trusted,_,_=validate_plan(doc,doc['plan_sha256'])
with closing(_readonly('/corpus/corpus.sqlite3')) as db:
    rows=db.execute('SELECT m.session_id,s.title AS session_title,s.coverage_state AS session_coverage,s.coverage_reason AS session_coverage_reason,m.ordinal,m.message_id,m.local_identity,m.canonical_message_sha256,m.role,m.content_type,m.search_class,m.create_time,m.provider_order,m.text FROM messages m JOIN sessions s ON s.session_id=m.session_id WHERE '+ELIGIBLE+' ORDER BY m.session_id,m.ordinal,m.local_identity')
    captured=_build_plan(trusted.source['accepted_set_sha256'],rows)
assert captured.receipt()==trusted.receipt() and captured.keys==trusted.keys
model=verify_tokenizer_files(Path('/app/model'))
tok=AutoTokenizer.from_pretrained(str(model),local_files_only=True,trust_remote_code=False)
lengths=Counter(); windows=Counter(); total_tokens=0; padded_tokens=0; maximum=0; total_windows=0
for i,text in enumerate(captured.texts):
    # Use the actual recipe, not approximate character/token ratios.
    plan=plan_stream_document(tok,text)
    n=plan[-1].end; w=len(plan)
    assert tuple((r.start,r.end) for r in plan)==body_intervals(n)
    lengths[n]+=1; windows[w]+=1; total_tokens+=n; total_windows+=w; maximum=max(maximum,n)
    padded_tokens+=sum(len(r.input_ids) for r in plan)
    if (i+1)%20000==0:
        print(json.dumps({'progress':i+1,'elapsed_s':round(time.monotonic()-started,2),'windows_so_far':total_windows}),flush=True)

def quantiles(counts):
    n=sum(counts.values()); result={}
    for q in (0.5,0.9,0.95,0.99):
        c=0
        for key,v in sorted(counts.items()):
            c+=v
            if c>=q*n:
                result[str(q)]=key; break
    return result
print(json.dumps({'status':'PASS','distinct':len(captured.keys),'occurrences':captured.occurrences,'source_receipt_equal':True,'exact_key_roster_equal':True,'body_tokens':total_tokens,'input_tokens_including_overlap_and_prefix':padded_tokens,'windows':total_windows,'window_histogram':dict(sorted(windows.items())),'window_quantiles':quantiles(windows),'token_quantiles':quantiles(lengths),'max_body_tokens':maximum,'raw_float32_bytes':total_windows*384*4,'elapsed_s':round(time.monotonic()-started,2),'peak_rss_kib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}),flush=True)
