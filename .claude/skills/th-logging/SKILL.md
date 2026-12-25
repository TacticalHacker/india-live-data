---
name: th-logging
description: Tactical Hacker log line format - every log line starts with a fixed event id and the run id, so it can be found and queried in CloudWatch. Use when adding or changing log lines, or writing a logger, in a TacticalHacker repo.
---

# Tactical Hacker logging

Every log line carries an identifier that makes it easy to find in CloudWatch.
This builds on the bracket rule in `th-coding-standards`: dynamic values go in
`[ ]`, fixed words stay outside.

## The format

```text
<event-id> run [<run-id>] <message with [values]>
```

```text
air-quality.fetch.done run [3f9c2b1e] [air-quality] got [100] rows in [1.25]s ([20,480] bytes)
air-quality.fetch.retry run [3f9c2b1e] [air-quality] returned [149] rows, retry [2] of [3]
story.publish.failed run [7a10d4c2] upload of [stories/air-quality-today/index.html] failed: [AccessDenied]
```

### 1. Start with a fixed event id

- Shape: `<area>.<action>.<outcome>`, lowercase, words joined by `-`, parts
  joined by `.`. For example `air-quality.fetch.done`, `squad.invite.sent`,
  `story.publish.failed`.
- It is a fixed string, never built from variables, so it stays outside the
  brackets and a search for it finds every line of that kind.
- One event id per log call. The same id in two places makes a search
  ambiguous; searching the code for the id should find exactly one line.
- End failures with `.failed` so `like ".failed "` finds every error.

### 2. Then the run id

- `run [<id>]` ties together every line from one invocation.
- In a Lambda use the request id (`context.awsRequestId`); in a CLI, script or
  GitHub Action create a short random id once at the entry point.
- Classes never pass the run id around themselves. The entry point creates a
  logger that already holds it and injects that logger (constructor injection,
  as `th-coding-standards` says).

### 3. Then the message

A short sentence with every dynamic value in `[ ]`.

## A logger that enforces it

```ts
export class Logger {
  constructor(private readonly runId: string) {}

  info(event: string, message: string): void {
    console.log(`${event} run [${this.runId}] ${message}`);
  }

  error(event: string, message: string): void {
    console.error(`${event} run [${this.runId}] ${message}`);
  }
}

// Entry point (Lambda handler): create it once with the request id.
export const handler = async (_event: unknown, context: Context) => {
  const logger = new Logger(context.awsRequestId);
  const importer = new FeedImporter(new ApiClient(), new RowStore(), logger);
  await importer.import("air-quality");
};

// Inside a class: pass the event id and the message.
this.logger.info("air-quality.fetch.done", `[${feed}] got [${rows.length}] rows in [${secs}]s`);
```

Bad:

```ts
console.log(`Fetched ${rows.length} rows`);               // no event id, no run id, no brackets
logger.info(`${feed}.fetch.done`, `got [${n}] rows`);    // event id built from a variable
```

## Querying in CloudWatch Logs Insights

Every line of one kind:

```text
fields @timestamp, @message
| filter @message like "air-quality.fetch.done "
| sort @timestamp desc
```

Everything one run did:

```text
fields @timestamp, @message
| filter @message like "run [3f9c2b1e]"
| sort @timestamp asc
```

Pull bracketed values out as fields (the brackets make `parse` simple):

```text
fields @timestamp, @message
| filter @message like "air-quality.fetch.done "
| parse @message "[*] got [*] rows in [*]s" as feed, rows, secs
| stats avg(secs), sum(rows) by feed
```

All failures:

```text
fields @timestamp, @message
| filter @message like ".failed "
| sort @timestamp desc
```
