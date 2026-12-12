"""Offline measured CPU and serialization budget for the exact existing recipe."""
import gzip
import json
import resource
import struct
import time
from contextlib import closing
from pathlib import Path
from session_search.semantic_generation import _build_plan, _readonly, ELIGIBLE
from session_search.maxsim_cloud_refresh import validate_plan
from session_search.local_user2 import User2Encoder, vector_blob
from session_search.maxsim_matrix import DocumentSpec, build_point, verify_matrix
from session_search.semantic_transport import _wire_json, MAX_QDRANT_BODY
from session_search.user2_windows import plan_stream_document

doc = json.loads(Path('/qualified-plan.json').read_text())
trusted, _, _ = validate_plan(doc, doc['plan_sha256'])
with closing(_readonly('/corpus/corpus.sqlite3')) as db:
    rows = db.execute('SELECT m.session_id,s.title AS session_title,s.coverage_state AS session_coverage,s.coverage_reason AS session_coverage_reason,m.ordinal,m.message_id,m.local_identity,m.canonical_message_sha256,m.role,m.content_type,m.search_class,m.create_time,m.provider_order,m.text FROM messages m JOIN sessions s ON s.session_id=m.session_id WHERE '+ELIGIBLE+' ORDER BY m.session_id,m.ordinal,m.local_identity')
    captured = _build_plan(trusted.source['accepted_set_sha256'], rows)
assert captured.receipt() == trusted.receipt() and captured.keys == trusted.keys
ranked = sorted(captured.texts, key=lambda s: len(s.encode('utf-8')))
n = len(ranked)
texts = [ranked[(2*i+1)*n//128] for i in range(64)]
del captured, ranked
t = time.monotonic()
encoder = User2Encoder(Path('/app/model'))
load_s = time.monotonic() - t
plans = [plan_stream_document(encoder.tokenizer, s) for s in texts]
def run(threads):
    encoder.torch.set_num_threads(threads)
    list(encoder.encode_window_stream('synthetic warmup')[1])
    points, identities = [], []
    start = time.monotonic()
    for s in texts:
        spec = DocumentSpec.from_text(encoder.tokenizer, s)
        recipe, windows = encoder.encode_window_stream(s)
        p, identity = build_point(spec, windows, 'budget-probe', recipe=recipe)
        points.append(p)
        identities.append(identity)
    return time.monotonic()-start, points, identities
# Compare with the pinned two-thread path, repeat it after the intervention.
a, points, identities = run(2)
b, _, one = run(1)
c, _, repeat = run(2)
blob = _wire_json({'points': points}, 'QDRANT_BODY', MAX_QDRANT_BODY)
read = _wire_json({'status':'ok','result':points,'time':0.01}, 'QDRANT_BODY', MAX_QDRANT_BODY)
raw = b''.join(vector_blob(v) for p in points for v in p['vector'])
assert raw == gzip.decompress(gzip.compress(raw, mtime=0))
for p, i in zip(json.loads(blob)['points'], identities, strict=True):
    verify_matrix(p, i, 'budget-probe')
    reconstructed = {**p,'vector':[list(struct.unpack('<384f', vector_blob(v))) for v in p['vector']]}
    verify_matrix(reconstructed, i, 'budget-probe')
vectors = sum(len(p['vector']) for p in points)
vector_json = sum(len(_wire_json(v,'QDRANT_BODY',MAX_QDRANT_BODY)) for p in points for v in p['vector'])
print(json.dumps({'status':'PASS','documents':len(texts),'windows':vectors,'input_tokens':sum(len(w.input_ids) for p in plans for w in p),'model_load_s':round(load_s,4),'two_threads_s':round(a,4),'one_thread_s':round(b,4),'two_threads_repeat_s':round(c,4),'one_thread_matrix_mismatches':sum(x!=y for x,y in zip(identities,one,strict=True)),'two_thread_repeat_mismatches':sum(x!=y for x,y in zip(identities,repeat,strict=True)),'put_json_bytes':len(blob),'read_json_bytes':len(read),'vector_json_bytes':vector_json,'gzip_put_bytes':len(gzip.compress(blob,mtime=0)),'gzip_read_bytes':len(gzip.compress(read,mtime=0)),'float32_bytes':len(raw),'gzip_float32_bytes':len(gzip.compress(raw,mtime=0)),'json_and_binary_roundtrip_verified':True,'peak_rss_kib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss},sort_keys=True),flush=True)
