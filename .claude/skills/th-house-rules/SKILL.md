---
name: th-house-rules
description: Tactical Hacker house rules for code changes. Use before you commit, push or open a pull request in any TacticalHacker repo.
---

# Tactical Hacker house rules

These rules hold in every TacticalHacker repo. A repo's own CLAUDE.md can add
to them, and wins where the two differ.

## Branches and pull requests

- Work on a branch and open a pull request. Never push to `main`, and never
  merge a pull request yourself: a maintainer reviews and merges it.
- Write the PR description as **Before**, **After** and **How**: what a reader
  saw before, what they see now, and a short note on how the change works.

## Commits

- The person you work for is the author and committer, with their GitHub
  no-reply email. Never put a personal email in a commit.
- Don't add `Co-Authored-By` lines for AI tools.

## Code and docs

- Use `pnpm` wherever a JavaScript package manager is needed, never `npm` or
  `yarn`.
- Comment code where the reason isn't obvious from the code itself.
- Update the README and any docs the change touches in the same pull request.

## Shared skills

- Skill folders whose name starts with `th-` come from the
  TacticalHacker/Shared repo, and the next sync overwrites any local edit.
  To change one, open a pull request in Shared instead.
