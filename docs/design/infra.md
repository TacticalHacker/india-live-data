# Infrastructure design (first version)

Status: proposed 18 December 2026; storage moved from Cloudflare R2 to S3 on
19 December 2026; **first deployed to prod on 19 December 2026** (see "Deployed
resources"). This is the plan the `sst.config.ts` in this repo follows; change both
together. A one-page picture of the whole system is in `docs/architecture.html`.

## In one paragraph

A small Python job runs on a schedule in AWS Lambda in Mumbai, once per feed. It downloads one
data.gov.in feed in full, tidies it with DuckDB, and uploads Parquet, CSV and a
small JSON manifest to a public S3 bucket in the same region. SST describes all of it in
one TypeScript file, `sst.config.ts`. The job itself is the same Python CLI we
run on our laptops, so the Lambda is only a thin wrapper.

```mermaid
flowchart LR
    S["EventBridge Scheduler<br/>hourly or daily, per feed<br/>(SST CronV2)"] --> L
    subgraph AWS["AWS ap-south-1 (Mumbai)"]
        L["Lambda, Python 3.12<br/>functions/.../daily.py"] --> P["pipeline.publish<br/>(same code as the CLI)"]
        P --> D["DuckDB in /tmp<br/>types, NULLs, fetched_at"]
        SEC["SSM Parameter Store<br/>SecureString: data.gov.in key"] -. "read at run time" .-> L
        D --> F["Parquet + CSV + manifest"]
        F -- "Lambda's IAM role" --> B["S3 bucket<br/>dated copies + latest.*"]
    end
    P -- "HTTPS, 1 request/s" --> G["api.data.gov.in<br/>(answers Indian IPs only)"]
    B -- "public GET" --> U["Anyone: Excel, DuckDB,<br/>pandas, curl"]
    B -- "last latest.parquet" --> P
    GH["GitHub Actions:<br/>story page, freshness check"] <--> B
    LAP["Laptop<br/>python -m pipeline publish"] -. "backfills, debugging" .-> B
```

## Data flow in plain words

1. **Fetch (in AWS, Mumbai).** The Lambda asks data.gov.in for the whole feed, page by
   page, and publishes however many rows it returns (see "First real run").
2. **Tidy.** DuckDB gives each column a type, turns `NA` into empty, and adds
   `fetched_at`.
3. **Fill (air quality).** If the pull is missing stations, `latest.*` keeps their rows
   from the last 3 hours (see "Short pulls").
4. **Store.** Parquet, CSV and a JSON manifest go to the public S3 bucket, twice: a
   dated copy that is never changed, and `latest.*`, which each run replaces.
5. **Add to the day's file.** Feeds with a `natural_key` (air quality, mandi prices) also
   add their rows to `<feed>/days/YYYY-MM-DD.parquet` (see "Day files").
6. **Tell the story (anywhere).** `python -m stories.air_quality_today --bucket <bucket>`
   downloads `air-quality/latest.parquet` from the public bucket (no AWS login), works
   out the numbers, and writes one self-contained `index.html`. The page has no live
   link to S3: it shows what was true when the script last ran. The hourly job
   updates the data, not the page; the Story workflow rebuilds the page every morning.

## Decisions

| Question | Choice | Why |
|---|---|---|
| Server or serverless | **Serverless (Lambda)** | The job runs for about a minute a day and sits idle the rest. Lambda costs nothing at this size and there is no box to patch or watch. |
| Infra tool | **SST v4** (TypeScript config) | One file describes the whole setup. Roshan already used SST for the DCGAN site. The config is TypeScript, but all pipeline code stays Python, so Nikhil never has to touch it. |
| Account and stage | **AWS account `120221317545`, stage `prod`** | One account just for this project. `sst.config.ts` refuses to deploy with credentials for any other account (the AWS provider's `allowedAccountIds`, plus an early check with a clear message). `prod` is the only long-lived stage; any other stage is for trying things out and stays private. |
| Region | **AWS ap-south-1 (Mumbai)** | data.gov.in blocks requests from outside India, so the fetcher has to run on an Indian network. GitHub Actions runners are outside India and can't fetch. |
| Schedule | **Air quality hourly at :10; mandi prices daily at 21:40 IST; states and districts on Mondays at 06:20 and 06:25 IST** (SST `CronV2` with `timezone: Asia/Kolkata`) | Air quality changes every hour, and one run a day kept catching it half filled (see "Short pulls"). Mandi prices are for the current day, so they are fetched in the evening. |
| Code shape | **Python CLI with a thin Lambda wrapper** | `python -m pipeline publish air-quality` does the work anywhere. `functions/src/ild_functions/daily.py` only reads settings and calls it. Bugs can be reproduced on a laptop. |
| Processing | **DuckDB** | Already used by the probe. Reads the API's JSON, gives each column a real type (number, date, timestamp, text), turns `NA` into NULL and writes Parquet and CSV, with no pandas. |
| Output format | **Parquet + CSV + JSON manifest** | Parquet for data tools, CSV (with a UTF-8 BOM) for Excel, manifest for row counts, column types and the credit line. |
| Storage | **S3 in ap-south-1** | Everything stays in one AWS account: the Lambda writes with its own IAM role (SST `link`), so there are no storage keys and no second provider. Downloads cost nothing until AWS's free 100 GB a month of data out is used up (see Cost). The bucket is created from `sst.config.ts`. |
| Public access | **Public read, `prod` stage only** (SST `access: "public"`) | Anyone can download a file by its address (`s3:GetObject`); nobody can list the bucket or change files. Other stages (`sst dev`, personal stages) stay private. |
| Tags | **Set once on the AWS provider** (`defaultTags` in `sst.config.ts`): `project: india-live`, `org: tactical-hacker` | Every AWS resource that supports tags gets them, with no per-resource code. SST adds `sst:app` and `sst:stage` next to them. See "Tags" below for what isn't covered. |
| Secret (data.gov.in key) | **SSM Parameter Store SecureString**, standard tier, AWS-managed `aws/ssm` key | Free, encrypted, and created by hand with the AWS CLI, so the value never passes through SST or its state. The Lambda reads it at run time with a role that may read only that one parameter, and keeps it for the life of the container. No customer-managed KMS key (that would cost about $1 a month and add a key policy to look after). |
| Database | **None: plain files** | The product is files people download. A database (for example Postgres on Render, whose free tier expires after 30 days) would add cost and upkeep without helping anyone download data. |
| Deploys from GitHub | **Deploy** (by hand: tests, then `sst deploy`) and **Story** (every morning and by hand: build and upload the page) | Kept apart so each run is short and does one thing. The repo is public, so standard GitHub-hosted runner minutes are free. Runners are outside India, which is fine: they never call data.gov.in, only AWS and the public bucket. Setup: `docs/infra/github-deploy/`. |
| Lambda packaging | **zip, x86_64** | SST builds Python Lambdas from a uv workspace and installs Linux wheels for the Lambda runtime (manylinux_2_28 for Python 3.12) even when deploying from a Mac. DuckDB and boto3 fit well under the 250 MB unzipped limit. If that ever fails, switch to `python: { container: true }` (needs Docker). |

What we didn't pick:

- **Lightsail** (about $5 a month): easy cron and no time limit, but a server that is idle almost all day and needs updates and watching.
- **GitHub Actions for the fetch**: free and simple, but its runners are outside India, so data.gov.in won't answer. (Actions is fine for deploying and for the story page, which don't call data.gov.in.)
- **A Postgres database** (for example Render's free tier, which expires after 30 days): see "Database" above.
- **Supabase or another database**: nobody needs to query live; plain files are cheaper, faster and easier to download.
- **Cloudflare R2** (the first version of this design): no download fees at all, but it needs a Cloudflare account, an API token for SST and storage keys for the Lambda. At our size S3 costs the same (nothing) with less setup. R2 is the fallback if downloads grow; see Cost.

## Deployed resources (prod)

The names are set in `sst.config.ts` (`names`). The first deploy, on 19 December 2026, used
SST's generated names; everything was recreated with these on 20 December 2026.

| What | Name |
|---|---|
| Lambda (the `airQualityFunction` output) | `india-live-data-prod-air-quality` |
| Lambda for mandi prices (the `mandiPricesFunction` output) | `india-live-data-prod-mandi-prices` (from the next deploy) |
| Lambdas for the LGD lists | `india-live-data-prod-lgd-states`, `india-live-data-prod-lgd-districts` (from the next deploy) |
| S3 bucket (the `bucket` output) | `india-live-data` |
| API key parameter | `/india-live/prod/data-gov-in-api-key` |
| Newest air-quality CSV (`publicUrl`) | https://india-live-data.s3.ap-south-1.amazonaws.com/air-quality/latest.csv |
| Story page (after the Story workflow) | https://india-live-data.s3.ap-south-1.amazonaws.com/stories/air-quality-today/index.html |

## First real run (19 December 2026)

Roshan invoked the Lambda by hand between 22:04 and 22:27 IST. data.gov.in answered
from AWS Mumbai, so open question 1 is settled.

But the run published only 149 rows: 22 stations, all in Andhra Pradesh, all
stamped 21:00, where a full snapshot is about 4,000 rows across most states. The
job made one request, and the API's own `total` said 149 was everything, so the code
stopped as written. The most likely cause is that data.gov.in was refreshing the
feed at that moment (Andhra Pradesh is the first state in alphabetical order). We
can't prove that. PR 12 made the job refuse pulls under 2,000 rows, but on
20 December 2026 the API returned only 65 to 104 rows across two runs, so nothing was
published at all. The job now publishes however many rows the API returns, so `latest.*`
can be a partial copy. Each page's count and total go in the Lambda log, and the story
page shows a "Partial data" warning when the file covers few stations.

## Short pulls (25 December 2026)

The daily 07:30 IST runs explain it. Every one was partial:

| Run (07:30 IST) | Rows | Feed's own update time (IST) |
|---|---|---|
| 21 December | 5 | 19 December, 02:32 |
| 22 December | 1,777 | 07:14 |
| 23 December | 2,132 | 07:20 |
| 24 December | 1,234 | 07:27 |
| 25 December | 1,325 | 07:18 |

The file from 25 December has only Andhra Pradesh to Haryana: data.gov.in appears to
empty the feed at each refresh and refill it state by state, in alphabetical order.
The 19 and 20 December runs were at other times and were short too, so no minute of
the hour is known to be safe. Two changes:

- The job runs every hour, at :10, well after the refreshes seen above began.
- `latest.*` is filled: a station missing from the new pull keeps its rows from the
  previous `latest.parquet` if we fetched them within `stale_after` (3 hours). Each row
  keeps its own `last_update` and `fetched_at`, and the manifest says how many were kept
  (`rows_from_earlier_pulls`). Dated copies are never filled. If filling fails, the pull
  is published as it is.

If every hourly pull stops at the same state, later states still go missing. The story
page then shows its "Partial data" warning; try another minute.

## Day files

`<feed>/days/YYYY-MM-DD.parquet` holds every row seen on one day (the day we fetched it, in
India), each `natural_key` once. They exist because the trend stories need history, and the
dated copies can't serve it: their names contain the second of the run, and the public
can't list the bucket. A day file's address can be worked out from the date.

Each run downloads the day's file, adds its rows and uploads it again. If the download
fails for any reason other than "no such file", the run leaves the file alone, so an error
can't wipe a day. The next run that day adds its own rows as usual.

## Files in the bucket

```
air-quality/
  latest.parquet   latest.csv   latest.json          <- overwritten each run
  2026/12/18/air-quality-20261218T020000Z.parquet  <- dated copies, never overwritten
  2026/12/18/air-quality-20261218T020000Z.csv
  2026/12/18/air-quality-20261218T020000Z.json
  days/2026-12-26.parquet                          <- everything seen that day, updated by each run
stories/
  air-quality-today/index.html  story.md  summary.json   <- the story pages (Story workflow)
  air-quality-week/index.html   summary.json
  mandi-prices-month/index.html summary.json
```

Dated copies are uploaded first and `latest.*` last, so `latest` never points at
a half-finished run. `latest.*` gets a short cache time (5 minutes).

Each row gets a `fetched_at` column (UTC). Values are as published, with types
parsed; nothing is renamed or dropped.

## Credit and licence

data.gov.in data is published under the Government Open Data License - India
(GODL), which asks for the provider, source, licence and a link to the data. Every
run writes this credit line into the manifest (`credit`) and into the Parquet
file's metadata (`source`, `licence`). The CSV stays a plain table, so its credit
is in the manifest next to it. Example:

> Source: Central Pollution Control Board (CPCB), "Real-time Air Quality Index from
> various locations", Open Government Data Platform India (data.gov.in),
> https://api.data.gov.in/resource/3b01bcb8-0b14-4abf-b6f2-c1bfd384ba69. Licence:
> Government Open Data License - India (GODL), ...

## Personal data

Udyam rows hold enterprise names and addresses, and a sole proprietor's business
name is often a person's name. GODL also doesn't cover personal information. So:

- `feeds/udyam-registrations.yaml` has `public: false`, and `pipeline.publish`
  refuses any such feed before making a single request. It can't reach the bucket.
- The job also stops if a feed has more than 200,000 rows (Udyam has 47 million).
- Air quality (station readings) and mandi prices (market prices) hold no personal
  data, so they are the first feeds to publish.

## Secrets

| Secret | Where it lives | How it's set |
|---|---|---|
| data.gov.in API key | SSM Parameter Store, `/india-live/<stage>/data-gov-in-api-key` (prod: `/india-live/prod/data-gov-in-api-key`), SecureString, standard tier, encrypted with the AWS-managed `aws/ssm` key | `aws ssm put-parameter` (README step 3), tagged like everything else |
| AWS credentials | the deployer's AWS profile for account `120221317545` | used by SST to deploy; other accounts are refused |

Neither is ever committed, and the API key never appears in SST's state, the
Lambda's environment variables or the console: the Lambda gets only the
parameter's name (`DATAGOV_API_KEY_PARAM`) and calls `ssm:GetParameter` with
decryption at run time. Its IAM policy allows that one parameter ARN and nothing
else in Parameter Store. The AWS-managed `aws/ssm` key lets any role in the account
that may read the parameter decrypt it through SSM, so no KMS permission is needed.
The key is cached in memory per Lambda container, so a warm run doesn't read it
again; a changed key is picked up on the next cold start.

There are no storage keys either: the Lambda writes to S3 with its own IAM role,
which SST's `link` limits to this bucket.

## Tags

Every AWS resource the app creates should carry `project: india-live` and
`org: tactical-hacker`. They are defined once, in `TAGS` at the top of
`sst.config.ts`, and passed to the AWS provider as `defaultTags`, so new resources
get them without any extra code. SST merges in its own `sst:app` and `sst:stage`.

Tagged: the S3 bucket, the Lambda function, its IAM roles, its CloudWatch log
group, and the EventBridge Scheduler schedule group.

Not tagged, and why:

- **EventBridge Scheduler schedules** can't hold tags at all. Ours sit in a schedule
  group of our own (`Schedules`), which is tagged, instead of AWS's `default` group.
- **Parts of resources that aren't resources in their own right**: the bucket policy,
  public access block and CORS settings, IAM inline policies, and the files in the
  bucket (S3 object tags are separate and not needed here).
- **The Parameter Store parameter** isn't created by SST, so README step 3 tags it
  in the `put-parameter` command.
- **SST's own bootstrap resources**: the state bucket and asset bucket, and the
  `/sst/...` parameters SST keeps in Parameter Store. SST creates these once per
  account and region before our config runs, so `defaultTags` doesn't reach them.
  They can be tagged by hand once if needed.

SST v3 and later don't use CloudFormation: SST drives Pulumi, which calls the AWS
APIs directly, so there are no CloudFormation stacks. What was deployed is recorded
in SST's state, a file in that state bucket in our account.

## Backfills and big jobs

Lambda stops at 15 minutes, and the job is set to 5. Anything big runs on a laptop
in India with the same command:

```bash
python -m pipeline publish mandi-prices --upload --max-rows 500000
```

Note that data.gov.in only serves current data, so there is no history to backfill
for most feeds; our history starts with the first run.

## Cost (estimate)

Compute sits inside the free tiers; storage and requests cost a few US cents, so we expect
well under **$1 a month** for all four feeds. These are estimates from list
prices, not checked against a bill:

- Lambda: about 1 minute at 1 GB per run, roughly 45,000 GB-seconds a month (free tier: 400,000).
- EventBridge Scheduler: about 760 invocations a month (free tier: 14 million).
- S3 storage: up to about 8 GB a year for hourly air quality (a full CSV is under 1 MB), roughly
  $0.20 a month after a year.
- S3 requests: about 180 uploads a day (2 to 3 US cents a month), and downloads at fractions of a cent per thousand.
- Downloads (data out to the internet): AWS gives 100 GB a month free across the
  account. Air quality's `latest.csv` is well under 1 MB, so that covers well over
  100,000 downloads a month. After that it's roughly $0.11 per GB from Mumbai.

- CloudWatch Logs: a few KB a day.
- GitHub Actions: free, because the repo is public (standard GitHub-hosted runners).

**Why S3 and not R2 (decided 19 December 2026).** All public feeds together are up to
about 10 GB a year of files, so storage costs next to
nothing on either. The difference is downloads: S3 gives 100 GB a month free, then
roughly $0.11 per GB from Mumbai; R2 never charges for downloads. At our size both
cost about $0, and S3 needs no second provider, no API token and no storage keys.
If downloads ever grow past the free 100 GB, move the files to Cloudflare R2. The
upload code already takes an S3-compatible endpoint (`S3_ENDPOINT_URL`), so the
switch is mostly in `sst.config.ts`. All prices here are list-price estimates.

**Later, maybe:** a mirror of the files on Hugging Face Datasets, so people find them
where they already look for data. Not needed to run anything.

## Open questions

1. ~~**Does data.gov.in answer from AWS Mumbai?**~~ **Answered 19 December 2026: yes.**
   The first manual run from the Lambda in Mumbai got a reply (see "First real run").
2. ~~**Hourly air quality?**~~ **Yes, since 25 December 2026** (see "Short pulls").
3. **Custom domain** (for example `data.tacticalhacker...`) instead of the long S3
   address. Needs CloudFront (or Cloudflare in front) and a domain we own.
4. ~~**Alerts**~~ The "Check published data" workflow opens a GitHub issue when a
   published file is older than its feed's `stale_after`. It runs once a day, so a break
   can take a day to show. An AWS alarm would be faster but needs an email address and
   more rights for the deploy role.
5. ~~**Which feed next?**~~ Mandi prices, daily at 21:40 IST. We haven't yet checked that
   the day's prices are complete by then. The LGD lists of states and districts are
   published weekly. Udyam stays private.
