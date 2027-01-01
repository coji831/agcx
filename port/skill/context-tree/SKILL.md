---
name: context-tree
description: "Pick up work, list topics or summarise one topic from this repo's context/ memory tree: read order, stop point, and which tree applies in a multi-root workspace. Use when starting or resuming a task in this repo, when asked which topics exist or where one stands, or when a task may touch context/."
---

# context-tree

The rules are `context/README.md`. This file holds the read order, and it is the only copy of that order.

## Read, then stop

1. **`context/MEMORY.md`** - the facts that are true before any topic is opened. One line each; a bullet
   with a body is a defect to report, not to work around.
2. **`context/MUST-KNOW.md`** - the constraints that apply to every topic. Read before acting on one: a
   rule here has already cost somebody real time.
3. **The one topic the task touches** - its `README.md`, then its `MUST-KNOW.md`, then its `HANDOFF.md`.
   `## Now` is the first action; `## Failed` is what not to retry.
4. **Stop at step 3.** If the task touches no topic, open none. Opening topics "for context" is how a
   one-screen start becomes an expensive one.

Only when a fact is missing: the leaf the topic `README.md` names, or the topic `decisions.md` when a
choice is being relitigated. `context/README.md` is not a step before step 1 - it opens when a rule is
unclear. `JOURNEY.md` is never read by an agent.

If the handoff contradicts the code, **the code wins**, and the contradiction is a finding worth
recording.

## List or summarise

For these two requests, read only the files named here.

- **List topics:** read `context/topics/INDEX.md` and print one line per row: topic, what it covers, verified date.
- **Summarise one topic:** read its `README.md` and `HANDOFF.md`, then report its purpose, state and next step.
  With no `HANDOFF.md` the topic has not been wrapped up: say so, and do not guess a next step.

## Which tree

A repo's memory root is the directory holding `context/topics/INDEX.md`. Resolve by **proximity to the
file you are editing**, and stop at the repo boundary. A workspace holding more than one tree is
**N independent trees**.

- Never merge two `MEMORY.md` files, never promote one repo's note into another repo's topic.
- Durable knowledge shared across trees belongs to a reference the host owns, not to whichever tree you
  happened to have open.
- If the task needs the other tree, say so and ask. Expanding scope silently writes one repo's model
  into another's memory.
