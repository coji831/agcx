---
name: context-audit
description: "Read-only audit of this repo's context/ memory tree for contradictory rules, dead references and stale claims. Use at adoption, a milestone, or when asked if the tree is still true."
---

# context-audit

The rules are `context/README.md`; the contract wins if this file and it disagree. This file is the
**audit order** - the reader's complement to the shape gates - and it only reports: it never edits a
file.

Run it at adoption or a milestone, or when the owner asks, not at the end of every turn. One pass is
five checks and a report.

## Read first

The entry file's marked block (`AGENTS.md`, or `CLAUDE.md` on a Claude host), `context/MEMORY.md`,
`context/MUST-KNOW.md`, `context/README.md`, and the port target's rules file named by `port_target`
in `context.config.json`. These load before a session knows which topic it is in: a wrong statement
in one of them is paid by every session.

## 1. Contradictions - two lines that cannot both hold

Look for two documents that state against each other:

- one job routed to two authorities (a host ledger vs the owning topic; a host document vs the
  contract);
- the same rule stated twice with one copy different (root vs topic `MUST-KNOW.md`, block vs
  contract);
- a routing rule where the contract puts it (a `MEMORY.md` line carrying the contract's table);
- a plan claiming authority over the prompt (`context/README.md` § The prompt is the intent).

For each, quote both lines with `file:line` and report them; the contract's stated order decides
which copy is stale - do not pick silently.

## 2. Dead references

Every backticked path in those files must resolve from the repository root. A rule that names a path
that does not exist is a finding: a reader cannot tell a rule it never loaded from a rule that says
nothing. `accepted_absent` in `context.config.json` names directories a clone cannot carry.

## 3. Freshness

Run the gates and read the output, not only the exit code:

```bash
python scripts/contextctl.py check --all --warn
```

List every plan the `plans` gate counts as active, with its owner and goal, for the user to close or keep.
List every `Verified:` date older than the newest leaf it indexes, and every finding you cannot
explain. A gate that prints a confident wrong fact is a finding too.

## 4. Truth sample - when a code root exists

Take a sample of leaf claims that name code (a path, a line, a symbol) and check each against the
code. Report every claim contradicted at a line. A claim you could not check is `UNVERIFIABLE`, never
`OK`; do not call a claim true without reading the line that decides it.

## 5. Report, and what completion means

Write a numbered report, one line per finding:

```
file:line - the claim, against the line or path that contradicts it
```

Add a short **not checked** section naming what this pass did not examine. Make no edits: the owner
decides what becomes a leaf or a fix. **A count is not a completion** - a claim that an audit or a
repair is done names the diff or the re-run it rests on.
