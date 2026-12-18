---
name: personal-data-flag
description: Use when a change in india-live-data reads, stores, logs, prints, exports or shares feed data, or adds a feed, column, sample, report or upload. Adds a one-line heads-up when personal data (PI) may be involved. Never blocks the work.
---

# Personal data flag

Goal: notice personal data early, without slowing development. Flag, then
keep going.

## What counts

Anything that identifies a person, alone or combined:

- Names of people, including a proprietor's business name that is their own name
- Addresses, PIN code plus locality, GPS points tied to a person or home
- Mobile numbers, emails
- Aadhaar, PAN, Udyam/UAM number of a proprietorship, GSTIN of a proprietor, voter ID, bank details
- Date of birth, gender, caste or social category, disability, health
- Free-text fields that might contain any of the above

Usually not PI: aggregate or station/market-level data (air quality, mandi
prices), LGD codes and names of states and districts.

## When to check

- A new feed in `feeds/`, or new columns in an existing one
- Code that writes rows anywhere: `probe-output/`, CSV export, DuckDB, reports, logs, uploads
- Anything that copies rows into the repo, an issue, a PR or a shared report

## How to flag

One line in your reply, then carry on with the task:

`PI flag: <what data> in <file or feed>: <one-line suggestion>`

Example: `PI flag: Udyam enterprise names in report.md examples: skip example values for that feed.`

Suggestions to pick from (one, the cheapest that fits): keep it under
`probe-output/` (git-ignored), drop or mask the column, keep only aggregates,
use synthetic test data, or note it in the feed's YAML.

## Don't

- Don't block, ask for sign-off, or add scanners, gates or checklists unless asked.
- Don't paste real rows into code, tests, docs, commit messages, issues or PRs.
- Don't repeat the PI itself in the flag line.
