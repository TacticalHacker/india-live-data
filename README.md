# India Live Data: feed probe (milestone M0)

This is the first piece of `india-live-data`: a probe you run on your own PC to
measure each data.gov.in feed before the real pipeline is built. The folder
uses the planned repo layout (`feeds/`, `pipeline/`, `tests/`), so the full
pipeline grows from here.

For each feed the probe reports:

- whether api.data.gov.in answers from your machine, and how it fails if not
- total rows, and the title and last-updated date the API gives
- the fields the API declares, and the types the values really parse as
- the largest page size that returns full pages (it tries 1000, 2000, 5000, 10000)
- response time per page, and how long a full pull would take
- duplicate natural keys in a sample page

It waits at least 1 second between requests, retries timeouts and server
errors with backoff, and reads your API key from a `.env` file or an environment variable.

## Feeds

| Feed | Config | Resource id |
|---|---|---|
| Real-time air quality (CPCB) | `feeds/air-quality.yaml` | set, from the plan |
| Mandi prices, current daily (Agmarknet) | `feeds/mandi-prices.yaml` | set, the id other projects use; the probe confirms it |
| Udyam new registrations | `feeds/udyam-registrations.yaml` | **TODO**, find it with `find` below |
| LGD states | `feeds/lgd-states.yaml` | **TODO** |
| LGD districts | `feeds/lgd-districts.yaml` | **TODO** |

Feeds marked TODO are skipped until you fill in the id.

## Setup on Windows (cmd)

You need Python 3.10 or newer from python.org (tick "Add python.exe to PATH").

```bat
cd C:\_NIKHIL\CODE\india-live-data
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
copy .env.example .env
notepad .env
```

In Notepad, replace `your-key-here` with your data.gov.in key and save. The
file then holds one line:

```
DATAGOV_API_KEY=<your key>
```

`.env` is in `.gitignore`, so git never commits it. A `DATAGOV_API_KEY`
already set in the environment wins over the file.

After that, `run.bat` does the rest. It uses the folder's `.venv`, so there is
nothing to activate:

```bat
run check
run probe
run probe air-quality
run find udyam
```

## Setup in WSL (Ubuntu)

From WSL your Windows folder `C:\_NIKHIL\CODE\india-live-data` is
`/mnt/c/_NIKHIL/CODE/india-live-data`. Use a separate virtual environment from
the Windows one, because a `.venv` made on Windows doesn't run in Linux:

```bash
cd /mnt/c/_NIKHIL/CODE/india-live-data
sudo apt update && sudo apt install -y python3-venv
python3 -m venv .venv-wsl
source .venv-wsl/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env    # then put your key in .env
python -m pipeline check
```

## Get an API key

Sign in at data.gov.in, open your account page and generate the API key
there. Put it in `.env` as above. Never commit the key or paste it into an
issue or pull request.

## What the commands do

- `check`: one quick request to see whether the API answers from your
  network. It needs no key. A timeout or refused connection usually means a
  VPN or a non-Indian network is in the way.
- `probe`: measures every feed that has a resource id. Add a feed name to
  measure one, or pass any data.gov.in resource id.
- `find`: searches the data.gov.in catalogue by title words.
- `export`: writes the newest saved sample of each feed to
  `probe-output/csv/<feed>.csv`, which Excel opens. No key or network needed.

Two feeds take about 16 requests, so a probe run takes a minute or two.
Results go to `probe-output/<run time>/`:

- `report.md`: the summary to read (and to share; it never contains your key)
- `report.json`: everything measured
- `raw/<feed>/sample.jsonl.gz`: the largest good page, exactly as received
- `probe-output/probe.duckdb`: every run, for comparing over time

Keep `raw/` private. The Udyam sample can hold enterprise names and addresses.

## Fill in the missing ids

```bat
run find udyam
run find local government directory
```

`find` searches the data.gov.in catalogue by title words, newest updates first,
and prints each match's resource id and fields. Add `--pages 40` to search
further back. You can also open the resource page on data.gov.in, press the
API button and copy the id after `/resource/` in the URL. Paste it as
`resource_id:` in the feed's YAML file, then run
`run probe udyam-registrations`.

## Tests

```bat
.venv\Scripts\python.exe -m pytest -q
```

The tests use synthetic sample responses in `tests/samples/`, built from the
documented field lists, and a fake API, so they need no key and no network.

## Personal data

Some feeds can carry personal data. Udyam rows hold enterprise names and
addresses, and a sole proprietor's business name is often a person's own
name. For now we only flag it, we don't block on it:

- Keep real rows under `probe-output/` (git-ignored). Never commit them or
  paste them into an issue or pull request; tests use synthetic data.
- `report.md` shows one example value per column, so for Udyam it can show a
  real name or address. Check it before you share it.
- Claude Code flags personal data with a one-line `PI flag:` note when a
  change touches it. The rule is in `CLAUDE.md` and the
  `.claude/skills/personal-data-flag` skill.

The latest code audit is in `docs/audit/`.

## Notes

- API parameters used: `api-key`, `format=json`, `offset`, `limit`,
  `filters[field]`. `limit=0` asks for metadata and the total only; if a
  resource refuses that, the probe asks for one row instead.
- The `check` and `find` commands use the `/lists` catalogue endpoint, as the
  open-source `datagovindia` package does. It isn't in data.gov.in's own docs.
- On Windows, `run.bat` is a shortcut for `.venv\Scripts\python.exe -m pipeline`,
  so `run check` and `python -m pipeline check` do the same thing.
- Options: `--interval 2` for a slower pace, `--page-sizes 1000,2000` to try
  fewer sizes, `--timing-pages 5` to time more pages.
