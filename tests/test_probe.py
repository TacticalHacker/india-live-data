from __future__ import annotations

import gzip
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import duckdb
import pytest
import requests

from pipeline.api import ApiError, DataGovClient, redact
from pipeline.config import FEEDS_DIR, Feed, load_feeds
from pipeline.envfile import load_env_file, parse_env_file
from pipeline.probe import (check_reachability, probe_feed, profile_sample, save_results,
                            write_jsonl_gz)
from tests.fakeapi import FakeApi, FakeResponse, FakeSession, load_sample, make_dataset

KEY = "test-key-123"
AQ = "3b01bcb8-0b14-4abf-b6f2-c1bfd384ba69"
MANDI = "9ef84268-d588-465a-a308-a864a43d0070"
ROOT = Path(__file__).resolve().parent.parent


class Clock:
    def __init__(self):
        self.t = 0.0
        self.sleeps: list[float] = []

    def now(self):
        self.t += 0.05  # every call looks like 50 ms of work
        return self.t

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += s


def make_api(total_aq=3400, total_mandi=4200, cap=10_000):
    aq, mandi = load_sample("air-quality"), load_sample("mandi-prices")
    return FakeApi({AQ: (aq, make_dataset(aq, total_aq)),
                    MANDI: (mandi, make_dataset(mandi, total_mandi))}, cap=cap, key=KEY)


def make_client(api, clock=None, key=KEY, **kw):
    clock = clock or Clock()
    return DataGovClient(key, session=FakeSession(api), sleep=clock.sleep, clock=clock.now, **kw)


def feed(name):
    return load_feeds()[name]


# --- client -------------------------------------------------------------------------

def test_redact_hides_key():
    assert redact("https://x/resource/a?api-key=SECRET&format=json") == \
        "https://x/resource/a?api-key=***&format=json"


def test_paces_requests_at_least_one_second_apart():
    api, clock = make_api(), Clock()
    client = make_client(api, clock)
    for _ in range(3):
        client.resource(AQ, limit=1)
    assert len(clock.sleeps) == 2 and all(0.7 < s <= 1.0 for s in clock.sleeps)  # start-to-start gap is 1 s


def test_retries_503_then_succeeds():
    api, clock = make_api(), Clock()
    api.script = [FakeResponse(503, "busy"), FakeResponse(503, "busy", {"Retry-After": "5"})]
    r = make_client(api, clock).resource(AQ, limit=5)
    assert r.attempts == 3 and len(r.records) == 5
    assert 5.0 in clock.sleeps  # Retry-After honoured


def test_does_not_retry_bad_key():
    api = make_api()
    with pytest.raises(ApiError) as e:
        make_client(api, key="wrong").resource(AQ, limit=1)
    assert e.value.kind == "http_403" and len(api.calls) == 1
    assert "wrong" not in str(e.value)


def test_connect_timeout_is_classified_after_retries():
    api = make_api()
    api.script = [requests.exceptions.ConnectTimeout("timed out")] * 3
    with pytest.raises(ApiError) as e:
        make_client(api, max_retries=2).resource(AQ, limit=1)
    assert e.value.kind == "connect_timeout" and e.value.attempts == 3


def test_html_page_is_reported_not_json():
    api = make_api()
    api.script = [FakeResponse(200, "<html>Access denied</html>")]
    with pytest.raises(ApiError) as e:
        make_client(api).resource(AQ, limit=1)
    assert e.value.kind == "not_json" and "Access denied" in str(e.value)


def test_error_json_is_api_error():
    with pytest.raises(ApiError) as e:
        make_client(make_api()).resource("00000000-0000-0000-0000-000000000000", limit=1)
    assert e.value.kind == "api_error" and "not found" in str(e.value)


def test_filters_keep_square_brackets():
    api = make_api()
    make_client(api).resource(MANDI, limit=1, filters={"state": "Karnataka"})
    assert "filters[state]=Karnataka" in api.calls[-1]


# --- probe --------------------------------------------------------------------------

