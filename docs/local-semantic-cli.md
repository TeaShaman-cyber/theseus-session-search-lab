# Local semantic discovery (first CLI slice, #405)

This is an opt-in candidate-discovery path, not memory authority or a new
lexical default. The accepted artifacts/ledger and original projection remain
unchanged. No Neon changes, service, network inference or automatic download.
Use a quiescent, already accepted SQLite snapshot; the sidecar binds the exact
SQLite file bytes, not live-source freshness or full accepted-ledger verification.

## Setup

In a private directory outside the corpus and Git checkout, create an isolated
Python 3.12 environment. Install `torch==2.8.0` from the official CPU wheel
index (`https://download.pytorch.org/whl/cpu`), then `transformers==4.57.1`,
`tokenizers==0.22.1` and `numpy==2.2.6`. Only the opt-in command needs these.
Retrieve the five model files from `deepvk/USER2-small`, immutable revision
`23f65b34cf7632032061f5cc66c14714e6d4cee4`: `model.safetensors`, `config.json`,
`tokenizer.json`, `tokenizer_config.json`, `special_tokens_map.json`.
The adapter verifies SHA256 for all five model files before loading, and
exact Torch, Transformers and tokenizers runtime versions; no remote code, CPU FP32, two threads,
query/document prefixes, max512 model tokens, attention-masked mean and L2,
384-dimensional float32 vectors. Hugging Face/Transformers offline flags
and local-files-only loading are used. This is not an OS network sandbox.

## Build and search

This initial implementation supports POSIX only (Windows privacy checks are
not yet implemented). The operator sets trusted paths in the environment; the
agent can choose only a simple index filename, not arbitrary filesystem paths.
The index parent must be private (mode0700),
and the index must not already exist. Never add private index files or CLI
search output to source control. Run from repository root with the venv Python:

```sh
export SESSION_SEARCH_LOCAL_CORPUS="$CORPUS"
export SESSION_SEARCH_LOCAL_MODEL="$MODEL"
export SESSION_SEARCH_LOCAL_INDEX_DIR="$INDEX_DIR"
python -m session_search.local_semantic --index pilot.sqlite3 build --max-texts 128
python -m session_search.local_semantic --index pilot.sqlite3 search 'Как проверить результаты тестирования?' --limit 5
```

Optional `build --session SESSION_ID` pins one session scope. Global build
indexes a deterministic row-ID prefix of at most `--max-texts` distinct
nonempty dialogue/evidence texts (1–2048); it does not claim uniform or
representative coverage. `PARTIAL` means more distinct texts exist in scope.
`COMPLETE_PROJECTION` means every eligible distinct text in this selected
projection scope was included, **not** that the live history is complete.
`evidence_status=UNADJUDICATED` always; a missing hit is not absence.

Each vector is stored once per exact text, with representative row ID and
content/vector digests. Search validates the source identity, recipe, complete
selected roster, vector lengths/digests/norms; it ranks by exact cosine and
reads every eligible occurrence of each selected exact text from the source
projection, preserving session/ordinal/message identity and session coverage.
The output includes private text and occurrence metadata, as ordinary CLI
search does. Only send it to an authorized consumer. Result limit is 1–20
text groups, not a byte or occurrence cap. Very repeated or long texts may
produce large responses. No hidden or trace content indexed by design.

Build writes a private temporary SQLite file, then publishes using atomic
no-clobber hard link in the same directory. Failures before publication leave
no final index. Existing index files are never overwritten. Source changes or
unquiescent WAL/journal reject the index; rebuild to a new explicit path.
Source file digest checked before/after each operation; this is intentionally
conservative and currently expensive for large snapshots. No cross-generation incremental
backfill, window embedding, hybrid routing, ANN, automatic activation, or
full corpus qualification in this first slice. The existing lexical command
is independent and unchanged.

## Extend a verified checkpoint (#409)

```sh
python -m session_search.local_semantic --index pilot-256.sqlite3 build --max-texts 256 --resume-from pilot.sqlite3
```

A previous `PARTIAL` index in the same configured directory can seed a new,
strictly larger cap (up to 2048). Source digest, recipe, scope, coverage, text
roster and every stored vector must still match. Pass the same `--session`
when extending a scoped index. Completed scopes do not need extension.
The receipt reports `reused_texts`; only the new suffix is encoded. The
previous index remains untouched, and a failed extension publishes no new
index. This is checkpoint-to-checkpoint continuation, not a journal of an
interrupted batch: work since the last published checkpoint may be lost.
Do not reuse checkpoints across source refreshes. The bounded cap remains
until the separate scale/streaming work is qualified.

## Full-window encoding prerequisite (#479)

The local pinned `User2Encoder.encode_windows(texts)` is a separate internal
opt-in document representation, not an accepted index or serving mode.
`WINDOW_RECIPE` explicitly identifies full windows with overlap32. The
original single-vector recipe, query/document `encode`, sidecar, HTTP service
and Qdrant generation remain unchanged. Never reuse single-vector index
identity for this representation. Query vectors remain the original recipe.

Tokenize the whole prefixed source without truncation. Each window contains
CLS, the five original document prefix tokens, up to 505 original body tokens
and SEP (512 total); stride473, overlap32, stop at the first window covering
the final body token. Return ordered per-document lists of start/end exclusive
body-token intervals and canonical 384-dimensional FP32 vectors, with the
window recipe identity. No fragment decoding/retokenization, no averaging
across windows. A later exact grouped ranker must take the maximum score per
source text before selecting candidate groups, preserving all occurrences.

