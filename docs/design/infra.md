# Infrastructure design (first version)

Status: proposed, 18 December 2026; storage moved from Cloudflare R2 to S3 on
19 December 2026. Nothing is deployed yet. This is the plan the
`sst.config.ts` in this repo follows; change both together.

## In one paragraph

A small Python job runs once a day in AWS Lambda in Mumbai. It downloads one
data.gov.in feed in full, tidies it with DuckDB, and uploads Parquet, CSV and a
small JSON manifest to a public S3 bucket in the same region. SST describes all of it in
one TypeScript file, `sst.config.ts`. The job itself is the same Python CLI we
run on our laptops, so the Lambda is only a thin wrapper.

```mermaid
flowchart LR
    S["EventBridge Scheduler<br/>07:30 IST daily<br/>(SST CronV2)"] --> L
    subgraph AWS["AWS ap-south-1 (Mumbai)"]
        L["Lambda, Python 3.12<br/>functions/.../daily.py"] --> P["pipeline.publish<br/>(same code as the CLI)"]
        P --> D["DuckDB in /tmp<br/>types, NULLs, fetched_at"]
        SEC["SSM Parameter Store<br/>SecureString: data.gov.in key"] -. "read at run time" .-> L
        D --> F["Parquet + CSV + manifest"]
        F -- "Lambda's IAM role" --> B["S3 bucket<br/>dated copies + latest.*"]
    end
    P -- "HTTPS, 1 request/s" --> G["api.data.gov.in<br/>(answers Indian IPs only)"]
    B -- "public GET" --> U["Anyone: Excel, DuckDB,<br/>pandas, curl"]
    LAP["Laptop<br/>python -m pipeline publish"] -. "backfills, debugging" .-> B
```

## Decisions

