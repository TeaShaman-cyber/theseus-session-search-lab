"""Read explicit expected text hashes from an existing pinned Neon shard."""
import hashlib
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from .local_semantic import require
from .semantic_transport import _NoRedirect, _request_json, _wire_json
from .strict_json import StrictJsonError, loads_strict


def _sha(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _sql_endpoint(connection, *, role="session_search_serving", database="neondb"):
    require(isinstance(connection, str) and re.fullmatch(r"[!-~]{1,4096}", connection)
            is not None, "SOURCE_CONNECTION")
    try:
        parts = urlsplit(connection)
        host = parts.hostname or ""
        require(parts.scheme in ("postgres", "postgresql")
                and parts.username == role and bool(parts.password)
                and parts.port in (None, 5432) and parts.path == "/" + database
                and not parts.fragment
                and re.fullmatch(r"ep-[a-z0-9-]+(?:\.[a-z0-9-]+)+\.neon\.tech", host)
                is not None, "SOURCE_CONNECTION")
    except ValueError:
        raise ValueError("SOURCE_CONNECTION") from None
    return "https://api." + host.split(".", 1)[1] + "/sql"


def _sql_result(body):
    try:
        require(isinstance(body, dict) and len(body["results"]) == 1, "SOURCE_SQL_RESPONSE")
        result = body["results"][0]
        require(len(result["fields"]) == 1 and result["fields"][0]["name"] == "result"
                and len(result["rows"]) == 1 and len(result["rows"][0]) == 1
                and isinstance(result["rows"][0][0], str), "SOURCE_SQL_RESPONSE")
        return loads_strict(result["rows"][0][0])
    except (KeyError, IndexError, TypeError, StrictJsonError, ValueError):
        raise ValueError("SOURCE_SQL_RESPONSE") from None


class PinnedTextSource:
    """Common bounded readback validation for an explicitly pinned shard."""

    def __init__(self, *, shard_id, generation, provider):
        require(_sha(generation) and isinstance(shard_id, str) and shard_id
                and isinstance(provider, str) and provider, "SOURCE_PIN")
        self.pin = {"shard_id": shard_id, "generation_id": generation, "provider": provider}

    def _request(self, keys):
        raise NotImplementedError

    def _groups(self, result, keys):
        require(isinstance(result, dict) and result.get("status") == "OK"
                and all(result.get(k) == v for k, v in self.pin.items()), "SOURCE_PIN")
        counts, groups = result.get("counts"), result.get("groups")
        require(isinstance(counts, dict) and set(counts) == set(keys)
                and all(type(n) is int and n >= 0 for n in counts.values()), "SOURCE_COUNTS")
        require(all(counts[k] > 0 for k in keys), "SOURCE_MISSING")
        require(isinstance(groups, list) and 0 < len(groups) <= len(keys)
                and result.get("truncated") is (len(groups) < len(keys)), "SOURCE_TRUNCATED")
        found = {}
        total = 0
        for key, group in zip(keys[:len(groups)], groups, strict=True):
            require(isinstance(group, dict) and group.get("text_sha") == key
                    and isinstance(group.get("text"), str), "SOURCE_GROUP")
            text = group["text"]
            require(hashlib.sha256(text.encode("utf-8")).hexdigest() == key, "SOURCE_HASH")
            occurrences = group.get("occurrences")
            require(isinstance(occurrences, list) and len(occurrences) == counts[key]
                    and all(isinstance(row, dict) and all(row.get(k) == v for k, v in self.pin.items())
                            for row in occurrences), "SOURCE_OCCURRENCES")
            total += len(occurrences)
            require(total <= 256, "SOURCE_OCCURRENCES")
            found[key] = text
        return found

    def read(self, keys):
        require(isinstance(keys, (list, tuple)) and 1 <= len(keys) <= 50
                and all(_sha(k) for k in keys) and len(set(keys)) == len(keys), "SOURCE_ROSTER")
        remaining = list(keys)
        texts = {}
        while remaining:
            found = self._groups(self._request(remaining), remaining)
            texts.update(found)
            remaining = remaining[len(found):]
        return texts


class NeonTextSource(PinnedTextSource):
    """Read through the existing restricted Neon serving role and SQL function."""

    def __init__(self, connection, *, shard_id, generation, provider, opener=None):
        self.url = _sql_endpoint(connection)
        super().__init__(shard_id=shard_id, generation=generation, provider=provider)
        self._connection = connection
        self._opener = opener or build_opener(_NoRedirect())

    def _request(self, keys):
        body = {"queries": [{
            "query": "SELECT session_search.lookup_generation_texts_v1($1,$2::text[],$3) AS result",
            "params": [self.pin["generation_id"], "{" + ",".join(keys) + "}", "256"],
        }]}
        request = Request(self.url, data=_wire_json(body, "SOURCE_REQUEST", 4096),
                          headers={"Neon-Connection-String": self._connection,
                                   "Neon-Raw-Text-Output": "true", "Neon-Array-Mode": "true",
                                   "Neon-Batch-Read-Only": "true",
                                   "Content-Type": "application/json"}, method="POST")
        try:
            return _sql_result(_request_json(self._opener, request, 30, "SOURCE_HTTP"))
        except HTTPError as exc:
            raise RuntimeError(f"SOURCE_HTTP_{exc.code}") from None
        except (URLError, OSError, TimeoutError):
            raise RuntimeError("SOURCE_HTTP_TRANSPORT") from None
