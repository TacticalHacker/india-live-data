"""Tests for the daily publish job and its Lambda wrapper.

Like the probe tests, these use the fake API and synthetic samples: no key, no
network, no AWS. Uploads go to a fake S3 client.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import pytest

from pipeline.config import FEEDS_DIR, load_feeds
from pipeline.publish import (PartialFeedError, PublishError, S3Target, credit_line, fetch_all,
                              fetch_complete, object_keys, publish_feed, upload, write_outputs)
from tests.fakeapi import FakeResponse, load_sample
from tests.test_probe import AQ, KEY, ROOT, make_api, make_client

FIXED = datetime(2026, 12, 18, 2, 0, 0, tzinfo=timezone.utc)


class FakeS3:
    def __init__(self):
        self.uploads: list[tuple[str, str, str, dict]] = []

    def upload_file(self, filename, bucket, key, ExtraArgs=None):
        assert Path(filename).is_file()
        self.uploads.append((filename, bucket, key, ExtraArgs or {}))


TARGET = S3Target(bucket="ild-data")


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
    api = make_api(total_aq=2400)
    s3 = FakeS3()
    result = publish_feed(make_client(api), air_quality(), tmp_path, target=TARGET,
                          s3_client=s3, now=lambda: FIXED)
    assert result.rows == 2400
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


def test_s3_target_from_env():
    with pytest.raises(PublishError, match="DATA_BUCKET"):
        S3Target.from_env({})
    t = S3Target.from_env({"DATA_BUCKET": "b", "AWS_REGION": "ap-south-1", "DATA_PREFIX": "/v1/"})
    assert (t.bucket, t.region, t.prefix, t.endpoint_url) == ("b", "ap-south-1", "v1", None)
    assert t.public_base_url == "https://b.s3.ap-south-1.amazonaws.com"
    # An S3-compatible store (the R2 fallback) only needs an endpoint.
    r2 = S3Target.from_env({"DATA_BUCKET": "b", "S3_ENDPOINT_URL": "https://x.example"})
    assert r2.endpoint_url == "https://x.example" and r2.region == "ap-south-1"


def test_lambda_handler_runs_one_feed(tmp_path, monkeypatch):
    sys.path.insert(0, str(ROOT / "functions" / "src"))
    try:
        from ild_functions import daily
    finally:
        sys.path.pop(0)
    api = make_api(total_aq=2400)
    s3 = FakeS3()

    def fake_publish(client, feed, out_dir, *, target, log):
        client.session = make_client(api).session
        return publish_feed(client, feed, out_dir, target=target, s3_client=s3,
                            now=lambda: FIXED, log=log)

    monkeypatch.setattr(daily, "publish_feed", fake_publish)
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setenv("DATAGOV_API_KEY", KEY)
    monkeypatch.setenv("DATA_BUCKET", "ild-data")
    monkeypatch.setattr(daily.DataGovClient, "_wait_turn", lambda self: None)

    summary = daily.handler({"feed": "air-quality"}, None)
    assert summary["rows"] == 2400 and len(summary["uploaded"]) == 6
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


# --- the data.gov.in key from Parameter Store ----------------------------------------

class FakeSSM:
    def __init__(self, value="ssm-key-456", fail=False):
        self.value, self.fail, self.calls = value, fail, []

    def get_parameter(self, Name, WithDecryption):
        self.calls.append((Name, WithDecryption))
        if self.fail:
            raise PermissionError("AccessDenied")
        return {"Parameter": {"Name": Name, "Value": self.value}}


def _daily():
    sys.path.insert(0, str(ROOT / "functions" / "src"))
    try:
        from ild_functions import daily
    finally:
        sys.path.pop(0)
    daily._cached_key.clear()
    return daily


def test_api_key_is_read_decrypted_from_parameter_store_once():
    daily = _daily()
    ssm = FakeSSM()
    env = {"DATAGOV_API_KEY_PARAM": "/india-live/prod/data-gov-in-api-key"}
    assert daily.get_api_key(env, ssm_client=ssm) == "ssm-key-456"
    assert daily.get_api_key(env, ssm_client=ssm) == "ssm-key-456"
    assert ssm.calls == [("/india-live/prod/data-gov-in-api-key", True)]   # cached


def test_api_key_env_var_wins_for_local_runs():
    daily = _daily()
    ssm = FakeSSM()
    env = {"DATAGOV_API_KEY": "local-key", "DATAGOV_API_KEY_PARAM": "/x"}
    assert daily.get_api_key(env, ssm_client=ssm) == "local-key"
    assert ssm.calls == []


def test_api_key_errors_name_the_parameter_not_the_value():
    daily = _daily()
    with pytest.raises(RuntimeError, match="DATAGOV_API_KEY_PARAM"):
        daily.get_api_key({}, ssm_client=FakeSSM())
    with pytest.raises(RuntimeError, match="/india-live/prod/k") as err:
        daily.get_api_key({"DATAGOV_API_KEY_PARAM": "/india-live/prod/k"},
                          ssm_client=FakeSSM(fail=True))
    assert "ssm-key-456" not in str(err.value)
    with pytest.raises(RuntimeError, match="empty"):
        daily.get_api_key({"DATAGOV_API_KEY_PARAM": "/p"}, ssm_client=FakeSSM(value=" "))


def test_sst_config_sets_the_shared_tags_once():
    config = (ROOT / "sst.config.ts").read_text(encoding="utf-8")
    assert 'project: "india-live"' in config and 'org: "tactical-hacker"' in config
    assert "defaultTags: { tags: TAGS }" in config
    assert "sst.Secret" not in config            # the key lives in Parameter Store


# --- partial pulls (19 Dec 2026: the API answered with 149 rows from one state) -------

def short_page(n: int, total: int | None = None) -> FakeResponse:
    """A page like the one on 19 Dec: n synthetic rows, and a total that says that's all."""
    sample = load_sample("air-quality")
    meta = {k: v for k, v in sample.items() if k != "records"}
    records = [dict(sample["records"][i % len(sample["records"])], station=f"Short {i}")
               for i in range(n)]
    body = {**meta, "status": "ok", "total": n if total is None else total, "count": n,
            "records": records}
    return FakeResponse(200, json.dumps(body))


