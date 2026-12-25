# GitHub Actions: one-time AWS and GitHub setup

There are two workflows that use AWS. Deploy is started by hand from the Actions tab;
the story also runs every morning:

| Workflow | File | What it does | GitHub environment | AWS role |
|---|---|---|---|---|
| **Deploy** | `.github/workflows/deploy.yml` | the tests, then `sst deploy --stage prod` | `prod` | `india-live-data-github-deploy` |
| **Build and publish the story** | `.github/workflows/story.yml` | reads `air-quality/latest.parquet` from the public bucket, builds the story, uploads `index.html`, `story.md` and `summary.json` to `stories/air-quality-today/` | `story` | `india-live-data-github-story` |

Neither runs the Lambdas: they run on their own schedule, or you invoke one yourself (AWS
console, test event `{"feed": "air-quality"}`).

Both sign in to AWS with GitHub's OIDC: GitHub hands the run a short-lived token, and
AWS swaps it for temporary credentials of one IAM role. No AWS keys are stored in
GitHub. Each role trusts only one environment of **TacticalHacker/india-live-data**,
so forks, other repos and the other workflow can't use it.

The trust policies use GitHub's immutable subject: the owner and repo by name and
numeric id (`repo:TacticalHacker@35533398/india-live-data@1502134866:environment:prod`).
The plain `repo:TacticalHacker/india-live-data:...` form is refused with
"Not authorized to perform sts:AssumeRoleWithWebIdentity". If the repo is ever
recreated the ids change; read the new prefix with
`gh api repos/TacticalHacker/india-live-data/actions/oidc/customization/sub`.

Do steps 1 and 2 once, as an admin of AWS account `120221317545`, then step 3 in
GitHub. Run the commands from the repo root.

## 1. AWS: let the account trust GitHub's tokens

Skip this if the account already has the provider `token.actions.githubusercontent.com`
(IAM > Identity providers). An account can only have one, shared by every repo that
deploys to it.

```bash
aws iam create-open-id-connect-provider \
  --url https://token.actions.githubusercontent.com \
  --client-id-list sts.amazonaws.com \
  --tags Key=project,Value=india-live Key=org,Value=tactical-hacker
```

## 2. AWS: the two roles

**Deploy role.** [`deploy-permissions-policy.json`](deploy-permissions-policy.json)
gives what `sst deploy` needs for this app and nothing account-wide: SST's own state
and asset buckets and its `/sst/` parameters, the data bucket `india-live-data`, and
resources whose names start with `india-live-data-prod-` (the Lambda, its log group and
the roles), plus the schedule. These match the names in `sst.config.ts`. It can't read the data.gov.in key in Parameter Store; only the Lambda can.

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
  Under **Deployment branches and tags**, allow only `main`: a run from any other
  branch is then refused. Optional: add yourself under **Required reviewers**, so
  every deploy waits for your click.
- **`story`**: add two environment variables:
  - `AWS_STORY_ROLE_ARN` = `arn:aws:iam::120221317545:role/india-live-data-github-story`
  - `DATA_BUCKET` = the `bucket` output of `sst deploy` (today
    `india-live-data`)

ARNs and bucket names give no access by themselves, so variables are fine; no secrets
are needed.

## Run them

1. Actions > **Deploy** > Run workflow > `main`. The run summary lists SST's
   outputs (bucket, Lambda name).
2. Wait for the next hourly run, or invoke the air-quality Lambda yourself with
   `{"feed": "air-quality"}`.
3. Actions > **Build and publish the story** > Run workflow. The run summary shows the
   page address,
   `https://<bucket>.s3.ap-south-1.amazonaws.com/stories/air-quality-today/index.html`,
   and the page's data checks (for example a "Partial data" warning).

Each workflow runs one at a time: a second run waits for the first.