def test_probe_air_quality(tmp_path):
    api = make_api(total_aq=3400)
    res = probe_feed(make_client(api), feed("air-quality"), tmp_path, log=lambda m: None)
    assert res["reachable"] and res["total"] == 3400 and res["title_matches"]
    assert res["max_page_size"] == 5000          # 5000 covered all 3400 rows
    assert res["sample_rows"] == 3400
    assert res["duplicate_keys_in_sample"] == 0
    types = {c["column"]: c["suggested_type"] for c in res["columns"]}
    assert types["latitude"] == "DOUBLE"
    assert types["avg_value"] == "BIGINT"        # "NA" values are skipped
    assert types["last_update"] == "TIMESTAMP (DD-MM-YYYY HH:MM:SS)"
    assert types["station"] == "VARCHAR"
    assert res["declared_not_in_records"] == [] and res["in_records_not_declared"] == []
    assert res["full_pull_estimate"]["pages"] == 1
    assert gzip.open(res["sample_file"], "rt").readline().startswith("{")


def test_probe_finds_server_page_cap(tmp_path):
    api = make_api(total_mandi=50_000, cap=1000)
    res = probe_feed(make_client(api), feed("mandi-prices"), tmp_path, log=lambda m: None)
    assert res["max_page_size"] == 1000 and res["server_cap"] == 1000
    types = {c["column"]: c["suggested_type"] for c in res["columns"]}
    assert types["arrival_date"] == "DATE (DD/MM/YYYY)"
    assert types["modal_price"] == "BIGINT"
    assert res["full_pull_estimate"]["pages"] == 50
    assert len(res["timing"]) == 3


def test_probe_unreachable(tmp_path):
    api = make_api()
    api.script = [requests.exceptions.ConnectTimeout("timed out")] * 10
    res = probe_feed(make_client(api, max_retries=1), feed("air-quality"), tmp_path,
                     log=lambda m: None)
    assert res["reachable"] is False and res["error"]["kind"] == "connect_timeout"


UNCONFIGURED = Feed(name="no-id-yet", title="", resource_id="TODO")


def test_probe_skips_feed_without_id(tmp_path):
    res = probe_feed(make_client(make_api()), UNCONFIGURED, tmp_path,
                     log=lambda m: None)
    assert "skipped" in res and not res["reachable"]


def test_profile_counts_duplicate_keys(tmp_path):
    recs = load_sample("mandi-prices")["records"]
    path = tmp_path / "s.jsonl.gz"
    write_jsonl_gz(path, recs + [recs[0]])
    prof = profile_sample(path, ["state", "district", "market", "commodity", "variety",
                                 "grade", "arrival_date"])
    assert prof["duplicate_keys"] == 1 and prof["missing_key_fields"] == []


def test_profile_reports_missing_key_field(tmp_path):
    path = tmp_path / "s.jsonl.gz"
    write_jsonl_gz(path, load_sample("air-quality")["records"])
    prof = profile_sample(path, ["station", "pollutant", "last_update"])
    assert prof["missing_key_fields"] == ["pollutant"] and prof["duplicate_keys"] is None


def test_reports_are_written_without_the_key(tmp_path):
    api = make_api()
    client = make_client(api)
    results = [probe_feed(client, f, tmp_path / "run", log=lambda m: None)
               for f in (feed("air-quality"), feed("mandi-prices"), UNCONFIGURED)]
    md, js = save_results(tmp_path / "run", results, "run")
    text = md.read_text() + js.read_text()
    assert KEY not in text
    assert "| air-quality | yes | 3400 |" in md.read_text()
    assert "skipped (no id)" in md.read_text()
    assert (tmp_path / "probe.duckdb").exists()


@pytest.mark.parametrize("public", [True, False])
def test_examples_are_kept_only_for_public_feeds(tmp_path, public):
    f = Feed(name="some-feed", title="", resource_id=AQ, public=public)
    res = probe_feed(make_client(make_api()), f, tmp_path / "run", log=lambda m: None)
    station = load_sample("air-quality")["records"][0]["station"]
    md, js = save_results(tmp_path / "run", [res], "run")
    con = duckdb.connect(str(tmp_path / "probe.duckdb"), read_only=True)
    stored = con.execute("SELECT result::VARCHAR FROM probe_runs").fetchone()[0]
    con.close()
    for text in (md.read_text(encoding="utf-8"), js.read_text(encoding="utf-8"), stored):
        assert (station in text) is public
    assert ("Example values left out" in md.read_text(encoding="utf-8")) is not public


