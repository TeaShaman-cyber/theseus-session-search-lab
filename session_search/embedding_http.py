"""Bounded WSGI boundary for USER2; deployment and TLS are operator-owned."""
import hmac
import json
import re
import struct
from http import HTTPStatus
from email.message import Message

from .embedding_service import MAX_BYTES, checked_embedding_request, checked_window_response
from .user2_windows import WINDOW_RECIPE
from .local_semantic import RECIPE, vector_blob, require

# JSON escapes can expand one UTF-8 byte into six wire bytes.
MAX_BODY = 6 * MAX_BYTES + 4096
ROUTE = '/v1/embeddings'


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, 'DUPLICATE_KEY')
        result[key] = value
    return result


def _invalid_constant(_):
    raise ValueError('JSON_CONSTANT')


def _decode(raw):
    return json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_object,
                      parse_constant=_invalid_constant)


def _response(start_response, status, payload):
    body = json.dumps(payload, allow_nan=False, separators=(',', ':')).encode('utf-8')
    headers = [
        ('Content-Type', 'application/json'), ('Content-Length', str(len(body))),
        ('Cache-Control', 'no-store'),
    ]
    if status == 401:
        headers.append(('WWW-Authenticate', 'Bearer'))
    if status == 405:
        headers.append(('Allow', 'POST'))
    start_response(f'{status} {HTTPStatus(status).phrase}', headers)
    return [body]


def _bounded_body(environ, max_bytes):
    length = environ.get('CONTENT_LENGTH', '')
    require(isinstance(length, str) and re.fullmatch(r'[0-9]{1,10}', length), 'CONTENT_LENGTH')
    size = int(length)
    if size > max_bytes:
        raise OverflowError('BODY_LIMIT')
    raw = environ['wsgi.input'].read(size)
    require(len(raw) == size, 'TRUNCATED_BODY')
    return _decode(raw)


def _body(environ):
    payload = _bounded_body(environ, MAX_BODY)
    checked_embedding_request(payload)
    return payload


def _checked_response(result, count):
    require(isinstance(result, dict) and set(result) == {'recipe', 'vectors'}, 'ENCODER_RESPONSE')
    require(result['recipe'] == RECIPE, 'RECIPE_MISMATCH')
    vectors = result['vectors']
    require(isinstance(vectors, list) and len(vectors) == count, 'VECTOR_ROSTER')
    return {'recipe': RECIPE, 'vectors': [list(struct.unpack('<384f', vector_blob(v))) for v in vectors]}


def _authorized(auth, credential):
    if not isinstance(auth, str) or len(auth) > 512:
        return False
    match = re.fullmatch(r'(?i:Bearer) +([!-~]+)', auth)
    return match is not None and hmac.compare_digest(match.group(1).encode('ascii'), credential)


def _json_media_type(value):
    if not isinstance(value, str) or len(value) > 256 or '\r' in value or '\n' in value:
        return False
    message = Message()
    message['Content-Type'] = value
    return (message.get_content_type() == 'application/json' and
            message.get_content_charset('utf-8') == 'utf-8')


class EmbeddingApplication:
    """One fixed route; credential is supplied by the deployment, never by requests."""
    def __init__(self, execute, credential):
        require(isinstance(credential, str) and re.fullmatch(r'[!-~]{32,256}', credential), 'CREDENTIAL_CONFIG')
        self.execute = execute
        self._credential = credential.encode('ascii')

    def __call__(self, environ, start_response):
        status, payload = self._dispatch(environ)
        return _response(start_response, status, payload)

    def _dispatch(self, environ):
        auth = environ.get('HTTP_AUTHORIZATION', '')
        if not _authorized(auth, self._credential):
            return 401, {'error': 'UNAUTHORIZED'}
        if environ.get('PATH_INFO') != ROUTE:
            return 404, {'error': 'NOT_FOUND'}
        if environ.get('REQUEST_METHOD') != 'POST':
            return 405, {'error': 'METHOD_NOT_ALLOWED'}
        if environ.get('QUERY_STRING') or environ.get('HTTP_TRANSFER_ENCODING'):
            return 400, {'error': 'INVALID_REQUEST'}
        if not _json_media_type(environ.get('CONTENT_TYPE')):
            return 415, {'error': 'UNSUPPORTED_MEDIA_TYPE'}
        try:
            payload = _body(environ)
        except OverflowError:
            return 413, {'error': 'BODY_LIMIT'}
        except (ValueError, KeyError, RecursionError, OSError):
            return 400, {'error': 'INVALID_REQUEST'}
        try:
            result = self.execute(payload, traceparent=environ.get('HTTP_TRACEPARENT'))
            if payload['recipe'] == WINDOW_RECIPE:
                return 200, checked_window_response(result)
            return 200, _checked_response(result, len(payload['texts']))
        except Exception:
            return 500, {'error': 'EMBEDDING_FAILED'}
