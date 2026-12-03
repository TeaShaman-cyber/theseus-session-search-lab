"""Stage accepted text batches without recomputing cached content vectors."""
import hashlib

from .embedding_service import MAX_BATCH as ENCODE_BATCH, MAX_BYTES, checked_batch
from .local_semantic import RECIPE, require
from .qdrant_index import MAX_BATCH as INDEX_BATCH, checked_generation


def _content_roster(texts):
    require(isinstance(texts, (list, tuple)) and 1 <= len(texts) <= INDEX_BATCH, 'TEXT_BATCH')
    roster: dict[str, tuple[str, int]] = {}
    for text in texts:
        require(isinstance(text, str) and text.strip() and len(text) <= MAX_BYTES, 'BATCH_TEXT')
        raw = text.encode('utf-8')
        require(len(raw) <= MAX_BYTES, 'BATCH_BYTES')
        key = hashlib.sha256(raw).hexdigest()
        require(key not in roster or roster[key][0] == text, 'CONTENT_COLLISION')
        roster[key] = (text, len(raw))
    return roster


def _encode_batches(roster, missing):
    keys: list[str] = []
    texts: list[str] = []
    size = 0
    for key in missing:
        text, length = roster[key]
        if len(keys) == ENCODE_BATCH or size + length > MAX_BYTES:
            yield keys, texts
            keys, texts, size = [], [], 0
        keys.append(key)
        texts.append(text)
        size += length
    if keys:
        yield keys, texts


def _store_missing(index, execute, roster, missing, traceparent):
    for keys, texts in _encode_batches(roster, missing):
        request = {'recipe': RECIPE, 'kind': 'document', 'texts': texts}
        checked_batch(request)
        response = execute(request, traceparent=traceparent)
        require(isinstance(response, dict) and set(response) == {'recipe', 'vectors'}, 'ENCODER_RESPONSE')
        require(response['recipe'] == RECIPE, 'RECIPE_MISMATCH')
        vectors = response['vectors']
        require(isinstance(vectors, list) and len(vectors) == len(keys), 'VECTOR_ROSTER')
        # The index validates every vector before attempting a write, and reads back.
        index.store(dict(zip(keys, vectors, strict=True)), traceparent=traceparent)


def stage_batch(index, execute, texts, generation, *, traceparent=None):
    """Stage at most 128 accepted occurrences under an externally serialized writer.

    This is not a generation readiness or source acceptance decision. Previously
    written vectors remain reusable after failure; reconcile ambiguous writes
    and incomplete membership attachment before replay. No source text is
    written to the vector index.
    """
    generation = checked_generation(generation)
    roster = _content_roster(texts)
    keys = list(roster)
    cached = index.fetch(keys, traceparent=traceparent)
    missing = [key for key in keys if key not in cached]
    _store_missing(index, execute, roster, missing, traceparent)
    index.attach(keys, generation, traceparent=traceparent)
    return {'status': 'STAGED_BATCH', 'occurrences': len(texts), 'distinct': len(keys),
            'encoded': len(missing), 'reused': len(cached)}
