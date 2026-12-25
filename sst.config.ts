/// <reference path="./.sst/platform/config.d.ts" />

/**
 * india-live-data infrastructure. The design and the reasons behind it are in
 * docs/design/infra.md; the deploy steps are in README.md.
 *
 * - Crons in AWS Mumbai (ap-south-1) start one Python Lambda per feed, because
 *   api.data.gov.in only answers from Indian networks.
 * - The Lambda runs `pipeline.publish` for one feed and uploads Parquet, CSV
 *   and a JSON manifest to a public S3 bucket in the same region. It writes
 *   with its own IAM role, so there are no storage keys.
 * - The data.gov.in API key is an SSM Parameter Store SecureString
 *   (/india-live/<stage>/data-gov-in-api-key) that we create with the AWS CLI.
 *   The Lambda reads it at run time; it is never in git or in SST's state.
 * - Every AWS resource SST creates gets the tags in TAGS below, set once on
 *   the AWS provider.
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
const REGION = "ap-south-1";

// Tags for every AWS resource this app creates, in one place. They go on the AWS
// provider's defaultTags, so each resource that supports tags gets them (SST adds
// its own sst:app and sst:stage next to them). See docs/design/infra.md, "Tags".
const TAGS = {
  project: "india-live",
  org: "tactical-hacker",
};

export default $config({
  app(input) {
    return {
      name: "india-live-data",
      // Keep the bucket and its files if the prod stage is ever removed.
      removal: input?.stage === PROD_STAGE ? "retain" : "remove",
      protect: input?.stage === PROD_STAGE,
      home: "aws",
      providers: {
        aws: {
          region: REGION,
          allowedAccountIds: [AWS_ACCOUNT_ID],
          defaultTags: { tags: TAGS },
        },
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

    // --- Names ------------------------------------------------------------------------
    // Set here so they are short and predictable; left alone, SST adds its own words and
    // random letters. Changing one replaces that resource, and for the bucket that means
    // a new, empty one at a new public address. The GitHub roles' policies in
    // docs/infra/github-deploy/ match these names, so keep them in step.
    const prefix = `${$app.name}-${$app.stage}`;
    const names = {
      // Part of the public address, so prod gets the plain name. S3 names are shared by
      // every AWS customer and must be lower case.
      bucket: isProd ? $app.name : prefix.toLowerCase(),
      scheduleGroup: prefix,
      airQuality: `${prefix}-air-quality`,
      mandiPrices: `${prefix}-mandi-prices`,
      lgdStates: `${prefix}-lgd-states`,
      lgdDistricts: `${prefix}-lgd-districts`,
    };

    // --- Secret: the data.gov.in key in Parameter Store ------------------------------
    // Created by hand with the AWS CLI (README step 3), so the value never passes
    // through SST. Standard tier, encrypted with the AWS-managed aws/ssm key: no
    // customer KMS key and no extra cost. The Lambda may read this one parameter only.
    const apiKeyParam = `/india-live/${$app.stage}/data-gov-in-api-key`;
    const apiKeyParamArn = `arn:aws:ssm:${REGION}:${AWS_ACCOUNT_ID}:parameter${apiKeyParam}`;

    // --- Storage: public files on S3 in ap-south-1 --------------------------------
    // In the prod stage anyone can download a file (s3:GetObject on every object;
    // nobody can list or write). Other stages stay private. If download traffic ever
    // outgrows AWS's free data-out allowance, Cloudflare R2 is the fallback: the
    // upload code already takes an S3-compatible endpoint (docs/design/infra.md).
    const bucket = new sst.aws.Bucket("Data", {
      access: isProd ? "public" : undefined,
      transform: { bucket: { bucket: names.bucket } },
    });

    // --- Scheduled jobs --------------------------------------------------------------
    // EventBridge Scheduler schedules can't carry tags, but the group they sit in can,
    // so the schedules go in a tagged group of our own instead of "default".
    const schedules = new aws.scheduler.ScheduleGroup("Schedules", {
      name: names.scheduleGroup,
    });

    // One Cron and one Lambda per feed; they all run the same handler. `id` is the name
    // SST tracks the resources by: changing it recreates them, and that fails because the
    // old ones still hold the same AWS names.
    const feedJob = (
      id: string,
      job: { feed: string; name: string; schedule: string; timeout: "5 minutes" | "15 minutes" },
    ) =>
      new sst.aws.CronV2(id, {
        schedule: job.schedule as `cron(${string})`,
        timezone: "Asia/Kolkata",
        event: { feed: job.feed },
        retries: 1,
        transform: {
          schedule: { name: job.name, groupName: schedules.name },
          role: { name: `${job.name}-schedule` },
        },
        function: {
          name: job.name,
          handler: "functions/src/ild_functions/daily.handler",
          runtime: "python3.12",
          architecture: "x86_64",
          timeout: job.timeout,
          memory: "1024 MB",
          // link gives the Lambda's IAM role access to the bucket.
          link: [bucket],
          // Read the API key parameter, nothing else in Parameter Store. Decrypting with
          // the AWS-managed aws/ssm key needs no extra KMS permission.
          permissions: [{ actions: ["ssm:GetParameter"], resources: [apiKeyParamArn] }],
          environment: {
            DATAGOV_API_KEY_PARAM: apiKeyParam,
            DATA_BUCKET: bucket.name,
          },
          transform: {
            role: { name: `${job.name}-lambda` },
            // SST ignores later changes to a log group's name; this one follows the Lambda's.
            logGroup: (args, opts) => {
              args.name = `/aws/lambda/${job.name}`;
              opts.ignoreChanges = [];
            },
          },
        },
      });

    // Air quality: about 4,000 rows, refreshed hourly. The refresh seen at 07:30 starts
    // around :15 to :27 and refills the feed state by state, so run late in that cycle.
    // The id says "Daily" from when it was; see the note on `id` above.
    const airQuality = feedJob("AirQualityDaily", {
      feed: "air-quality",
      name: names.airQuality,
      schedule: "cron(10 * * * ? *)", // 10 minutes past every hour
      timeout: "5 minutes",
    });

    // Mandi prices: about 18,000 rows for the current day, so run in the evening, once
    // markets have reported. 18 pages from a slow API: allow longer.
    const mandiPrices = feedJob("MandiPricesDaily", {
      feed: "mandi-prices",
      name: names.mandiPrices,
      schedule: "cron(40 21 * * ? *)", // 21:40 every day
      timeout: "15 minutes",
    });

    // The government's lists of states and districts: tiny, and they rarely change.
    feedJob("LgdStatesWeekly", {
      feed: "lgd-states",
      name: names.lgdStates,
      schedule: "cron(20 6 ? * MON *)", // 06:20 every Monday
      timeout: "5 minutes",
    });
    feedJob("LgdDistrictsWeekly", {
      feed: "lgd-districts",
      name: names.lgdDistricts,
      schedule: "cron(25 6 ? * MON *)", // 06:25 every Monday
      timeout: "5 minutes",
    });

    return {
      bucket: bucket.name,
      publicUrl: isProd
        ? $interpolate`https://${bucket.name}.s3.${REGION}.amazonaws.com/air-quality/latest.csv`
        : "private (not the prod stage)",
      airQualityFunction: airQuality.nodes.function.name,
      mandiPricesFunction: mandiPrices.nodes.function.name,
      apiKeyParameter: apiKeyParam,
    };
  },
});
