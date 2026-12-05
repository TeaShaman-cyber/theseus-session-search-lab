"""Read explicit expected text hashes from an existing pinned Neon shard."""
import hashlib
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from .local_semantic import require
from .semantic_transport import _NoRedirect, _endpoint, _request_json, _wire_json


def _sha(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


class NeonTextSource:
    """Return original text only; generation and roster authority stay with caller."""

    def __init__(self, url, token, *, shard_id, generation, provider, opener=None):
        self.url = _endpoint(url, "/text-lookup", "SOURCE_URL")
        require(isinstance(token, str) and re.fullmatch(r"[!-~]{1,512}", token)
                is not None, "SOURCE_TOKEN")
        require(_sha(generation) and isinstance(shard_id, str) and shard_id
                and isinstance(provider, str) and provider, "SOURCE_PIN")
        self._token = token
        self.pin = {"shard_id": shard_id, "generation_id": generation, "provider": provider}
        self._opener = opener or build_opener(_NoRedirect())

    def _request(self, keys):
        body = {"generation_id": self.pin["generation_id"], "text_hashes": keys, "limit": 256}
        request = Request(self.url, data=_wire_json(body, "SOURCE_REQUEST", 4096),
                          headers={"Authorization": "Bearer " + self._token,
                                   "Content-Type": "application/json"}, method="POST")
        try:
            return _request_json(self._opener, request, 30, "SOURCE_HTTP")
        except HTTPError as exc:
            raise RuntimeError(f"SOURCE_HTTP_{exc.code}") from None
        except (URLError, OSError, TimeoutError):
            raise RuntimeError("SOURCE_HTTP_TRANSPORT") from None

    def _groups(self, result, keys):
        require(isinstance(result, dict) and result.get("status") == "OK"
                and result.get("generation_binding") == "router_pinned_v1"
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
