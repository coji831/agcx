---
name: close-topic
description: "Close, finish or drain a topic in this repo's context/ memory tree: distil what lasts into the host's docs, then archive the topic. Use only when the user asks to close, finish, drain or distil a topic."
---

# close-topic

The rules are `context/README.md` § *When a topic closes*; the contract wins if this file and it disagree.
`context/` is working memory. What stays true belongs in the host's permanent docs.

Closing is the user's call. Nothing is written until they have picked from a list.

## 1. Read, and find what is still open

Read the topic's `README.md`, `MUST-KNOW.md`, `HANDOFF.md`, `decisions.md` and leaves, not `JOURNEY.md`.
List what is still open: actions waiting on someone, active plans, unverified claims, unsettled ideas.
Open items do not stop distilling. They do stop archiving (step 5).

## 2. Find the docs

`docs_dirs` in `context.config.json` lists the host's docs folders. Each folder's `README.md` says what belongs
there. With no `docs_dirs`, ask the user where permanent docs live; do not pick a folder yourself.

## 3. Propose, as a numbered list

One test per item: **would someone do the wrong thing without it?** What fails the test stays in the archive.

Read the target doc first. Each line says **add**, **replace** or **remove**, what, and which file. Change the
doc that already covers a subject before creating another.

Also list what reads this topic: search the repo for its folder name and for scripts that scan `topics/`.

Then stop and wait for the user to keep or drop by number.

## 4. Write the kept items

Follow each folder's own conventions. A permanent doc states the fact itself and does not link into
`context/`. Where the host generates a map of its docs, regenerate it. Fix the pointers found in step 3.

## 5. Archive, only when asked and nothing is open

Every open item from step 1 is done, dropped by the user, or moved to a place the user named. If one is not,
leave the topic open and say which. Otherwise follow `context/README.md` § *When a topic closes*.

## Then check

```bash
python scripts/contextctl.py check
```

Say what it printed, which files changed, and whether the topic was archived or left open.
