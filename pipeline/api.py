"""Small, polite client for api.data.gov.in.

* One request at a time, at least ``min_interval`` seconds apart (default 1 s).
* Retries timeouts, dropped connections, HTTP 429 and 5xx with exponential
  backoff and jitter, and honours ``Retry-After``.
* Never retries other 4xx answers (for example a key that is not accepted).
* The API key is never printed: every URL in an error message is redacted.

Response shape (as used by the datagovindia package and the R vignette):
``{"title", "updated_date", "field": [{"id","name","type"}], "total", "count",
"limit", "offset", "records": [...], "status", "message"}``.
"""
from __future__ import annotations

import json
import random
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping
from urllib.parse import urlencode

import requests

DEFAULT_BASE_URL = "https://api.data.gov.in"
RETRY_STATUSES = {429, 500, 502, 503, 504}
USER_AGENT = "india-live-data-probe/0.1 (+open data mirror)"

_KEY_RE = re.compile(r"(api-key=)[^&\s'\"]+", re.IGNORECASE)


def redact(text: str) -> str:
    """Hide the api-key value in any URL or message."""
    return _KEY_RE.sub(r"\1***", str(text))


class ApiError(Exception):
    """A request that failed for good, after any retries.

    ``kind`` is a short machine-friendly reason, for example
    ``connect_timeout``, ``dns_failure``, ``http_403`` or ``api_error``.
    """

    def __init__(self, kind: str, message: str, status: int | None = None,
                 attempts: int = 1, elapsed: float | None = None):
        super().__init__(redact(message))
        self.kind = kind
        self.status = status
        self.attempts = attempts
        self.elapsed = elapsed

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"{self.kind}: {self.args[0]}"


@dataclass
class ApiResponse:
    data: dict[str, Any]
    status: int
    elapsed: float          # seconds for the successful attempt
    attempts: int           # 1 = no retries were needed
    size_bytes: int

    @property
    def records(self) -> list[dict[str, Any]]:
        return list(self.data.get("records") or [])

    @property
    def total(self) -> int | None:
        value = self.data.get("total")
        try:
            return int(value) if value is not None else None
        except (TypeError, ValueError):
            return None


def _classify(exc: Exception) -> str:
    text = str(exc).lower()
    if isinstance(exc, requests.exceptions.ConnectTimeout):
        return "connect_timeout"
    if isinstance(exc, requests.exceptions.ReadTimeout):
        return "read_timeout"
    if isinstance(exc, requests.exceptions.SSLError):
        return "tls_error"
    if isinstance(exc, requests.exceptions.ProxyError):
        return "proxy_error"
    if isinstance(exc, requests.exceptions.ConnectionError):
        if "name or service not known" in text or "nodename nor servname" in text \
                or "getaddrinfo failed" in text or "name resolution" in text:
            return "dns_failure"
        if "refused" in text:
            return "connection_refused"
        if "reset" in text or "aborted" in text:
            return "connection_reset"
        return "connection_error"
    return "request_error"


