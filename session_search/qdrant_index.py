"""Exact Qdrant derived index; collection transport and publication are caller-owned."""
from contextlib import contextmanager
import hashlib
import math
import re
import struct
import time
import uuid
from typing import TypedDict

from opentelemetry import trace
from .embedding_service import parent_context
from .local_semantic import RECIPE, require, vector_blob

MAX_BATCH = 128
MAX_GENERATIONS = 64
MAX_SEARCH_CANDIDATES = 50
SAFE_TRANSPORT_ERROR = re.compile(r'QDRANT_HTTP_(?:[1-5][0-9]{2}|TRANSPORT|RESPONSE|RESPONSE_LIMIT)')


def checked_key(key):
    require(isinstance(key, str) and re.fullmatch(r'[0-9a-f]{64}', key), 'CONTENT_KEY')
    return key


def point_id(key):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, RECIPE + '\0' + checked_key(key)))


def checked_generation(value):
    require(isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', value), 'GENERATION_INVALID')
    return value


def checked_keys(keys):
    require(isinstance(keys, (list, tuple)) and 1 <= len(keys) <= MAX_BATCH, 'KEY_BATCH')
    checked = [checked_key(key) for key in keys]
    require(len(set(checked)) == len(checked), 'KEY_DUPLICATE')
    return checked


def canonical(values):
    require(isinstance(values, (tuple, list)) and all(type(x) in (float, int) for x in values), 'VECTOR_TYPE')
    return list(struct.unpack('<384f', vector_blob(values)))


def vector_sha(values):
    return hashlib.sha256(vector_blob(values)).hexdigest()


def record(row):
    require(isinstance(row, dict) and isinstance(row.get('payload'), dict), 'POINT_SCHEMA')
    p = row['payload']
    require(set(p) == {'recipe','text_sha','vector_sha','generations'}, 'PAYLOAD_SCHEMA')
    require(p['recipe'] == RECIPE, 'RECIPE_MISMATCH')
    key = checked_key(p['text_sha'])
    require(row.get('id') == point_id(key), 'POINT_ID')
    generations = p['generations']
    require(isinstance(generations, list) and len(generations) <= MAX_GENERATIONS, 'GENERATION_ROSTER')
    require(len(set(map(checked_generation, generations))) == len(generations), 'GENERATION_ROSTER')
    vector = canonical(row.get('vector'))
    require(p['vector_sha'] == vector_sha(vector), 'VECTOR_DIGEST')
    return key, vector, generations


def membership_record(row, generation):
    require(isinstance(row, dict) and isinstance(row.get('payload'), dict), 'POINT_SCHEMA')
    p = row['payload']
    require(set(p) == {'recipe','text_sha','vector_sha','generations'}, 'PAYLOAD_SCHEMA')
    require(p['recipe'] == RECIPE, 'RECIPE_MISMATCH')
    key = checked_key(p['text_sha'])
    checked_key(p['vector_sha'])
    require(row.get('id') == point_id(key), 'POINT_ID')
    generations = p['generations']
    require(isinstance(generations, list) and len(generations) <= MAX_GENERATIONS, 'GENERATION_ROSTER')
    require(len(set(map(checked_generation, generations))) == len(generations), 'GENERATION_ROSTER')
    require(generation in generations, 'GENERATION_MISMATCH')
    return key


def checked_offset(value):
    require(isinstance(value, str), 'SCROLL_OFFSET')
    try:
        observed = str(uuid.UUID(value))
    except (ValueError, AttributeError):
        raise ValueError('SCROLL_OFFSET') from None
    require(observed == value, 'SCROLL_OFFSET')
    return value


class _SearchHit(TypedDict):
    text_sha: str
    score: int | float


class QdrantClient:
    """Shared bounded collection transport and aggregate telemetry."""
    def __init__(self, transport, tracer, meter):
        self.transport = transport
        self.tracer = tracer
        self.operations = meter.create_counter('session_search_qdrant_operations', unit='1')
        self.duration = meter.create_histogram('session_search_qdrant_duration', unit='s')

    @contextmanager
    def _observe(self, operation, traceparent=None):
        start = time.monotonic()
        status = 'ERROR'
        with self.tracer.start_as_current_span('session_search.qdrant.' + operation,
                context=parent_context(traceparent), kind=trace.SpanKind.CLIENT,
                record_exception=False, set_status_on_exception=False) as span:
            try:
                yield
                status = 'OK'
            finally:
                attrs = {'operation':operation, 'result_status':status, 'provider':'qdrant'}
                span.set_attributes({'session_search.qdrant.operation':operation,
                                     'session_search.result_status':status,
                                     'session_search.provider':'qdrant'})
                span.set_status(trace.StatusCode.OK if status == 'OK' else trace.StatusCode.ERROR)
                self.operations.add(1, attrs)
                self.duration.record(time.monotonic()-start, attrs)

    def _call(self, method, path, body):
        try:
            return self.transport(method, path, body)
        except RuntimeError as exc:
            code = str(exc)
            if SAFE_TRANSPORT_ERROR.fullmatch(code):
                raise RuntimeError(code) from None
            raise RuntimeError('QDRANT_TRANSPORT') from None
        except Exception:
            raise RuntimeError('QDRANT_TRANSPORT') from None

    def _completed(self, method, path, body):
        result = self._call(method,path,body)
        require(isinstance(result,dict) and result.get('status')=='completed', 'WRITE_NOT_COMPLETED')


class QdrantIndex(QdrantClient):
    """Single-vector staging adapter, no collection lifecycle or activation."""

    def _check_collection(self):
        # Only the existing single-replica topology is qualified. The operator
        # must not reconfigure or replace this collection during staging.
        info = self._call('GET', '', None)
        try:
            params = info['config']['params']
            vectors = params['vectors']
            valid = (params['replication_factor'] == 1 and
                     params['write_consistency_factor'] == 1 and
                     vectors['size'] == 384 and vectors['distance'] == 'Dot' and
                     vectors.get('datatype', 'float32') in (None, 'float32') and
                     vectors.get('multivector_config') is None and
                     info['payload_schema']['generations']['data_type'] == 'keyword')
        except (KeyError, TypeError, AttributeError):
            valid = False
        require(valid, 'COLLECTION_CONFIG')

    def _read(self, keys):
        rows = self._call('POST','/points?consistency=all',{'ids':[point_id(k) for k in keys], 'with_vector':True,'with_payload':True})
        require(isinstance(rows,list) and len(rows)<=len(keys), 'POINT_ROSTER')
        found = {}
        for row in rows:
            key, vector, generations = record(row)
            require(key in keys and key not in found, 'POINT_ROSTER')
            found[key] = (vector, generations)
        return found

    def fetch(self, keys, *, traceparent=None):
        with self._observe('fetch', traceparent):
            keys = checked_keys(keys)
            self._check_collection()
            return {k:v for k,(v,_) in self._read(keys).items()}

    def store(self, vectors, *, traceparent=None):
        with self._observe('store', traceparent):
            require(isinstance(vectors,dict), 'VECTOR_BATCH')
            keys = checked_keys(list(vectors))
            wanted = {k:canonical(v) for k,v in vectors.items()}
            self._check_collection()
            old = self._read(keys)
            for k,(v,_) in old.items():
                require(vector_blob(v)==vector_blob(wanted[k]), 'VECTOR_CONFLICT')
            points = [{'id':point_id(k),'vector':wanted[k], 'payload':{'recipe':RECIPE,'text_sha':k,'vector_sha':vector_sha(wanted[k]),'generations':[]}} for k in keys if k not in old]
            if points:
                self._completed('PUT','/points?wait=true&ordering=strong',{'points':points})
                expected = {k:old.get(k,(wanted[k],[])) for k in keys}
                require(self._read(keys)==expected, 'STORE_READBACK')
            return {'inserted':len(points),'reused':len(old)}

    def attach(self, keys, generation, *, traceparent=None):
        with self._observe('attach', traceparent):
            keys = checked_keys(keys)
            generation = checked_generation(generation)
            self._check_collection()
            old = self._read(keys)
            require(set(old)==set(keys), 'MISSING_VECTOR')
            expected = {k:(v,sorted(set(gs+[generation]))) for k,(v,gs) in old.items()}
            groups: dict[tuple[str, ...], list[str]] = {}
            for k,(_,gs) in expected.items():
                require(len(gs)<=MAX_GENERATIONS, 'GENERATION_ROSTER')
                if gs != old[k][1]:
                    groups.setdefault(tuple(gs),[]).append(point_id(k))
            for generation_group, ids in groups.items():
                self._completed('POST','/points/payload?wait=true&ordering=strong',{'points':ids,'payload':{'generations':list(generation_group)}})
            require(self._read(keys)==expected, 'MEMBERSHIP_READBACK')

    def members(self, generation, *, traceparent=None):
        with self._observe('members', traceparent):
            generation = checked_generation(generation)
            self._check_collection()
            found = set()
            offset = None
            offsets = set()
            while True:
                body = {
                    'filter': {'must': [{'key': 'generations', 'match': {'value': generation}}]},
                    'limit': MAX_BATCH,
                    'with_payload': True,
                    'with_vector': False,
                }
                if offset is not None:
                    body['offset'] = offset
                result = self._call('POST', '/points/scroll?consistency=all', body)
                require(
                    isinstance(result, dict)
                    and set(result) == {'points', 'next_page_offset'}
                    and isinstance(result['points'], list)
                    and len(result['points']) <= MAX_BATCH,
                    'MEMBERSHIP_PAGE',
                )
                for row in result['points']:
                    key = membership_record(row, generation)
                    require(key not in found, 'MEMBERSHIP_DUPLICATE')
                    found.add(key)
                next_offset = result['next_page_offset']
                if next_offset is None:
                    break
                require(result['points'], 'SCROLL_OFFSET')
                next_offset = checked_offset(next_offset)
                require(next_offset not in offsets, 'SCROLL_OFFSET')
                offsets.add(next_offset)
                offset = next_offset
            return sorted(found)

    def search(self, vector, generation, *, limit=8, traceparent=None):
        with self._observe('search', traceparent):
            generation = checked_generation(generation)
            query = canonical(vector)
            require(type(limit) is int and 1<=limit<=MAX_SEARCH_CANDIDATES, 'RESULT_LIMIT_INVALID')
            self._check_collection()
            result = self._call('POST','/points/query?consistency=all',{'query':query,'filter':{'must':[{'key':'generations','match':{'value':generation}}]},'limit':limit,'params':{'exact':True,'quantization':{'ignore':True}},'with_payload':True,'with_vector':True})
            require(isinstance(result,dict) and isinstance(result.get('points'),list) and len(result['points'])<=limit, 'RESULT_ROSTER')
            hits: list[_SearchHit] = []
            seen = set()
            for row in result['points']:
                key,v,gs = record(row)
                require(key not in seen, 'RESULT_ROSTER')
                require(generation in gs, 'GENERATION_MISMATCH')
                score = row.get('score')
                expected = math.fsum(a*b for a,b in zip(query,v,strict=True))
                require(type(score) in (int,float) and math.isfinite(score) and abs(score-expected)<=1e-5, 'SCORE_MISMATCH')
                require(not hits or score<=hits[-1]['score'], 'RESULT_ORDER')
                seen.add(key)
                hits.append({'text_sha':key,'score':score})
            return {'generation':generation,'evidence_status':'UNADJUDICATED','candidates':hits}
