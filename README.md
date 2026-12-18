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
errors with backoff, and reads your API key only from an environment variable.

## Feeds

| Feed | Config | Resource id |
|---|---|---|
| Real-time air quality (CPCB) | `feeds/air-quality.yaml` | set, from the plan |
| Mandi prices, current daily (Agmarknet) | `feeds/mandi-prices.yaml` | set, the id other projects use; the probe confirms it |
| Udyam new registrations | `feeds/udyam-registrations.yaml` | **TODO**, find it with `find` below |
| LGD states | `feeds/lgd-states.yaml` | **TODO** |
| LGD districts | `feeds/lgd-districts.yaml` | **TODO** |

Feeds marked TODO are skipped until you fill in the id.

## Setup in WSL (Ubuntu)

1. Clone the repo. From WSL your Windows folder `C:\_NIKHIL\CODE\india-live-data` is
   `/mnt/c/_NIKHIL/CODE/india-live-data`:

   ```bash
   git clone https://github.com/TacticalHacker/india-live-data.git /mnt/c/_NIKHIL/CODE/india-live-data
   cd /mnt/c/_NIKHIL/CODE/india-live-data
   ```

2. Make a Python environment and install the packages:

   ```bash
   sudo apt update && sudo apt install -y python3-venv git
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements-dev.txt
   ```

   Run `source .venv/bin/activate` again whenever you open a new terminal.

3. Check that your PC can reach the API. This needs no key:

   ```bash
   python -m pipeline check
   ```

   `OK catalogue (no key)` means the API answers from your network. A timeout
   or refused connection usually means a VPN or a non-Indian network is in the way.

## Set your API key

Get a key from your data.gov.in account (sign in, open your account page and
generate the API key there). Then set it for this terminal without saving it in your
shell history:

```bash
read -rsp "data.gov.in API key: " DATAGOV_API_KEY && export DATAGOV_API_KEY && echo
```

To keep it across terminals, save it in a file only you can read:

```bash
mkdir -p ~/.config/india-live-data
read -rsp "data.gov.in API key: " K && printf 'export DATAGOV_API_KEY=%s\n' "$K" > ~/.config/india-live-data/env && unset K && echo
chmod 600 ~/.config/india-live-data/env
source ~/.config/india-live-data/env
```

Never commit the key. `.env` and `probe-output/` are already in `.gitignore`.

## Run the probe

```bash
python -m pipeline probe                    # every feed with an id
python -m pipeline probe air-quality        # one feed
python -m pipeline probe <resource-id>      # any data.gov.in resource
```

Two feeds take about 16 requests, so a minute or two. Results go to
`probe-output/<run time>/`:

- `report.md`: the summary to read (and to share; it never contains your key)
- `report.json`: everything measured
- `raw/<feed>/sample.jsonl.gz`: the largest good page, exactly as received
- `probe-output/probe.duckdb`: every run, for comparing over time

Keep `raw/` private. The Udyam sample can hold enterprise names and addresses.

## Fill in the missing ids

```bash
python -m pipeline find udyam
python -m pipeline find local government directory
```

`find` searches the data.gov.in catalogue by title words, newest updates first,
and prints each match's resource id and fields. Add `--pages 40` to search
further back. You can also open the resource page on data.gov.in, press the
API button and copy the id after `/resource/` in the URL. Paste it as
`resource_id:` in the feed's YAML file, then run
`python -m pipeline probe udyam-registrations`.

## Tests

```bash
python -m pytest -q
```

The tests use synthetic sample responses in `tests/samples/`, built from the
documented field lists, and a fake API, so they need no key and no network.

## Notes

- API parameters used: `api-key`, `format=json`, `offset`, `limit`,
  `filters[field]`. `limit=0` asks for metadata and the total only; if a
  resource refuses that, the probe asks for one row instead.
- The `check` and `find` commands use the `/lists` catalogue endpoint, as the
  open-source `datagovindia` package does. It isn't in data.gov.in's own docs.
- Options: `--interval 2` for a slower pace, `--page-sizes 1000,2000` to try
  fewer sizes, `--timing-pages 5` to time more pages.