class DataGovClient:
    def __init__(
        self,
        api_key: str | None,
        base_url: str = DEFAULT_BASE_URL,
        min_interval: float = 1.0,
        max_retries: int = 4,
        timeout: tuple[float, float] = (10.0, 60.0),
        session: requests.Session | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        log: Callable[[str], None] | None = None,
    ):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.min_interval = min_interval
        self.max_retries = max_retries
        self.timeout = timeout
        self.session = session or requests.Session()
        # A new requests.Session already sends "python-requests/x.y", so setdefault would
        # never apply. data.gov.in stalls that agent for about a minute and then answers
        # 502, so replace it; a caller's own User-Agent is kept.
        agent = self.session.headers.get("User-Agent", "")
        if not agent or agent.startswith("python-requests"):
            self.session.headers["User-Agent"] = USER_AGENT
        self._sleep = sleep
        self._clock = clock
        self._log = log or (lambda _msg: None)
        self._last_request: float | None = None
        self.requests_made = 0

    # -- pacing ---------------------------------------------------------
    def _wait_turn(self) -> None:
        if self._last_request is not None:
            wait = self.min_interval - (self._clock() - self._last_request)
            if wait > 0:
                self._sleep(wait)
        self._last_request = self._clock()

    def _backoff(self, attempt: int, retry_after: str | None) -> float:
        if retry_after:
            try:
                return min(120.0, max(0.0, float(retry_after)))
            except ValueError:
                pass
        return min(60.0, 2.0 ** attempt) + random.uniform(0, 1)

    # -- core -----------------------------------------------------------
    def _url(self, path: str, params: Mapping[str, Any]) -> str:
        # Keep [ ] unescaped in filters[...] / sort[...] the way the API documents them.
        query = urlencode({k: v for k, v in params.items() if v is not None}, safe="[],")
        return f"{self.base_url}/{path.lstrip('/')}?{query}"

    def get(self, path: str, params: Mapping[str, Any], *, max_retries: int | None = None,
            needs_key: bool = True) -> ApiResponse:
        params = dict(params)
        if needs_key:
            if not self.api_key:
                raise ApiError("no_api_key", "DATAGOV_API_KEY is not set")
            params = {"api-key": self.api_key, **params}
        params.setdefault("format", "json")
        url = self._url(path, params)
        retries = self.max_retries if max_retries is None else max_retries
        last: ApiError | None = None

        for attempt in range(1, retries + 2):
            self._wait_turn()
            started = self._clock()
            self.requests_made += 1
            retry_after = None
            try:
                resp = self.session.get(url, timeout=self.timeout)
            except requests.exceptions.RequestException as exc:
                elapsed = self._clock() - started
                last = ApiError(_classify(exc), f"{type(exc).__name__}: {exc}",
                                attempts=attempt, elapsed=elapsed)
            else:
                elapsed = self._clock() - started
                body = resp.content or b""
                if resp.status_code in RETRY_STATUSES:
                    retry_after = resp.headers.get("Retry-After")
                    last = ApiError(f"http_{resp.status_code}", _snippet(body),
                                    status=resp.status_code, attempts=attempt, elapsed=elapsed)
                elif resp.status_code >= 400:
                    raise ApiError(f"http_{resp.status_code}", _snippet(body),
                                   status=resp.status_code, attempts=attempt, elapsed=elapsed)
                else:
                    try:
                        data = json.loads(body)
                    except ValueError as exc:
                        # An HTML page instead of JSON is often a block or maintenance page.
                        raise ApiError("not_json", "Answer was not JSON: " + _snippet(body),
                                       status=resp.status_code, attempts=attempt,
                                       elapsed=elapsed) from exc
                    if not isinstance(data, dict):
                        raise ApiError("api_error", "Unexpected JSON shape",
                                       status=resp.status_code, attempts=attempt, elapsed=elapsed)
                    if str(data.get("status", "ok")).lower() == "error" or (
                            "records" not in data and "total" not in data):
                        raise ApiError("api_error", str(data.get("message") or data.get("error")
                                                         or _snippet(body)),
                                       status=resp.status_code, attempts=attempt, elapsed=elapsed)
                    return ApiResponse(data=data, status=resp.status_code, elapsed=elapsed,
                                       attempts=attempt, size_bytes=len(body))

            if attempt <= retries:
                delay = self._backoff(attempt, retry_after)
                self._log(f"  retry [{attempt}]/[{retries}] after [{last.kind}], waiting [{delay:.1f}]s")
                self._sleep(delay)

        assert last is not None
        raise last

    # -- endpoints ------------------------------------------------------
    def resource(self, resource_id: str, *, offset: int = 0, limit: int = 10,
                 filters: Mapping[str, str] | None = None, fields: list[str] | None = None,
                 max_retries: int | None = None) -> ApiResponse:
        params: dict[str, Any] = {"offset": offset, "limit": limit}
        if fields:
            params["fields"] = ",".join(fields)
        for key, value in (filters or {}).items():
            params[f"filters[{key}]"] = value
        return self.get(f"resource/{resource_id}", params, max_retries=max_retries)

    def lists(self, *, offset: int = 0, limit: int = 100, needs_key: bool = True,
              max_retries: int | None = None) -> ApiResponse:
        """The catalogue of resources, newest updates first (endpoint used by datagovindia)."""
        params = {
            "notfilters[source]": "visualize.data.gov.in",
            "filters[active]": 1,
            "sort[updated]": "desc",
            "offset": offset,
            "limit": limit,
        }
        return self.get("lists", params, needs_key=needs_key, max_retries=max_retries)


def _snippet(body: bytes, n: int = 200) -> str:
    text = body[:n].decode("utf-8", "replace")
    return " ".join(text.split())
