# GitHub Actions: one-time AWS and GitHub setup

There are two workflows, both started by hand from the Actions tab:

| Workflow | File | What it does | GitHub environment | AWS role |
|---|---|---|---|---|
| **Deploy** | `.github/workflows/deploy.yml` | `sst deploy --stage prod`, nothing else | `prod` | `india-live-data-github-deploy` |
| **Build and publish the story** | `.github/workflows/story.yml` | reads `air-quality/latest.parquet` from the public bucket, builds the story, uploads `index.html`, `story.md` and `summary.json` to `stories/air-quality-today/` | `story` | `india-live-data-github-story` |

Neither runs the Lambda: you invoke it yourself in between (AWS console, test event
`{"feed": "air-quality"}`).

Both sign in to AWS with GitHub's OIDC: GitHub hands the run a short-lived token, and
AWS swaps it for temporary credentials of one IAM role. No AWS keys are stored in
GitHub. Each role trusts only one environment of **TacticalHacker/india-live-data**,
so forks, other repos and the other workflow can't use it.

Do steps 1 and 2 once, as an admin of AWS account `120221317545`, then step 3 in
GitHub. Run the commands from the repo root.

## 1. AWS: let the account trust GitHub's tokens

Skip this if the account already has the provider `token.actions.githubusercontent.com`
(IAM > Identity providers).

```bash
aws iam create-open-id-connect-provider \
  --url https://token.actions.githubusercontent.com \
  --client-id-list sts.amazonaws.com \
  --tags Key=project,Value=india-live Key=org,Value=tactical-hacker
```

## 2. AWS: the two roles

**Deploy role.** [`deploy-permissions-policy.json`](deploy-permissions-policy.json)
gives what `sst deploy` needs for this app and nothing account-wide: SST's own state
and asset buckets and its `/sst/` parameters, and resources whose names start with
`india-live-data-prod-` (the data bucket, the Lambda, its log group and its role, plus
the schedule). It can't read the data.gov.in key in Parameter Store; only the Lambda can.

```bash
aws iam create-role --role-name india-live-data-github-deploy \
  --assume-role-policy-document file://docs/infra/github-deploy/deploy-trust-policy.json \
  --tags Key=project,Value=india-live Key=org,Value=tactical-hacker
aws iam put-role-policy --role-name india-live-data-github-deploy \
  --policy-name sst-deploy-india-live-data-prod \
  --policy-document file://docs/infra/github-deploy/deploy-permissions-policy.json
```

**Story role.** [`story-permissions-policy.json`](story-permissions-policy.json) allows
one thing: writing files under `stories/` in the data bucket. Reading the data needs no
permission, because the bucket's files are public.

```bash
aws iam create-role --role-name india-live-data-github-story \
  --assume-role-policy-document file://docs/infra/github-deploy/story-trust-policy.json \
  --tags Key=project,Value=india-live Key=org,Value=tactical-hacker
aws iam put-role-policy --role-name india-live-data-github-story \
  --policy-name write-story-pages \
  --policy-document file://docs/infra/github-deploy/story-permissions-policy.json
```

If a deploy stops with `AccessDenied` on some action, add that one action (or
resource) to `deploy-permissions-policy.json`, run its `put-role-policy` command
again, and commit the change. SST may need an extra action on a first deploy that we
couldn't test here.

## 3. GitHub: two environments

In the repo: **Settings > Environments > New environment**.

- **`prod`**: add the environment variable `AWS_DEPLOY_ROLE_ARN` =
  `arn:aws:iam::120221317545:role/india-live-data-github-deploy`.
  Worth adding, because any branch you pick deploys to prod:
  - **Required reviewers**: add yourself, so every deploy waits for your click.
  - **Deployment branches and tags**: limit to `main` if you only want main deployed
    (then the branch picker only works for main).
- **`story`**: add two environment variables:
  - `AWS_STORY_ROLE_ARN` = `arn:aws:iam::120221317545:role/india-live-data-github-story`
  - `DATA_BUCKET` = the `bucket` output of `sst deploy` (today
    `india-live-data-prod-databucket-bbcczkvh`)

ARNs and bucket names give no access by themselves, so variables are fine; no secrets
are needed.

## Run them

1. Actions > **Deploy** > Run workflow > pick the branch. The run summary lists SST's
   outputs (bucket, Lambda name).
2. Invoke the air-quality Lambda yourself with `{"feed": "air-quality"}`.
3. Actions > **Build and publish the story** > Run workflow. The run summary shows the
   page address,
   `https://<bucket>.s3.ap-south-1.amazonaws.com/stories/air-quality-today/index.html`,
   and the page's data checks (for example a "Partial data" warning).

Each workflow runs one at a time: a second run waits for the first.