Admission bounds are 1–8 documents, at most 1 MiB UTF8 input, 64 windows per
document and 128 total windows per call. Reject the entire request before
inference if any bound fails; do not silently omit long sources. Inference
batches contain at most eight windows; these are work bounds, not a hard RSS
limit. Experiment 064 checks real offline model/tokenizer parity against the
052–054 representation, independent single-window pooling and scalar grouped
scores, without claiming improved retrieval quality. Production index and
cursor integration, generation identity, scale and independent natural
relevance evaluation remain separate steps under #390.

## Long-document stream (#484)

The retained projection census (#390) found one text requiring 170 windows.
`User2Encoder.encode_window_stream(text)` admits a single source up to 1 MiB
UTF8 and 256 windows before inference; returns the same WINDOW_RECIPE and an
iterator over ordered interval/vector records. It uses the same whole-source
tokenizer and 512/32 window rule, with <=8 windows per inference batch. Token
planning still materializes the bounded full token stream and interval plan;
only vector inference/output is streamed. This is not unbounded streaming
or a hard RSS guarantee. The previous `encode_windows` 64/document and
128/request limits remain intact. No recipe change or truncation.

The local windows sidecar consumes the iterator into its private temporary
SQLite database, validates each expected interval and vector, and publishes
only after the complete roster and source witness check. Late failure or
missing terminal window aborts publication. Search verifies the same expanded
interval roster without document inference. The existing 128-text/2048-window
index pilot limits remain unchanged. No Qdrant or serving activation.
Experiment 066 exercises 170 synthetic windows with real offline USER2,
checks all token intervals and seven sampled independent vectors.

## Opt-in local full-window sidecar (#481)

Use a new private index filename and select the representation explicitly:

```sh
python -m session_search.local_semantic --index windows.sqlite3 --representation windows build --max-texts 128
python -m session_search.local_semantic --index windows.sqlite3 --representation windows search 'synthetic query' --limit 5
```

The existing `head` representation remains the default. Windows use a separate
SQLite format and recipe, with no cross-recipe reuse or resume. This first
slice is capped at 128 distinct texts and 2048 windows per index, using the
existing deterministic source roster (optionally `--session`). An over-budget
or unencodable document rejects the entire build, not a silently incomplete
window roster. No partial index is published. Store one vector per interval,
with source text identity, expected body-token length and vector digest; no
source message bodies are copied. Source byte identity and private path rules
are the same as the head sidecar. Search retokenizes the selected roster to
validate all expected intervals, including the final window, without encoding
documents again. Exact max cosine per distinct source text precedes top-K;
ties use representative row ID, then earliest winning window within a text.
Read every eligible occurrence using the existing source group readback.
`winning_window` is a half-open body-token interval, not a character offset or
an independently adjudicated evidence span. Long sources may have a statistical
advantage under max aggregation; ranking quality remains a separate question.
Coverage labels retain their existing projection-scope meaning. The local
sidecar does not establish accepted-ledger or provider freshness. No Qdrant,
operator cursor, production serving or default changes in this slice.

## MaxSim matrix contract prerequisite (#498)

The pure `maxsim_matrix` module binds a complete source token count and source
SHA256 (`DocumentSpec.from_text` uses the pinned tokenizer) to a single native
multivector point with an independent WINDOW_RECIPE UUID namespace. The ordered
matrix digest hashes fixed-width canonical FP32 vector bytes; intervals are
reconstructed from the shared 512/32 token planner and expected token count.
`build_point` checks the explicit encoder recipe and accepts exactly the complete
encoder stream, bounded at 256 windows, and returns a point plus an independent `MatrixIdentity` for future
verification. It performs no provider operations. Generation membership is
not part of immutable matrix identity. `verify_membership` compares every
metadata record against a trusted expected identity map (not provider counts
or provider self-reported digests alone). This proves metadata roster parity,
not all vector contents. `verify_matrix` checks all ordered staged FP32 bytes
against the expected digest without a query. `verify_hit` reads one selected complete matrix,
checks its digest and recomputes the singleton query maximum with earliest
window tie resolution; scores may be negative. Score tolerance 1e-5 matches
the previous adapter's numerical checks, not a proof of global rank order.

This is an offline prerequisite only. No transport, collection management,
READY publication, production query, or existing recipe migration is added.
A future operator must preserve trusted matrix identities independently of
provider metadata, verify staged matrices, and bound readback batches. A
matching metadata roster alone cannot establish READY. Full-scale native
qualification remains separate (#486); the local head/windows CLI is unchanged.

## Verification

`python3 -m unittest tests.test_local_semantic` uses synthetic accepted
artifacts and a deterministic fake encoder for storage/scope/failure behavior;
real model smoke is private on exe.dev. A bounded global smoke on recovered
#397 projection (838 sessions) indexed 128 texts in 35.07s, peak618888 KiB;
search returned5 groups/29 occurrences, independent readback matched the
source, source receipt unchanged. Combined occurrence readback retained exact
output parity and took11.32s (previous12.15s). These timings include model
loading and source hashing, not only cosine ranking. Private inputs/vectors
not published. No semantic quality inference from this smoke. Further work:
resumable broader coverage and cheaper generation binding, then matched
hybrid/real-query evaluation.
