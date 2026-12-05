"""Verify one accepted semantic generation around reusable content vectors."""
from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import sqlite3

from .accepted_membership import CURRENTNESS
from .artifact_overlap import set_digest
from .corpus_store import (
    CorpusMutationLock,
    CorpusPaths,
    accepted_entry_digest,
    read_accepted_ledger,
    verify_projection_consistency,
)
from .embedding_service import MAX_BYTES
from .local_semantic import RECIPE, require, source_identity
from .qdrant_index import MAX_BATCH
from .semantic_batch import stage_batch
from .shard_allocation import ADAPTER_PROVIDERS, load_session_rows


SCHEMA = 'theseus.session-search-semantic-generation.v1'
ELIGIBLE = "m.search_class IN ('dialogue','evidence') AND length(CAST(m.text AS BLOB))>0"


def _stable_bytes(value):
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False
    ).encode('utf-8')


def _digest(value):
    return hashlib.sha256(_stable_bytes(value)).hexdigest()


@dataclass(frozen=True)
class GenerationPlan:
    generation: str
    accepted_set_sha256: str
    occurrence_sha256: str
    content_sha256: str
    occurrences: int
    keys: tuple[str, ...]
    texts: tuple[str, ...]

    def receipt(self):
        return {
            'schema': SCHEMA,
            'status': 'CAPTURED',
            'recipe': RECIPE,
            'generation': self.generation,
            'accepted_set_sha256': self.accepted_set_sha256,
            'occurrence_sha256': self.occurrence_sha256,
            'content_sha256': self.content_sha256,
            'occurrences': self.occurrences,
            'distinct': len(self.keys),
            'verification_level': 'projection_consistency',
            'currentness': CURRENTNESS,
        }


def _readonly(path):
    uri = Path(path).resolve().as_uri() + '?mode=ro'
    db = sqlite3.connect(uri, uri=True)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA query_only=ON')
    return db


def _build_plan(accepted_set_sha256, rows):
    content: dict[str, str] = {}
    occurrence = hashlib.sha256()
    count = 0
    for row in rows:
        text = row['text']
        require(isinstance(text, str), 'SEMANTIC_TEXT')
        if not text.strip():
            continue
        require(len(text) <= MAX_BYTES, 'SEMANTIC_TEXT')
        raw = text.encode('utf-8')
        require(len(raw) <= MAX_BYTES, 'SEMANTIC_TEXT')
        key = hashlib.sha256(raw).hexdigest()
        require(key not in content or content[key] == text, 'CONTENT_COLLISION')
        content[key] = text
        identity = [
            row['session_id'],
            row['session_title'],
            row['session_coverage'],
            row['session_coverage_reason'],
            row['ordinal'],
            row['message_id'],
            row['local_identity'],
            row['canonical_message_sha256'],
            row['role'],
            row['content_type'],
            row['search_class'],
            row['create_time'],
            row['provider_order'],
            key,
        ]
        occurrence.update(_stable_bytes(identity))
        occurrence.update(b'\n')
        count += 1
    keys = tuple(sorted(content))
    texts = tuple(content[key] for key in keys)
    occurrence_sha256 = occurrence.hexdigest()
    content_sha256 = _digest(list(keys))
    generation = _digest({
        'schema': SCHEMA,
        'recipe': RECIPE,
        'accepted_set_sha256': accepted_set_sha256,
        'occurrence_sha256': occurrence_sha256,
        'content_sha256': content_sha256,
        'occurrences': count,
        'distinct': len(keys),
    })
    return GenerationPlan(
        generation=generation,
        accepted_set_sha256=accepted_set_sha256,
        occurrence_sha256=occurrence_sha256,
        content_sha256=content_sha256,
        occurrences=count,
        keys=keys,
        texts=texts,
    )


def _initialized_paths(corpus_root):
    paths = CorpusPaths.from_root(Path(corpus_root))
    if not paths.accepted_ledger.is_dir() or not paths.db.is_file():
        raise ValueError('CORPUS_NOT_INITIALIZED')
    return paths


