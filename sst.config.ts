/// <reference path="./.sst/platform/config.d.ts" />

/**
 * india-live-data infrastructure. The design and the reasons behind it are in
 * docs/design/infra.md; the deploy steps are in README.md.
 *
 * - A daily Cron in AWS Mumbai (ap-south-1) starts a Python Lambda, because
 *   api.data.gov.in only answers from Indian networks.
 * - The Lambda runs `pipeline.publish` for one feed and uploads Parquet, CSV
 *   and a JSON manifest to a Cloudflare R2 bucket (no download fees).
 * - Secrets are SST secrets, set with `npx sst secret set`; never in git.
 *
 * Nothing here is deployed until someone runs `npx sst deploy --stage prod`.
 *
 * Deploys only go to the india-live-data AWS account (AWS_ACCOUNT_ID below):
 * the AWS provider refuses any other account, and run() checks it first with
 * a clear message.
 */

// The india-live-data AWS account. Not a secret: an account id alone gives no access.
const AWS_ACCOUNT_ID = "385276821628";
// The one long-lived stage. Other stages (`sst dev`, personal stages) are for trying
// things out and stay private.
const PROD_STAGE = "prod";

export default $config({
  app(input) {
    return {
      name: "india-live-data",
      // Keep the bucket and its files if the prod stage is ever removed.
      removal: input?.stage === PROD_STAGE ? "retain" : "remove",
      protect: input?.stage === PROD_STAGE,
      home: "aws",
      providers: {
        aws: { region: "ap-south-1", allowedAccountIds: [AWS_ACCOUNT_ID] },
        // The same provider version SST's own Cloudflare components use.
        cloudflare: "6.15.0",
      },
    };
  },
  async run() {
    // Fail early, before creating any of the app's resources, if the AWS credentials are
    // for another account. (SST's own state storage is set up before this runs.)
    const caller = await aws.getCallerIdentity({});
    if (caller.accountId !== AWS_ACCOUNT_ID) {
      throw new Error(
        `These AWS credentials are for account ${caller.accountId}, but india-live-data ` +
          `deploys only to ${AWS_ACCOUNT_ID}. Switch AWS_PROFILE and try again.`,
      );
    }

    const accountId = process.env.CLOUDFLARE_DEFAULT_ACCOUNT_ID;
    if (!accountId) {
      throw new Error(
        "Set CLOUDFLARE_DEFAULT_ACCOUNT_ID (and CLOUDFLARE_API_TOKEN) before deploying. See README.md.",
      );
    }
    const isProd = $app.stage === PROD_STAGE;

    // --- Secrets: `npx sst secret set <Name> <value> --stage <stage>` -------------
    const datagovApiKey = new sst.Secret("DatagovApiKey");
    // An R2 API token (Object Read & Write, this bucket only). R2 speaks the S3 API,
    // so the Lambda uploads with boto3 using these.
    const r2AccessKeyId = new sst.Secret("R2AccessKeyId");
    const r2SecretAccessKey = new sst.Secret("R2SecretAccessKey");

    // --- Storage: public files on Cloudflare R2 ----------------------------------
    const bucket = new sst.cloudflare.Bucket("Data", {
      transform: {
        // Store the data near Mumbai. Only honoured when the bucket is first created.
        bucket: { location: "apac" },
      },
    });

    // Public read access through Cloudflare's r2.dev address, for the prod stage only.
    // r2.dev is rate limited and meant for light use; a custom domain is the next
    // step (open question in docs/design/infra.md).
    const publicDomain = isProd
      ? new cloudflare.R2ManagedDomain("DataPublicUrl", {
          accountId,
          bucketName: bucket.name,
          enabled: true,
        })
      : undefined;

    // --- Daily job ------------------------------------------------------------------
    // One Cron per feed. Start with air quality: small (about 4,000 rows), no
    // personal data. Add a feed by copying this block with another event.feed.
    const airQuality = new sst.aws.CronV2("AirQualityDaily", {
      schedule: "cron(30 7 * * ? *)", // 07:30 every day
      timezone: "Asia/Kolkata",
      event: { feed: "air-quality" },
      retries: 1,
      function: {
        handler: "functions/src/ild_functions/daily.handler",
        runtime: "python3.12",
        architecture: "x86_64",
        timeout: "5 minutes",
        memory: "1024 MB",
        environment: {
          DATAGOV_API_KEY: datagovApiKey.value,
          R2_BUCKET: bucket.name,
          R2_ACCOUNT_ID: accountId,
          R2_ACCESS_KEY_ID: r2AccessKeyId.value,
          R2_SECRET_ACCESS_KEY: r2SecretAccessKey.value,
        },
      },
    });

    return {
      bucket: bucket.name,
      publicUrl: publicDomain ? $interpolate`https://${publicDomain.domain}` : "private (not the prod stage)",
      airQualityFunction: airQuality.nodes.function.name,
    };
  },
});
