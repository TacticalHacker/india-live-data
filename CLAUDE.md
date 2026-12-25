# india-live-data

Python pipeline that pulls open data from api.data.gov.in and publishes it as plain
files in a public S3 bucket: air quality hourly, mandi prices daily, state and district
lists weekly. A probe
(`python -m pipeline check|probe|find|export`) measures each feed in `feeds/*.yaml`
and saves samples under `probe-output/`.

- Code: `pipeline/` (`api.py` client, `probe.py`, `config.py`, `envfile.py`, `__main__.py` CLI)
- Scheduled job: `pipeline/publish.py` (fetch, Parquet + CSV, upload to S3); Lambda wrapper in
  `functions/src/ild_functions/daily.py`; infra in `sst.config.ts`, design in `docs/design/infra.md`,
  diagram in `docs/architecture.html` (update both when the system changes)
- Every feed with a job in `sst.config.ts` is also listed in `.github/workflows/freshness.yml`
- Feeds with `public: false` (Udyam) must never be published
- Feeds: one YAML per feed in `feeds/`
- Data stories: `stories/<name>/` read published files and write a page to `publish-output/stories/`
  (`python -m stories.air_quality_today`); trend stories share `stories/trends.py` and read the
  day files that `pipeline/days.py` keeps; findings come from the data, never hand-written
- Tests: `python -m pytest -q` (fake API, synthetic samples in `tests/samples/`, no key or network)
- The API key lives in `.env` (`DATAGOV_API_KEY`). Never print, log, commit or paste it.

## Personal data: flag it, don't block

Some feeds can hold personal data (Udyam rows have enterprise names and
addresses; a sole proprietor's business name is often a person's name). We
are early, so the rule is light:

- When a change reads, stores, logs, prints, exports or shares data that
  could identify a person, add one short flag line to your reply, then carry on:
  `PI flag: <what data> in <file or feed>: <one-line suggestion>`
- Don't stop, ask for approval, or add checks or tooling for it unless asked.
- Never put real rows from a feed into the repo (tests, docs, issues, PRs).
  Use synthetic values, as `tests/samples/` does.

The `personal-data-flag` skill has the details.
