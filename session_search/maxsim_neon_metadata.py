"""Private immutable record transport over the existing Neon SQL/HTTPS route."""

import hashlib
import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from .local_semantic import require
from .maxsim_manifest import MAX_BYTES, MAX_DOCUMENTS
from .neon_text_source import _sql_endpoint, _sql_result
from .qdrant_index import checked_key
from .semantic_transport import _NoRedirect, _request_json, _wire_json
from .strict_json import loads_strict

NAME = re.compile(r"(?:maxsim-(?:plan|encoded|ready)-[0-9a-f]{64}|maxsim-stage-[0-9a-f]{64}-[0-9]{1,6})[.]json")
TOKEN = re.compile(r"[0-9a-f]{32}")
CHUNK = 500_000
MAX_CHECKPOINT_BYTES = 32768
PAGE = 16
MAX_REQUEST_BYTES = 48 * 1024 * 1024
TABLE = "semantic_refresh.records_v1"


def canonical_body(doc):
    require(isinstance(doc, dict), "CLOUD_METADATA_SCHEMA")
    body = json.dumps(doc, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)
    require(2 <= len(body) <= MAX_BYTES, "CLOUD_METADATA_SIZE")
    return body


def _name(name):
    require(isinstance(name, str) and NAME.fullmatch(name) is not None, "CLOUD_METADATA_NAME")
    return name


def _decode(body, digest):
    require(isinstance(body, str) and body.isascii() and 2 <= len(body) <= MAX_BYTES
            and hashlib.sha256(body.encode("ascii")).hexdigest() == digest,
            "CLOUD_METADATA_DIGEST")
    doc = loads_strict(body)
    require(canonical_body(doc) == body, "CLOUD_METADATA_SCHEMA")
    return doc


def _token(token):
    require(isinstance(token, str) and TOKEN.fullmatch(token) is not None, "CLOUD_WRITER_TOKEN")
    return token


class NeonMetadata:
    def __init__(self, connection, database, *, opener=None):
        require(isinstance(database, str) and re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_-]{0,62}", database)
                is not None, "CLOUD_METADATA_DATABASE")
        self.url = _sql_endpoint(connection, role="session_search_semantic_worker", database=database)
        self._connection = connection
        self._opener = opener or build_opener(_NoRedirect())

    def _query(self, query, params, *, read_only):
        headers = {
            "Neon-Connection-String": self._connection,
            "Neon-Raw-Text-Output": "true", "Neon-Array-Mode": "true",
            "Content-Type": "application/json",
            "Neon-Batch-Read-Only": "true" if read_only else "false",
        }
        request = Request(self.url, method="POST", headers=headers, data=_wire_json(
            {"queries": [{"query": query, "params": params}]},
            "CLOUD_METADATA_REQUEST", MAX_REQUEST_BYTES,
        ))
        try:
            return _sql_result(_request_json(self._opener, request, 60, "CLOUD_METADATA_HTTP"))
        except HTTPError as exc:
            raise RuntimeError(f"CLOUD_METADATA_HTTP_{exc.code}") from None
        except (URLError, OSError, TimeoutError):
            raise RuntimeError("CLOUD_METADATA_TRANSPORT") from None

    def _boolean(self, function, params):
        # Function identifiers are fixed by the three methods below, never caller input.
        args = ",".join(f"${i+1}" for i in range(len(params)))
        result = self._query(f"SELECT to_jsonb(semantic_refresh.{function}({args})) AS result",
                             params, read_only=False)
        require(type(result) is bool, "CLOUD_METADATA_RESPONSE")
        return result

    def claim(self, generation, token):
        return self._boolean("claim_v1", [checked_key(generation), _token(token)])

    def release(self, token):
        return self._boolean("release_v1", [_token(token)])

    def append(self, token, name, doc):
        name = _name(name)
        body = canonical_body(doc)
        require(name.startswith(("maxsim-stage-", "maxsim-encoded-")), "CLOUD_METADATA_OUTPUT")
        require(not name.startswith("maxsim-stage-") or len(body) <= MAX_CHECKPOINT_BYTES,
                "CLOUD_METADATA_SIZE")
        require(self._boolean("append_v1", [_token(token), name, body]), "CLOUD_METADATA_CONFLICT")

    def read(self, name):
        name = _name(name)
        chunks = []
        size = digest = None
        offset = 1
        while True:
            result = self._query(
                f"SELECT COALESCE((SELECT jsonb_build_object('size',octet_length(body),"
                f"'digest',body_sha256,'chunk',substring(body from $2::integer for {CHUNK})) "
                f"FROM {TABLE} WHERE name=$1),'null'::jsonb) AS result",
                [name, str(offset)], read_only=True,
            )
            if result is None and offset == 1:
                return None
            require(isinstance(result, dict) and set(result) == {"size", "digest", "chunk"}
                    and type(result["size"]) is int and 2 <= result["size"] <= MAX_BYTES,
                    "CLOUD_METADATA_RESPONSE")
            if size is None:
                size, digest = result["size"], checked_key(result["digest"])
            require((result["size"], result["digest"]) == (size, digest), "CLOUD_METADATA_CHANGED")
            chunk = result["chunk"]
            require(isinstance(chunk, str) and chunk.isascii()
                    and len(chunk) == min(CHUNK, size-offset+1), "CLOUD_METADATA_CHUNK")
            chunks.append(chunk)
            offset += len(chunk)
            if offset > size:
                return _decode("".join(chunks), digest)

    def checkpoints(self, generation):
        prefix = f"maxsim-stage-{checked_key(generation)}-"
        records: dict[str, dict] = {}
        after = ""
        while True:
            page = self._query(
                f"SELECT COALESCE(jsonb_agg(jsonb_build_object('name',name,'body',body,"
                f"'digest',body_sha256) ORDER BY name COLLATE \"C\"),'[]'::jsonb) AS result "
                f"FROM (SELECT name,body,body_sha256 FROM {TABLE} WHERE name LIKE $1 "
                f"AND name COLLATE \"C\" > $2 ORDER BY name COLLATE \"C\" LIMIT {PAGE}) AS page",
                [prefix + "%", after], read_only=True,
            )
            require(isinstance(page, list) and len(page) <= PAGE, "CLOUD_METADATA_PAGE")
            for row in page:
                require(isinstance(row, dict) and set(row) == {"name", "body", "digest"},
                        "CLOUD_METADATA_RESPONSE")
                name = _name(row["name"])
                require(name.startswith(prefix) and name > after and name not in records
                        and isinstance(row["body"], str) and len(row["body"]) <= MAX_CHECKPOINT_BYTES
                        and len(records) < (MAX_DOCUMENTS + 63) // 64, "CLOUD_CHECKPOINT_ROSTER")
                records[name] = _decode(row["body"], checked_key(row["digest"]))
                after = name
            if len(page) < PAGE:
                return records
