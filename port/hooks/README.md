# EXAMPLE hooks - the shared slot, copied only when you choose a level

> **These are examples, not installers.** Adopting the tree wires nothing up. A hook is the one part of an
> agent system that cannot be portable: event names, payload shapes and failure semantics differ per
> harness, so the *shared* part is the intent and the scripts, and the *per-harness* part is the wiring -
> `copilot-vscode-hooks.json` in this folder for a Copilot-shaped host, and nothing else here assumes one.
>
> **Every command below calls `scripts/contextctl.py`.**

## The portable part is the intent, not the event

Decide *what* you want before *where*: these three are harness-independent and survive a change of editor.

| Intent | Runs | Call | Blocks? |
| --- | --- | --- | --- |
| **remind** | session end, or as a pre-commit note | `check --all --warn` | no - every finding prints, exit 0 |
| **gate the commit** | pre-commit | `check` | yes |
| **gate the merge** | CI | `check --all` | yes |

`--warn` exists because a gate that behaves the same whether it is advisory or blocking is a gate someone
disables: the soft version is a one-word change at the call site, not a second script.

## The ready-made handler

`memory_hooks.py` is one stdlib script for the three things a harness event is good for. Copy it to
`scripts/memory_hooks.py`, then copy the wiring: `claude-settings.json` into `.claude/settings.json` (merge the
`hooks` key if the file exists), or `copilot-vscode-hooks.json` to `.github/hooks/`.

| Action | Fires | Does | Blocks? |
| --- | --- | --- | --- |
| `session-start` | a session starts | prints each topic handoff's `## Now`, at most 40 lines, then the runner's notice of a newer release | no |
| `after-edit` | after a write | under `context/`, runs `check`; exit 2 hands the findings to the agent | the write already happened |
| `log-load` | a rule file loads, or a file is read | appends it to `.context-loads.log` - add that name to `.gitignore` | no |

When the maintainer marked a release newer than the host's as important, the notice says so and asks the agent to
tell the user to update now; it still upgrades nothing without approval.

The load log answers what no gate can: whether the read order was followed.

**Observed** in a headless Claude Code 2.1.352 session, 2026-12-26: `session-start` handed over `## Now`,
`after-edit` returned the findings for a bad leaf, and `log-load` recorded a file read.

**UNVERIFIED:** `InstructionsLoaded` did not fire in two such sessions (2026-12-26), and the Copilot wiring has not run in a
real session. Copilot's file-path field was not stated in its documentation, so its `after-edit` may do nothing until
you confirm the payload.

## What each level costs

| Level | You gain | You give up |
| --- | --- | --- |
| none | nothing to maintain | the check runs only when someone remembers |
| **1. run it yourself** | visibility, zero wiring | nothing enforced |
| **2. git pre-commit** | a block that survives any editor change | skipped with `--no-verify`; runs on every commit, so it must stay fast |
| **3. harness event** | the agent sees the finding mid-work | per-harness wiring; a stop event cannot undo what already ran |
| **4. CI** | the only level that cannot be skipped locally | feedback arrives after the push |

Adopt downward from 1 and stop when the pain is covered. **Recommend level 2 and nothing else**: one file,
harness-independent, survives every editor change.

## Two traps

- **A stop hook that blocks is an outage.** Staleness is information; run it with `--warn` and let the
  commit gate be the thing that stops.
- **A harness hook installed before the habit exists** gets disabled at the first false positive, taking
  the habit with it.

Tell the human `git commit --no-verify` exists. They will find it anyway, and an undocumented escape
hatch becomes the default.
