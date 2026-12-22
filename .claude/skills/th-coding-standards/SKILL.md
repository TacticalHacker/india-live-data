---
name: th-coding-standards
description: Tactical Hacker coding standards - classes instead of functional programming, dependencies passed in through the constructor so code is easy to test, and every dynamic value in a log line wrapped in square brackets. Use when writing, changing or reviewing code in a TacticalHacker repo.
---

# Tactical Hacker coding standards

Three rules for all code in TacticalHacker repos. The examples are TypeScript;
the rules are the same in Python, Java and any other language we use.

## 1. No functional programming

Build code from classes with methods. Don't build it from free-standing
functions composed together, curried functions, function pipelines or
functions that return configured functions.

Bad:

```ts
// Behaviour assembled from composed functions and closures.
export const makeImporter = (client: ApiClient) => (feed: string) =>
  pipe(fetchRows(client), parseRows, saveRows)(feed);
```

Good:

```ts
// One class owns the behaviour; each step is a named method.
export class FeedImporter {
  constructor(
    private readonly client: ApiClient,
    private readonly store: RowStore,
  ) {}

  async import(feed: string): Promise<number> {
    const raw = await this.client.fetch(feed);
    const rows = this.parse(raw);
    await this.store.save(feed, rows);
    return rows.length;
  }

  private parse(raw: string): Row[] {
    // ...
  }
}
```

## 2. Dependency injection through the constructor

A class gets everything it talks to (API clients, stores, loggers, clocks,
config) through its constructor. It never creates them itself and never
imports a ready-made instance from another module. That way a test can pass
in fakes.

Bad:

```ts
import { s3 } from "./aws"; // shared instance, can't be swapped in a test

export class StoryPublisher {
  private readonly logger = new Logger(); // created inside, hidden from tests

  async publish(html: string): Promise<void> {
    await s3.putObject({ Key: "index.html", Body: html });
    this.logger.info(`published at ${new Date().toISOString()}`); // real clock
  }
}
```

Good:

```ts
export class StoryPublisher {
  constructor(
    private readonly storage: ObjectStorage,
    private readonly logger: Logger,
    private readonly clock: Clock,
  ) {}

  async publish(html: string): Promise<void> {
    await this.storage.put("index.html", html);
    this.logger.info(`published [index.html] at [${this.clock.now().toISOString()}]`);
  }
}

// In a test, every dependency is a fake:
const storage = new InMemoryStorage();
const publisher = new StoryPublisher(storage, new SilentLogger(), new FixedClock("2026-12-20T07:30:00Z"));
await publisher.publish("<h1>Hi</h1>");
expect(storage.get("index.html")).toBe("<h1>Hi</h1>");
```

Wire the real dependencies together in one place at the entry point (the
handler, `main`, the CLI command), not inside the classes.

In a language without classes, such as Rust, use a struct with an `impl` and
pass its dependencies into its constructor (`new`).

### Godot (GDScript)

Godot creates scene nodes itself, so a node's `_init` can't take
dependencies. Split the code in two:

- **Game logic goes in plain classes** (`extends RefCounted`) that take their
  dependencies through `_init`, exactly like the rule above. Test these
  without a scene.
- **Nodes stay thin.** A node gets its dependencies through one `setup()`
  method that whoever creates or owns it calls once, then hands the work to a
  logic class. Don't reach for an autoload singleton from inside logic; pass
  it in.

```gdscript
# Logic: plain class, dependencies through the constructor.
class_name ScoreKeeper
extends RefCounted

var _store: SaveStore

func _init(store: SaveStore) -> void:
	_store = store

func add_points(points: int) -> void:
	_store.write("score", _store.read("score", 0) + points)
```

```gdscript
# Node: dependencies through setup(), called by the scene that owns it.
extends Node2D

var _score: ScoreKeeper

func setup(score: ScoreKeeper) -> void:
	_score = score

func _on_coin_collected() -> void:
	_score.add_points(10)
```

In a test, build `ScoreKeeper` with a fake `SaveStore`, no scene needed.

## 3. Dynamic values in log lines go in square brackets

Every value that changes from one run to the next goes inside `[ ]`: names,
ids, counts, sizes, durations, paths, statuses. Fixed words and units stay
outside the brackets.

Bad:

```ts
logger.info(`air-quality got ${rows.length} rows in ${secs}s (${bytes} bytes)`);
// air-quality got 100 rows in 1.25s (20480 bytes)
```

Good:

```ts
logger.info(`[${feed}] got [${rows.length}] rows in [${secs}]s ([${bytes.toLocaleString("en-US")}] bytes)`);
// [air-quality] got [100] rows in [1.25]s ([20,480] bytes)
```

More examples:

```text
Bad:  retrying fetch, attempt 2 of 3
Good: retrying fetch, attempt [2] of [3]

Bad:  uploaded stories/air-quality-today/index.html to india-live-data-prod
Good: uploaded [stories/air-quality-today/index.html] to [india-live-data-prod]
```
