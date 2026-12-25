# India Live Data: feed probe (milestone M0)

## Why this repo

India's government publishes a lot of useful live data on
[data.gov.in](https://data.gov.in): air pollution levels, crop prices at
markets, new businesses registering, and lists of states and districts. But it
is hard to use. You need an API key, the site is slow and often fails, it
blocks people outside India, and it only shows today's numbers, so yesterday's
are gone.

This repo will be a free mirror of that data. Every day it will download the
data, tidy it up, and publish plain files that anyone can download and open in
Excel or a data tool, with no sign-up. Because it keeps a copy of each day, it
also builds up a history that nobody else keeps, for questions like "how did
onion prices move this month?" or "which city's air got worse this week?"

So far it can test whether each feed can be fetched and save samples, and
publish one feed (air quality) as Parquet and CSV. The daily job that does this
runs in AWS Mumbai (first deployed 19 December 2026): see
[Deploy the daily job](#deploy-the-daily-job). A first data story,
[Air quality today](stories/air_quality_today/README.md), turns that file into a
readable page.

## The probe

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

| Feed | Config | Rows (probe, 18 Dec 2026) |
|---|---|---|
| Real-time air quality (CPCB) | `feeds/air-quality.yaml` | 3,997 |
| Mandi prices, current daily (Agmarknet) | `feeds/mandi-prices.yaml` | 17,598 |
| Udyam new registrations | `feeds/udyam-registrations.yaml` | 47,223,815 |
| LGD states | `feeds/lgd-states.yaml` | 36 |
| LGD districts | `feeds/lgd-districts.yaml` | 785 |

Every feed has its resource id. A feed whose `resource_id` is not set is
skipped.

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

## Setup on a Mac

```bash
cd ~/path/to/india-live-data
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
```

That's all the story needs, because it reads the public bucket. To invoke the
Lambda from the terminal you also need the AWS CLI (`brew install awscli`) and a
profile for account `120221317545` (see [Deploy the daily job](#deploy-the-daily-job)).
To run the probe or a local publish, add your key to `.env` as above and stay on an
Indian network.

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
  Text that Excel would run as a formula (starting with `=`, `+`, `-` or `@`) gets
  a `'` in front.
- `publish`: downloads whole feeds and writes `<feed>.parquet`, `<feed>.csv` and
  `<feed>.json` (row count, column types, credit line) under `publish-output/`.
  Add `--upload` to copy them to the public S3 bucket. This is the daily job; the
  Lambda runs the same code. Feeds marked `public: false` (Udyam) are refused.
  It publishes however many rows the API returns. That can be only part of a feed
  while data.gov.in refreshes it, and `latest.*` is replaced either way; the log
  shows each page's row count and the API's total.

Two feeds take about 16 requests, so a probe run takes a minute or two.
Results go to `probe-output/<run time>/`:

- `report.md`: the summary to read (and to share; it never contains your key)
- `report.json`: everything measured
- `raw/<feed>/sample.jsonl.gz`: the largest good page, exactly as received
- `probe-output/probe.duckdb`: every run, for comparing over time

Keep `raw/` private. The Udyam sample can hold enterprise names and addresses.

## Find a resource id for a new feed

```bat
run find udyam
run find local government directory
```

`find` searches the data.gov.in catalogue by title words, newest updates first,
and prints each match's resource id and fields. Add `--pages 40` to search
further back. You can also open the resource page on data.gov.in, press the
API button and copy the id after `/resource/` in the URL. Paste it as
`resource_id:` in the feed's YAML file, then probe it, for example
`run probe udyam-registrations`.

## Deploy the daily job

The daily job runs in AWS Lambda in Mumbai and publishes to a public S3 bucket in
the same region. The design and the reasons are in
[docs/design/infra.md](docs/design/infra.md); the setup is in `sst.config.ts`.
Deploying is a manual step: nothing deploys on push.

There is one stage, `prod`, in AWS account `120221317545`. Every command below
passes `--stage prod`.

You need, on the machine you deploy from:

- Node.js 20 or newer and pnpm (or npm)
- [uv](https://docs.astral.sh/uv/), which SST uses to package the Python Lambda
- An AWS profile for the india-live-data AWS account, `120221317545`, that can deploy
  to ap-south-1. `sst deploy` and `sst diff` stop before creating any of the app's
  resources if your credentials are for another account. The `aws ssm` command in
  step 3 has no such check, so confirm the account first (step 1).

No storage keys are needed: the Lambda writes to the bucket with its own IAM role.

1. Pick the AWS profile and check it is the right account:

   ```bash
   export AWS_PROFILE=...                   # profile for account 120221317545
   aws sts get-caller-identity              # "Account" must be 120221317545
   ```

2. Install SST and lock the Python workspace (commit `uv.lock` and the lockfile):

   ```bash
   pnpm install
   uv lock
   ```

3. Store the data.gov.in key in SSM Parameter Store as a SecureString. It is
   encrypted with the AWS-managed `aws/ssm` key (no KMS key of our own, no extra
   cost) and never written to the repo or to SST's state. `read -s` keeps the key
   out of your shell history:

   ```bash
   read -rs DATAGOV_KEY                     # paste the key, press Enter
   aws ssm put-parameter --region ap-south-1 \
     --name /india-live/prod/data-gov-in-api-key \
     --type SecureString --tier Standard --value "$DATAGOV_KEY" \
     --tags Key=project,Value=india-live Key=org,Value=tactical-hacker
   unset DATAGOV_KEY
   ```

   To change the key later, run the same command with `--overwrite` and without
   `--tags` (AWS doesn't allow both). The Lambda picks up the new key the next time
   it starts cold.

4. Check what will be created, then deploy:

   ```bash
   pnpm run diff      # sst diff --stage prod
   pnpm run deploy    # sst deploy --stage prod
   ```

   This creates the S3 bucket (anyone can download its files; nobody can list or
   change them), the Lambda and its daily 07:30 IST schedule. The `publicUrl`
   output is the address of the newest air-quality CSV. Every resource gets the
   tags `project: india-live` and `org: tactical-hacker` (set once in
   `sst.config.ts`, see the design doc).

5. Run it once by hand instead of waiting for 07:30. In the AWS console, open the
   Lambda named in the `airQualityFunction` output, and test it with the event
   `{"feed": "air-quality"}`. Or from a terminal:

   ```bash
   aws lambda invoke --region ap-south-1 \
     --function-name <airQualityFunction output> \
     --cli-binary-format raw-in-base64-out \
     --payload '{"feed": "air-quality"}' out.json
   cat out.json      # rows fetched and files uploaded
   ```

   data.gov.in does answer from AWS Mumbai (checked on the first run, 19 December
   2026). The names SST gave the prod resources on that first deploy are listed in
   [docs/design/infra.md](docs/design/infra.md#deployed-resources-prod).

Files are at `https://<bucket>.s3.ap-south-1.amazonaws.com/<feed>/latest.csv`
(and `.parquet`, `.json`), with dated copies under `<feed>/YYYY/MM/DD/`.

To run the same job from your laptop (on an Indian network), use the same AWS
profile and add `--upload`:

```bash
export DATA_BUCKET=<bucket output>
python -m pipeline publish air-quality --upload
```

### Deploy from GitHub Actions

Two workflows can be started by hand from the Actions tab:

- **Deploy**: runs the tests, then `sst deploy --stage prod`. Only `main` can be deployed.
- **Build and publish the story**: builds the air-quality story from the bucket's
  newest file and uploads it to
  `https://<bucket>.s3.ap-south-1.amazonaws.com/stories/air-quality-today/index.html`.

Invoke the Lambda yourself in between. Both need a one-time AWS and GitHub setup:
[docs/infra/github-deploy/](docs/infra/github-deploy/README.md).

## Data stories

`stories/` turns a published feed into a short page people can read. The first
one, [Air quality today](stories/air_quality_today/README.md), answers "who is
breathing the worst air right now, and what is causing it?" from the air-quality
file the daily job publishes:

```bash
python -m stories.air_quality_today --bucket <bucket>   # from the deployed job's latest file
python -m stories.air_quality_today                     # or after `python -m pipeline publish air-quality`
```

It writes `publish-output/stories/air-quality-today/index.html`, one self-contained
page. It shows the data as it was when the script ran; the daily job updates the
data, not the page, so rebuild it to refresh. To share it, send the file, or upload it
to the public bucket (the Story workflow does this) and share
`https://<bucket>.s3.ap-south-1.amazonaws.com/stories/air-quality-today/index.html`.
See [stories/README.md](stories/README.md).

## Tests

```bat
.venv\Scripts\python.exe -m pytest -q
```

The tests use synthetic sample responses in `tests/samples/`, built from the
documented field lists, and a fake API, so they need no key and no network.
GitHub runs them on every pull request (`.github/workflows/tests.yml`).

## Personal data

Some feeds can carry personal data. Udyam rows hold enterprise names and
addresses, and a sole proprietor's business name is often a person's own
name. For now we only flag it, we don't block on it:

- Keep real rows under `probe-output/` (git-ignored). Never commit them or
  paste them into an issue or pull request; tests use synthetic data.
- `report.md`, `report.json` and `probe.duckdb` keep one example value per column,
  except for feeds marked `public: false` (Udyam) and resource ids not in `feeds/`.
  Files from probe runs before 25 December 2026 can still hold a real Udyam name or
  address: check them before you share them, or delete them.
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
