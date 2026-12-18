"""Tests for the daily publish job and its Lambda wrapper.

Like the probe tests, these use the fake API and synthetic samples: no key, no
network, no AWS or Cloudflare. Uploads go to a fake S3 client.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import pytest

from pipeline.config import FEEDS_DIR, load_feeds
from pipeline.publish import (PublishError, R2Target, credit_line, fetch_all, object_keys,
                              publish_feed, upload, write_outputs)
from tests.test_probe import AQ, KEY, ROOT, make_api, make_client

FIXED = datetime(2026, 12, 18, 2, 0, 0, tzinfo=timezone.utc)


class FakeS3:
    def __init__(self):
        self.uploads: list[tuple[str, str, str, dict]] = []

    def upload_file(self, filename, bucket, key, ExtraArgs=None):
        assert Path(filename).is_file()
        self.uploads.append((filename, bucket, key, ExtraArgs or {}))


TARGET = R2Target(bucket="ild-data", account_id="acct123", access_key_id="id",
                  secret_access_key="secret")


def air_quality():
    return load_feeds()["air-quality"]


def test_fetch_all_pages_through_the_whole_feed():
    api = make_api(total_aq=2500)
    rows, meta = fetch_all(make_client(api), air_quality(), page_size=1000)
    assert len(rows) == 2500
    assert meta["title"].startswith("Real-time Air Quality")
    assert len([c for c in api.calls if AQ in c]) == 3


def test_fetch_all_keeps_going_when_the_server_caps_the_page_size():
    # Asking for 2000 but getting 1000 per page must not stop after the first page.
    api = make_api(total_aq=2500, cap=1000)
    rows, _ = fetch_all(make_client(api), air_quality(), page_size=2000)
    assert len(rows) == 2500
    offsets = [c.split("offset=")[1].split("&")[0] for c in api.calls if AQ in c]
    assert offsets == ["0", "1000", "2000"]


def test_fetch_all_refuses_a_feed_over_the_row_limit():
    with pytest.raises(PublishError, match="limit"):
        fetch_all(make_client(make_api(total_aq=5000)), air_quality(), max_rows=4000)


def test_outputs_are_typed_parquet_csv_and_a_manifest(tmp_path):
    api = make_api(total_aq=300)
    rows, meta = fetch_all(make_client(api), air_quality())
    result = write_outputs(rows, air_quality(), tmp_path, FIXED, meta)

    assert result.rows == 300
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "air-quality.csv", "air-quality.json", "air-quality.parquet"]

    types = {c["name"]: c["type"] for c in result.columns}
    assert types["latitude"] == "DOUBLE"
    assert types["last_update"] == "TIMESTAMP"
    assert types["station"] == "VARCHAR"
    assert types["fetched_at"] == "TIMESTAMP (UTC)"

    con = duckdb.connect()
    pq = str(result.files["parquet"])
    assert con.execute("SELECT count(*) FROM read_parquet(?)", [pq]).fetchone()[0] == 300
    # "NA" in the source becomes a real NULL, not the text "NA".
    assert con.execute("SELECT count(*) FROM read_parquet(?) WHERE avg_value::VARCHAR = 'NA'",
                       [pq]).fetchone()[0] == 0
    kv = dict(con.execute("SELECT decode(key), decode(value) FROM parquet_kv_metadata(?)",
                          [pq]).fetchall())
    assert "data.gov.in" in kv["source"] and "GODL" in kv["licence"]

    csv_bytes = result.files["csv"].read_bytes()
    assert csv_bytes.startswith(b"\xef\xbb\xbf")      # Excel-friendly BOM
    assert csv_bytes.count(b"\n") == 301             # header + rows

    manifest = json.loads(result.files["manifest"].read_text(encoding="utf-8"))
    assert manifest["rows"] == 300
    assert manifest["fetched_at"] == "2026-12-18T02:00:00Z"
    assert manifest["credit"] == credit_line(air_quality())
    assert KEY not in result.files["manifest"].read_text(encoding="utf-8")


def test_no_rows_is_an_error(tmp_path):
    with pytest.raises(PublishError):
        write_outputs([], air_quality(), tmp_path, FIXED)


def test_object_keys_keep_a_dated_copy_and_a_latest(tmp_path):
    result = write_outputs([{"station": "A", "avg_value": "1"}], air_quality(), tmp_path, FIXED)
    keys = object_keys(result, prefix="v1")
    assert keys["parquet"] == ["v1/air-quality/2026/12/18/air-quality-20261218T020000Z.parquet",
                               "v1/air-quality/latest.parquet"]
    assert keys["manifest"][1] == "v1/air-quality/latest.json"


def test_upload_sends_dated_copies_before_latest(tmp_path):
    result = write_outputs([{"station": "A", "avg_value": "1"}], air_quality(), tmp_path, FIXED)
    s3 = FakeS3()
    upload(result, TARGET, s3_client=s3)
    keys = [k for _, _, k, _ in s3.uploads]
    assert len(keys) == 6
    assert all("/latest." not in k for k in keys[:3])
    assert all("/latest." in k for k in keys[3:])
    assert {b for _, b, _, _ in s3.uploads} == {"ild-data"}
    latest_extra = s3.uploads[-1][3]
    assert "max-age" in latest_extra["CacheControl"]


def test_publish_feed_end_to_end(tmp_path):
    api = make_api(total_aq=1200)
    s3 = FakeS3()
    result = publish_feed(make_client(api), air_quality(), tmp_path, target=TARGET,
                          s3_client=s3, now=lambda: FIXED)
    assert result.rows == 1200
    assert len(result.uploaded) == 6


def test_publish_refuses_a_feed_marked_not_public(tmp_path):
    udyam = load_feeds()["udyam-registrations"]
    assert udyam.public is False
    api = make_api()
    with pytest.raises(PublishError, match="personal data"):
        publish_feed(make_client(api), udyam, tmp_path)
    assert api.calls == []   # refused before any request


def test_feeds_without_personal_data_stay_public():
    feeds = load_feeds(FEEDS_DIR)
    assert feeds["air-quality"].public and feeds["mandi-prices"].public


def test_r2_target_from_env_lists_missing_variables():
    with pytest.raises(PublishError, match="R2_ACCESS_KEY_ID"):
        R2Target.from_env({"R2_BUCKET": "b", "R2_ACCOUNT_ID": "a"})
    t = R2Target.from_env({"R2_BUCKET": "b", "R2_ACCOUNT_ID": "a", "R2_ACCESS_KEY_ID": "i",
                           "R2_SECRET_ACCESS_KEY": "s"})
    assert t.endpoint == "https://a.r2.cloudflarestorage.com"


def test_lambda_handler_runs_one_feed(tmp_path, monkeypatch):
    sys.path.insert(0, str(ROOT / "functions" / "src"))
    try:
        from ild_functions import daily
    finally:
        sys.path.pop(0)
    api = make_api(total_aq=500)
    s3 = FakeS3()

    def fake_publish(client, feed, out_dir, *, target, log):
        client.session = make_client(api).session
        return publish_feed(client, feed, out_dir, target=target, s3_client=s3,
                            now=lambda: FIXED, log=log)

    monkeypatch.setattr(daily, "publish_feed", fake_publish)
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setenv("DATAGOV_API_KEY", KEY)
    for name, value in {"R2_BUCKET": "ild-data", "R2_ACCOUNT_ID": "acct",
                        "R2_ACCESS_KEY_ID": "i", "R2_SECRET_ACCESS_KEY": "s"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(daily.DataGovClient, "_wait_turn", lambda self: None)

    summary = daily.handler({"feed": "air-quality"}, None)
    assert summary["rows"] == 500 and len(summary["uploaded"]) == 6
    assert list(tmp_path.iterdir()) == []     # the /tmp work folder is cleaned up


def test_lambda_handler_rejects_unknown_feed(monkeypatch):
    sys.path.insert(0, str(ROOT / "functions" / "src"))
    try:
        from ild_functions import daily
    finally:
        sys.path.pop(0)
    monkeypatch.setenv("DATAGOV_API_KEY", KEY)
    with pytest.raises(ValueError, match="Unknown feed"):
        daily.handler({"feed": "nope"}, None)
