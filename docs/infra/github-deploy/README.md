# Deploy from GitHub Actions: one-time AWS setup

The workflow `.github/workflows/deploy-and-story.yml` deploys the prod stage, runs the
air-quality job once and uploads the story page to the bucket. It signs in to AWS with
GitHub's OIDC: GitHub hands the run a short-lived token, AWS swaps it for temporary
credentials of one IAM role. No AWS keys are stored in GitHub.

Do these steps once, as an admin of AWS account `120221317545`, then once in GitHub.

## 1. AWS: let the account trust GitHub's tokens

Skip this if the account already has the provider `token.actions.githubusercontent.com`
(IAM > Identity providers).

```bash
aws iam create-open-id-connect-provider \
  --url https://token.actions.githubusercontent.com \
  --client-id-list sts.amazonaws.com \
  --tags Key=project,Value=india-live Key=org,Value=tactical-hacker
```

## 2. AWS: the deploy role

[`trust-policy.json`](trust-policy.json) lets only runs of **TacticalHacker/india-live-data**
that use the **prod** environment take this role. Forks, other repos and other
environments can't.

[`permissions-policy.json`](permissions-policy.json) gives the role what `sst deploy`
needs for this app and nothing account-wide: SST's own state and asset buckets and its
`/sst/` parameters, and resources whose names start with `india-live-data-prod-` (the
data bucket, where the story page also goes, the Lambda, its log group and its role).
It can't read the data.gov.in key in Parameter Store; only the Lambda can.

From the repo root:

```bash
aws iam create-role --role-name india-live-data-github-deploy \
  --assume-role-policy-document file://docs/infra/github-deploy/trust-policy.json \
  --max-session-duration 3600 \
  --tags Key=project,Value=india-live Key=org,Value=tactical-hacker

aws iam put-role-policy --role-name india-live-data-github-deploy \
  --policy-name sst-deploy-india-live-data-prod \
  --policy-document file://docs/infra/github-deploy/permissions-policy.json
```

The role's ARN is `arn:aws:iam::120221317545:role/india-live-data-github-deploy`.

If a run stops with `AccessDenied` on some action, add that one action (or resource)
to `permissions-policy.json`, run the `put-role-policy` command again, and commit the
change. SST may need an extra action on a first deploy that we couldn't test here.

## 3. GitHub: the prod environment

In the repo: **Settings > Environments > New environment**, name it `prod`.

- Add an **environment variable** `AWS_DEPLOY_ROLE_ARN` with the ARN above. It's not a
  secret (an ARN gives no access by itself), so a variable is fine.
- Optional but worth it, because any branch you pick deploys to prod:
  - **Required reviewers**: add yourself, so every run waits for your click.
  - **Deployment branches and tags**: limit to `main` if you only want main deployed.
    (Then the branch picker only works for main.)

## Run it

Actions tab > **Deploy and publish the story** > **Run workflow** > pick the branch
under "Use workflow from" > **Run workflow**. It:

1. checks the credentials are for account `120221317545`
2. runs `sst deploy --stage prod`
3. invokes the air-quality Lambda once and prints the end of its log
4. builds the story from the bucket's `air-quality/latest.parquet`
5. uploads `index.html`, `story.md` and `summary.json` to `stories/air-quality-today/`
   in the bucket, and puts the page's address in the run summary

Two runs never overlap: a second one waits for the first.