| Question | Choice | Why |
|---|---|---|
| Server or serverless | **Serverless (Lambda)** | The job runs for about a minute a day and sits idle the rest. Lambda costs nothing at this size and there is no box to patch or watch. |
| Infra tool | **SST v4** (TypeScript config) | One file describes the whole setup. Roshan already used SST for the DCGAN site. The config is TypeScript, but all pipeline code stays Python, so Nikhil never has to touch it. |
| Account and stage | **AWS account `120221317545`, stage `prod`** | One account just for this project. `sst.config.ts` refuses to deploy with credentials for any other account (the AWS provider's `allowedAccountIds`, plus an early check with a clear message). `prod` is the only long-lived stage; any other stage is for trying things out and stays private. |
| Region | **AWS ap-south-1 (Mumbai)** | data.gov.in blocks requests from outside India, so the fetcher has to run on an Indian network. GitHub Actions runners are outside India and can't fetch. |
| Schedule | **Daily, 07:30 IST** (SST `CronV2` with `timezone: Asia/Kolkata`) | A daily snapshot is enough to start. Air quality changes hourly; moving to hourly is a one-line change (open question below). |
| Code shape | **Python CLI with a thin Lambda wrapper** | `python -m pipeline publish air-quality` does the work anywhere. `functions/src/ild_functions/daily.py` only reads settings and calls it. Bugs can be reproduced on a laptop. |
| Processing | **DuckDB** | Already used by the probe. Reads the API's JSON, gives each column a real type (number, date, timestamp, text), turns `NA` into NULL and writes Parquet and CSV, with no pandas. |
| Output format | **Parquet + CSV + JSON manifest** | Parquet for data tools, CSV (with a UTF-8 BOM) for Excel, manifest for row counts, column types and the credit line. |
| Storage | **S3 in ap-south-1** | Everything stays in one AWS account: the Lambda writes with its own IAM role (SST `link`), so there are no storage keys and no second provider. Downloads cost nothing until AWS's free 100 GB a month of data out is used up (see Cost). The bucket is created from `sst.config.ts`. |
| Public access | **Public read, `prod` stage only** (SST `access: "public"`) | Anyone can download a file by its address (`s3:GetObject`); nobody can list the bucket or change files. Other stages (`sst dev`, personal stages) stay private. |
| Tags | **Set once on the AWS provider** (`defaultTags` in `sst.config.ts`): `project: india-live`, `org: tactical-hacker` | Every AWS resource that supports tags gets them, with no per-resource code. SST adds `sst:app` and `sst:stage` next to them. See "Tags" below for what isn't covered. |
| Secret (data.gov.in key) | **SSM Parameter Store SecureString**, standard tier, AWS-managed `aws/ssm` key | Free, encrypted, and created by hand with the AWS CLI, so the value never passes through SST or its state. The Lambda reads it at run time with a role that may read only that one parameter, and keeps it for the life of the container. No customer-managed KMS key (that would cost about $1 a month and add a key policy to look after). |
| Lambda packaging | **zip, x86_64** | SST builds Python Lambdas from a uv workspace and installs Linux wheels for the Lambda runtime (manylinux_2_28 for Python 3.12) even when deploying from a Mac. DuckDB and boto3 fit well under the 250 MB unzipped limit. If that ever fails, switch to `python: { container: true }` (needs Docker). |

What we didn't pick:

- **Lightsail** (about $5 a month): easy cron and no time limit, but a server that is idle almost all day and needs updates and watching.
- **GitHub Actions**: free and simple, but its runners are outside India, so data.gov.in won't answer.
- **Supabase or another database**: nobody needs to query live; plain files are cheaper, faster and easier to download.
- **Cloudflare R2** (the first version of this design): no download fees at all, but it needs a Cloudflare account, an API token for SST and storage keys for the Lambda. At our size S3 costs the same (nothing) with less setup. R2 is the fallback if downloads grow; see Cost.

## Files in the bucket

```
air-quality/
  latest.parquet   latest.csv   latest.json          <- overwritten each run
  2026/12/18/air-quality-20261218T020000Z.parquet  <- dated copies, never overwritten
  2026/12/18/air-quality-20261218T020000Z.csv
  2026/12/18/air-quality-20261218T020000Z.json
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
- The daily job also stops if a feed has more than 200,000 rows (Udyam has 47 million).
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

At one feed a day, every part sits inside a free tier, so we expect about **$0 a
month**, and well under $1 with all public feeds. These are estimates from list
prices, not checked against a bill:

- Lambda: about 1 minute at 1 GB a day, roughly 2,000 GB-seconds a month (free tier: 400,000).
- EventBridge Scheduler: 30 invocations a month (free tier: 14 million).
- S3 storage: under 1 GB a year for air quality, a few US cents a month at most.
- S3 requests: 6 uploads a day, and downloads at fractions of a cent per thousand.
- Downloads (data out to the internet): AWS gives 100 GB a month free across the
  account. Air quality's `latest.csv` is well under 1 MB, so that covers well over
  100,000 downloads a month. After that it's roughly $0.11 per GB from Mumbai.

If downloads ever grow past the free 100 GB, move the files to Cloudflare R2,
which has no download fees. The upload code already takes an S3-compatible
endpoint (`S3_ENDPOINT_URL`), so the switch is mostly in `sst.config.ts`.
- CloudWatch Logs: a few KB a day.

## Open questions

1. **Does data.gov.in answer from AWS Mumbai?** It blocks non-Indian networks; it
   may also block cloud IP ranges. Check with one test run right after the first
   deploy. If it refuses, fall back to Lightsail in Mumbai or a laptop job.
2. **Hourly air quality?** The feed changes every hour. Hourly runs cost about the
   same (still free tier). Changing `schedule` to `rate(1 hour)` is enough.
3. **Custom domain** (for example `data.tacticalhacker...`) instead of the long S3
   address. Needs CloudFront (or Cloudflare in front) and a domain we own.
4. **Alerts**: a failed run today only shows in CloudWatch. An alarm on Lambda
   errors to email would tell us when a feed breaks.
5. **Which feed next?** Mandi prices (about 18,000 rows, daily) is the obvious second.