def test_check_reachability_without_key():
    rows = check_reachability(make_client(make_api(), key=None), feed("air-quality"))
    assert rows[0]["ok"] is True and rows[1]["ok"] is None


# --- config -------------------------------------------------------------------------

def test_feed_configs_load():
    feeds = load_feeds(FEEDS_DIR)
    assert {"air-quality", "mandi-prices", "udyam-registrations", "lgd-states",
            "lgd-districts"} <= set(feeds)
    assert all(f.configured for f in feeds.values())


def test_bad_resource_id_is_rejected(tmp_path):
    (tmp_path / "x.yaml").write_text("name: x\ntitle: X\nresource_id: not-a-uuid\n")
    with pytest.raises(ValueError):
        load_feeds(tmp_path)


# --- end to end over real HTTP on localhost ---------------------------------------------

@pytest.fixture
def local_server():
    api = make_api(total_aq=2500)
    api.catalogue = [
        {"index_name": AQ, "title": "Real-time Air Quality Index from various locations",
         "updated_date": "2026-12-18", "field": [{"id": "station"}]},
        {"index_name": "11111111-2222-3333-4444-555555555555",
         "title": "List of MSME Registered Units under UDYAM", "updated_date": "2026-12-18",
         "field": [{"id": "EnterpriseName"}]},
    ]

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            r = api.handle("http://local" + self.path)
            self.send_response(r.status_code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(r.content)

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def _run(args, base, tmp_path, key=KEY, env_file=None):
    env = {**os.environ, "DATAGOV_BASE_URL": base, "NO_PROXY": "127.0.0.1",
           "no_proxy": "127.0.0.1",
           # Never read a real .env from the repo folder during tests.
           "DATAGOV_ENV_FILE": str(env_file or tmp_path / "no-such.env")}
    env.pop("DATAGOV_API_KEY", None)
    if key:
        env["DATAGOV_API_KEY"] = key
    return subprocess.run([sys.executable, "-m", "pipeline", "--interval", "0", *args],
                          cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)


def test_cli_probe_end_to_end(local_server, tmp_path):
    out = tmp_path / "out"
    p = _run(["probe", "air-quality", "--out", str(out)], local_server, tmp_path)
    assert p.returncode == 0, p.stdout + p.stderr
    assert "| air-quality | yes | 2500 |" in p.stdout
    reports = list(out.glob("*/report.json"))
    data = json.loads(reports[0].read_text())
    assert data["feeds"][0]["max_page_size"] == 5000
    assert KEY not in p.stdout


def test_cli_check_and_find(local_server, tmp_path):
    p = _run(["check"], local_server, tmp_path, key=None)
    assert p.returncode == 0 and "[OK]   [catalogue (no key)]" in p.stdout
    p = _run(["find", "udyam"], local_server, tmp_path)
    assert "11111111-2222-3333-4444-555555555555" in p.stdout


def test_cli_probe_needs_key(local_server, tmp_path):
    p = _run(["probe"], local_server, tmp_path, key=None)
    assert p.returncode != 0 and "DATAGOV_API_KEY is not set" in p.stderr


def test_metadata_falls_back_to_one_row_when_limit_zero_refused(tmp_path):
    api = make_api(total_aq=1500)
    api.script = [FakeResponse(400, "bad limit")]
    res = probe_feed(make_client(api), feed("air-quality"), tmp_path, log=lambda m: None)
    assert res["reachable"] and res["total"] == 1500
    assert "limit=1&" in api.calls[1] or api.calls[1].endswith("limit=1")


# --- .env file ------------------------------------------------------------------------

def test_parse_env_file(tmp_path):
    f = tmp_path / ".env"
    f.write_text("\ufeff# comment\n\nDATAGOV_API_KEY=abc123\nexport A=1\nB = \"two words\"\n"
                 "C='x'\nD=val # note\nnot a setting\n", encoding="utf-8")
    assert parse_env_file(f) == {"DATAGOV_API_KEY": "abc123", "A": "1", "B": "two words",
                                 "C": "x", "D": "val"}


def test_env_file_does_not_override_set_variable(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text("DATAGOV_API_KEY=from-file\nOTHER_SETTING=x\n")
    monkeypatch.setenv("DATAGOV_API_KEY", "from-shell")
    monkeypatch.delenv("OTHER_SETTING", raising=False)
    assert load_env_file(f) == f
    assert os.environ["DATAGOV_API_KEY"] == "from-shell"
    assert os.environ["OTHER_SETTING"] == "x"


def test_missing_env_file_is_fine(tmp_path):
    assert load_env_file(tmp_path / "nope.env") is None


def test_env_example_is_committed_and_env_is_ignored():
    assert "DATAGOV_API_KEY=your-key-here" in (ROOT / ".env.example").read_text()
    ignored = (ROOT / ".gitignore").read_text().split()
    assert ".env" in ignored and "!.env.example" in ignored


def test_cli_reads_key_from_env_file(local_server, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(f"DATAGOV_API_KEY={KEY}\n")
    p = _run(["probe", "air-quality", "--out", str(tmp_path / "out")], local_server, tmp_path,
             key=None, env_file=env_file)
    assert p.returncode == 0, p.stdout + p.stderr
    assert KEY not in p.stdout


def test_cli_rejects_placeholder_key(local_server, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("DATAGOV_API_KEY=your-key-here\n")
    p = _run(["probe"], local_server, tmp_path, key=None, env_file=env_file)
    assert p.returncode != 0 and "Copy .env.example to .env" in p.stderr


def test_client_replaces_the_default_requests_user_agent():
    # data.gov.in stalls "python-requests/..." for about a minute, then answers 502.
    client = DataGovClient("k")
    assert client.session.headers["User-Agent"].startswith("india-live-data-probe/")


def test_client_keeps_a_callers_own_user_agent():
    session = requests.Session()
    session.headers["User-Agent"] = "my-agent/1.0"
    assert DataGovClient("k", session=session).session.headers["User-Agent"] == "my-agent/1.0"


def test_export_writes_the_newest_sample_of_each_feed(tmp_path, capsys):
    from pipeline.__main__ import main

    def sample(run, feed, rows):
        path = tmp_path / run / "raw" / feed / "sample.jsonl.gz"
        path.parent.mkdir(parents=True)
        with gzip.open(path, "wt", encoding="utf-8") as fh:
            fh.writelines(json.dumps(r) + "\n" for r in rows)

    sample("20261218-100000", "air-quality", [{"city": "old"}])
    sample("20261218-200000", "air-quality", [{"city": "Arrah", "avg": "199"}, {"city": "पटना"}])
    sample("20261218-100000", "lgd-states", [{"state": "Bihar"}])

    assert main(["export", "--out", str(tmp_path)]) == 0
    aq = (tmp_path / "csv" / "air-quality.csv").read_text(encoding="utf-8-sig").splitlines()
    assert aq == ["city,avg", "Arrah,199", "पटना,"]
    assert (tmp_path / "csv" / "lgd-states.csv").exists()


def test_export_stops_excel_running_values_as_formulas(tmp_path):
    from pipeline.__main__ import main

    path = tmp_path / "20261218-100000" / "raw" / "mandi-prices" / "sample.jsonl.gz"
    write_jsonl_gz(path, [{"a": "=1+1", "b": "@SUM(A1)", "c": "-5.5", "d": "+x", "e": "-",
                           "f": -3, "g": "Onion"}])
    assert main(["export", "--out", str(tmp_path)]) == 0
    text = (tmp_path / "csv" / "mandi-prices.csv").read_text(encoding="utf-8-sig")
    assert text.splitlines()[1] == "'=1+1,'@SUM(A1),-5.5,'+x,-,-3,Onion"


def test_export_without_samples_says_to_probe_first(tmp_path, capsys):
    from pipeline.__main__ import main

    assert main(["export", "--out", str(tmp_path)]) == 1
    assert "run probe" in capsys.readouterr().out
