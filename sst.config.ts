/// <reference path="./.sst/platform/config.d.ts" />

/**
 * india-live-data infrastructure. The design and the reasons behind it are in
 * docs/design/infra.md; the deploy steps are in README.md.
 *
 * - A daily Cron in AWS Mumbai (ap-south-1) starts a Python Lambda, because
 *   api.data.gov.in only answers from Indian networks.
 * - The Lambda runs `pipeline.publish` for one feed and uploads Parquet, CSV
 *   and a JSON manifest to a public S3 bucket in the same region. It writes
 *   with its own IAM role, so there are no storage keys.
 * - The data.gov.in API key is an SST secret, set with `npx sst secret set`;
 *   never in git.
 *
 * Nothing here is deployed until someone runs `npx sst deploy --stage prod`.
 *
 * Deploys only go to the india-live-data AWS account (AWS_ACCOUNT_ID below):
 * the AWS provider refuses any other account, and run() checks it first with
 * a clear message.
 */

// The india-live-data AWS account. Not a secret: an account id alone gives no access.
const AWS_ACCOUNT_ID = "120221317545";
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

    const isProd = $app.stage === PROD_STAGE;

    // --- Secrets: `npx sst secret set <Name> <value> --stage <stage>` -------------
    const datagovApiKey = new sst.Secret("DatagovApiKey");

    // --- Storage: public files on S3 in ap-south-1 --------------------------------
    // In the prod stage anyone can download a file (s3:GetObject on every object;
    // nobody can list or write). Other stages stay private. If download traffic ever
    // outgrows AWS's free data-out allowance, Cloudflare R2 is the fallback: the
    // upload code already takes an S3-compatible endpoint (docs/design/infra.md).
    const bucket = new sst.aws.Bucket("Data", {
      access: isProd ? "public" : undefined,
    });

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
        // link gives the Lambda's IAM role access to the bucket.
        link: [bucket],
        environment: {
          DATAGOV_API_KEY: datagovApiKey.value,
          DATA_BUCKET: bucket.name,
        },
      },
    });

    return {
      bucket: bucket.name,
      publicUrl: isProd
        ? $interpolate`https://${bucket.name}.s3.ap-south-1.amazonaws.com/air-quality/latest.csv`
        : "private (not the prod stage)",
      airQualityFunction: airQuality.nodes.function.name,
    };
  },
});