def test_air_quality_feed_sets_a_minimum_row_count():
    assert air_quality().min_rows == 2000
    assert load_feeds()["mandi-prices"].min_rows == 0


def test_a_short_pull_is_retried_and_the_full_one_published(tmp_path):
    api = make_api(total_aq=2400)
    api.script.append(short_page(149))        # first try: mid-refresh, 149 rows "in total"
    waits: list[float] = []
    logs: list[str] = []
    s3 = FakeS3()
    result = publish_feed(make_client(api), air_quality(), tmp_path, target=TARGET, s3_client=s3,
                          now=lambda: FIXED, sleep=waits.append, retry_wait=60, log=logs.append)
    assert result.rows == 2400
    assert waits == [60]
    assert any("partial pull, try [1] of [3]" in m for m in logs)
    assert any("total [149]" in m for m in logs)   # every page logs the API's own total


def test_a_pull_that_stays_short_fails_and_publishes_nothing(tmp_path):
    api = make_api(total_aq=2400)
    api.script += [short_page(149), short_page(149), short_page(149)]
    waits: list[float] = []
    s3 = FakeS3()
    with pytest.raises(PartialFeedError, match="149 rows.*still partial after 3 tries"):
        publish_feed(make_client(api), air_quality(), tmp_path, target=TARGET, s3_client=s3,
                     now=lambda: FIXED, sleep=waits.append, retry_wait=5)
    assert waits == [5, 5]
    assert s3.uploads == []                    # latest.* keeps the last good copy
    assert list(tmp_path.iterdir()) == []      # and nothing was written


def test_a_total_that_changes_while_paging_is_a_partial_pull():
    api = make_api(total_aq=2400)
    api.script.append(short_page(1000, total=2400))   # page 1 says 2,400
    api.script.append(short_page(500, total=3100))    # page 2 says 3,100: refreshed meanwhile
    with pytest.raises(PartialFeedError, match="changed from 2,400 to 3,100"):
        fetch_all(make_client(api), air_quality(), page_size=1000)


def test_ending_short_of_the_apis_total_is_a_partial_pull():
    api = make_api(total_aq=2400)
    api.script += [short_page(1000, total=2400), short_page(0, total=2400)]  # empty page early
    with pytest.raises(PartialFeedError, match="got 1,000 rows but the API's total is 2,400"):
        fetch_all(make_client(api), air_quality(), page_size=1000)


def test_a_few_rows_short_of_the_total_is_tolerated():
    # data.gov.in can end with an empty page a row or two early; that isn't a gap.
    api = make_api(total_aq=2400)
    api.script += [short_page(1000, total=1005), short_page(0, total=1005)]
    rows, _ = fetch_all(make_client(api), air_quality(), page_size=1000)
    assert len(rows) == 1000


def test_fetch_complete_with_one_attempt_does_not_wait():
    api = make_api(total_aq=2400)
    api.script.append(short_page(149))
    waits: list[float] = []
    with pytest.raises(PartialFeedError, match="after 1 tries"):
        fetch_complete(make_client(api), air_quality(), attempts=1, sleep=waits.append)
    assert waits == []
