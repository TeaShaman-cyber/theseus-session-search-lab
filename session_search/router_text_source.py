"""Client for a separately authorized logical index-source route."""
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from .local_semantic import require
from .neon_text_source import PinnedTextSource, _sha
from .semantic_transport import _NoRedirect, _request_json, _wire_json


class RouterTextSource(PinnedTextSource):
    def __init__(self, endpoint, token, *, plan_sha, shard_id, generation, provider, opener=None):
        super().__init__(shard_id=shard_id, generation=generation, provider=provider)
        require(_sha(plan_sha), "SOURCE_PLAN")
        require(isinstance(endpoint, str) and re.fullmatch(r"[!-~]{1,2048}", endpoint)
                is not None, "SOURCE_ENDPOINT")
        try:
            url = urlsplit(endpoint)
            require(url.scheme == "https" and bool(url.hostname)
                    and url.username is None and url.password is None
                    and url.port in (None, 443) and url.path == "/index-source"
                    and not url.query and not url.fragment, "SOURCE_ENDPOINT")
        except ValueError:
            raise ValueError("SOURCE_ENDPOINT") from None
        require(isinstance(token, str) and re.fullmatch(r"[!-~]{1,512}", token)
                is not None, "SOURCE_AUTH")
        self.url = endpoint
        self._plan_sha = plan_sha
        self._token = token
        self._opener = opener or build_opener(_NoRedirect())

    def _request(self, keys):
        body = {"plan_sha256": self._plan_sha, **self.pin, "text_hashes": list(keys)}
        request = Request(self.url, data=_wire_json(body, "SOURCE_REQUEST", 8192),
                          headers={"Authorization": "Bearer " + self._token,
                                   "Content-Type": "application/json"}, method="POST")
        try:
            result = _request_json(self._opener, request, 30, "SOURCE_HTTP")
        except HTTPError as exc:
            raise RuntimeError(f"SOURCE_HTTP_{exc.code}") from None
        except (URLError, OSError, TimeoutError):
            raise RuntimeError("SOURCE_HTTP_TRANSPORT") from None
        require(isinstance(result, dict) and result.get("plan_sha256") == self._plan_sha,
                "SOURCE_PLAN")
        return result
