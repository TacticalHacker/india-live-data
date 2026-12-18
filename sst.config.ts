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
 * Nothing here is deployed until someone runs `npx sst deploy`.
 */
export default $config({
  app(input) {
    return {
      name: "india-live-data",
      // Keep the bucket and its files if the production stage is ever removed.
      removal: input?.stage === "production" ? "retain" : "remove",
      protect: input?.stage === "production",
      home: "aws",
      providers: {
        aws: { region: "ap-south-1" },
        // The same provider version SST's own Cloudflare components use.
        cloudflare: "6.15.0",
      },
    };
  },
  async run() {
    const accountId = process.env.CLOUDFLARE_DEFAULT_ACCOUNT_ID;
    if (!accountId) {
      throw new Error(
        "Set CLOUDFLARE_DEFAULT_ACCOUNT_ID (and CLOUDFLARE_API_TOKEN) before deploying. See README.md.",
      );
    }
    const isProduction = $app.stage === "production";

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

    // Public read access through Cloudflare's r2.dev address, for production only.
    // r2.dev is rate limited and meant for light use; a custom domain is the next
    // step (open question in docs/design/infra.md).
    const publicDomain = isProduction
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
      publicUrl: publicDomain ? $interpolate`https://${publicDomain.domain}` : "private (not production)",
      airQualityFunction: airQuality.nodes.function.name,
    };
  },
});