def _capture_generation_locked(paths, *, provider=None):
    verification = verify_projection_consistency(paths.root)
    if verification.get('status') != 'PROJECTION_CONSISTENT':
        raise ValueError('PROJECTION_NOT_CONSISTENT')
    ledger = read_accepted_ledger(paths)
    accepted_set_sha256 = set_digest(ledger)
    with closing(_readonly(paths.db)) as db:
        rows = db.execute(
            'SELECT m.session_id,s.title AS session_title,s.coverage_state AS session_coverage,'
            's.coverage_reason AS session_coverage_reason,m.ordinal,m.message_id,m.local_identity,'
            'm.canonical_message_sha256,m.role,m.content_type,m.search_class,m.create_time,'
            'm.provider_order,m.text FROM messages m JOIN sessions s ON s.session_id=m.session_id '
            'WHERE ' + ELIGIBLE +
            ' ORDER BY m.session_id,m.ordinal,m.local_identity'
        )
        if provider is not None:
            require(provider in ADAPTER_PROVIDERS.values(), 'PROVIDER_SCOPE_INVALID')
            sessions = {r['session_id'] for r in load_session_rows(db) if r['provider'] == provider}
            require(bool(sessions), 'PROVIDER_SCOPE_EMPTY')
            rows = (row for row in rows if row['session_id'] in sessions)
        return _build_plan(accepted_set_sha256, rows)


def capture_generation(corpus_root):
    """Capture private staging texts plus a row-id-independent accepted identity."""
    paths = _initialized_paths(corpus_root)
    with CorpusMutationLock(paths, 'semantic-generation-capture'):
        return _capture_generation_locked(paths)


@contextmanager
def locked_generation(corpus_root, operation='semantic-generation-locked-capture'):
    """Yield one generation while retaining the corpus mutation lock."""
    paths = _initialized_paths(corpus_root)
    with CorpusMutationLock(paths, operation):
        yield _capture_generation_locked(paths)


def _optional_byte_witness(paths):
    """Ephemeral equality witness, only while the corpus mutation lock is held."""
    try:
        resolved = paths.db.resolve(strict=True)
        identity = source_identity(resolved)
        ledger = read_accepted_ledger(paths)
        require(paths.db.resolve(strict=True) == resolved, "SOURCE_CHANGED")
        return resolved, identity, tuple(sorted(
            (key, accepted_entry_digest(value)) for key, value in ledger.items()))
    except OSError:
        return None
    except ValueError as exc:
        if str(exc) not in ("SOURCE_NOT_QUIESCENT", "SOURCE_CHANGED"):
            raise
        return None


def capture_bound_generation(corpus_root, *, provider=None):
    """Fully verify once and bind an optional witness under the same lock."""
    paths = _initialized_paths(corpus_root)
    with CorpusMutationLock(paths, "semantic-generation-bound-capture"):
        before = _optional_byte_witness(paths)
        plan = _capture_generation_locked(paths, provider=provider)
        after = _optional_byte_witness(paths) if before is not None else None
        return plan, before if before == after else None


@contextmanager
def locked_recheck_generation(corpus_root, plan, witness, *, provider=None):
    """Hold the original cooperative writer boundary through evidence readback."""
    paths = _initialized_paths(corpus_root)
    with CorpusMutationLock(paths, "semantic-search-readback"):
        if witness is not None and _optional_byte_witness(paths) == witness:
            yield plan
        else:
            current = _capture_generation_locked(paths, provider=provider)
            require(current == plan, "SOURCE_CHANGED")
            yield current


def qualify_generation(corpus_root, index, execute, *, batch_size=MAX_BATCH, traceparent=None, expected_generation=None):
    """Stage and verify one whole projection generation under a single-writer caller."""
    require(type(batch_size) is int and 1 <= batch_size <= MAX_BATCH, 'BATCH_SIZE')
    before = capture_generation(corpus_root)
    require(expected_generation is None or before.generation == expected_generation, 'SOURCE_CHANGED')
    encoded = reused = batches = 0
    for start in range(0, len(before.texts), batch_size):
        result = stage_batch(
            index,
            execute,
            list(before.texts[start:start + batch_size]),
            before.generation,
            traceparent=traceparent,
        )
        encoded += result['encoded']
        reused += result['reused']
        batches += 1
    require(index.members(before.generation, traceparent=traceparent) == list(before.keys), 'MEMBERSHIP_MISMATCH')
    after = capture_generation(corpus_root)
    require(after == before, 'SOURCE_CHANGED')
    return {
        **before.receipt(),
        'status': 'READY',
        'encoded': encoded,
        'reused': reused,
        'batches': batches,
        'evidence_status': 'UNADJUDICATED',
    }
