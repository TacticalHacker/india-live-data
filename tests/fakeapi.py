"""A stand-in for api.data.gov.in, built from the documented field lists.

The records are synthetic: they follow the field names in the plan and the
CPCB/Agmarknet docs, with made-up values. They are only for tests, never data.
"""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

SAMPLES = Path(__file__).parent / "samples"


def load_sample(name: str) -> dict:
    return json.loads((SAMPLES / f"{name}.json").read_text(encoding="utf-8"))


def make_dataset(sample: dict, total: int) -> list[dict]:
    """Repeat the sample records to `total` rows, varying the natural-key text."""
    base = sample["records"]
    rows = []
    for i in range(total):
        rec = dict(base[i % len(base)])
        first_key = next(iter(rec))
        rec[first_key] = f"{rec[first_key]} #{i // len(base)}"
        rows.append(rec)
    return rows


class FakeResponse:
    def __init__(self, status: int, body: bytes | str, headers: dict | None = None):
        self.status_code = status
        self.content = body.encode() if isinstance(body, str) else body
        self.headers = headers or {}


class FakeApi:
    """Serves /resource/<id> and /lists like data.gov.in, with a per-request row cap."""

    def __init__(self, datasets: dict[str, tuple[dict, list[dict]]], cap: int = 10_000,
                 key: str = "test-key-123", catalogue: list[dict] | None = None):
        self.datasets = datasets   # resource_id -> (sample metadata, rows)
        self.cap = cap
        self.key = key
        self.catalogue = catalogue or []
        self.calls: list[str] = []
        self.script: list = []     # queued FakeResponse or exceptions, served first

    def handle(self, url: str) -> FakeResponse:
        self.calls.append(url)
        if self.script:
            item = self.script.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        u = urlparse(url)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        offset, limit = int(q.get("offset", 0)), int(q.get("limit", 10))
        parts = u.path.strip("/").split("/")
        if parts[-1] == "lists":
            recs = self.catalogue[offset:offset + min(limit, self.cap)] if limit else []
            return FakeResponse(200, json.dumps({"status": "ok", "total": len(self.catalogue),
                                                 "count": len(recs), "records": recs}))
        if q.get("api-key") != self.key:
            return FakeResponse(403, json.dumps({"status": "error",
                                                 "message": "Invalid API key"}))
        rid = parts[-1]
        if rid not in self.datasets:
            return FakeResponse(200, json.dumps({"status": "error",
                                                 "message": "Resource not found"}))
        meta, rows = self.datasets[rid]
        page = rows[offset:offset + min(limit, self.cap)] if limit else []
        body = {k: v for k, v in meta.items() if k != "records"}
        body.update({"status": "ok", "total": len(rows), "count": len(page),
                     "limit": str(limit), "offset": str(offset), "records": page})
        return FakeResponse(200, json.dumps(body))


class FakeSession:
    def __init__(self, api: FakeApi):
        self.api = api
        self.headers: dict = {}

    def get(self, url, timeout=None):
        return self.api.handle(url)
