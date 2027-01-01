# Locked

> The decisions behind this shape, and what each release changed. Read when a choice looks arbitrary, or
> before proposing a change to the pattern. A session never loads this file.

## Decisions

Four sets, each taken before the code that depends on it. A ruling outranks a release note: where a release
contradicts one, the release is wrong.

### The shape

| Question | Ruling |
| --- | --- |
| Does a topic with fewer than four artefacts still hold the argument? | **One `README.md` is enough.** The test is one home and one mutability per artefact that exists, never the count. `skeleton/context/README.md` already says a one-leaf topic needs only `README.md`. |
| May a `JOURNEY` entry hold reasoning? | **Yes.** An entry records what happened during the turn, reasoning included. It is never corrected, so it records what was thought, not what is true - and nothing loads it. |
| Is a capture buffer part of the mechanism? | **No, not yet.** The case is not needed, and the home a routing row would name exists in no file. A thought that cannot be filed yet has no home and is not durable. `inbox.md` stays undesigned, with nothing routing to it. |
| Where does a drained topic's archive live? | **A folder per topic under `archive_dir`** - `context/archive/<topic>/` by default, set once in config. **Never under `topics/`**: every gate scopes to `topics_dir`, so an archive there reads as a live topic and fails `register` and `leaf-index` on a *correct* drain. The default is `[policy]`; the register row names the folder the host actually used, so a host that archives elsewhere is not lying. |
| Does a drain leave a shim? | **No.** The register row carries the two things a shim carried - the archive folder and the date the receipt was checked - and the archive folder carries two lines introducing itself. A shim is the only artefact that can look live. The gate accepts a legacy shim folder, which needs a line-start `Verified:` or it is a finding. |
| Which harness holds the canonical copy of the rules? | **The highest-ranked harness present is the port target** - Claude on a Claude+Copilot repo, Copilot on a Copilot-only repo. A declared primary overrides this only on an explicit owner decision. |

**One consequence worth stating.** The archive ruling is correct because of a property worth making deliberate:
the archive root is invisible to every gate *because* they scope to `topics_dir`. That was true by
construction and is now tested in both directions, so a later refactor cannot quietly move the scan root.

### The operation

| Question | Ruling |
| --- | --- |
| How much of this is enforced? | **Nothing by default.** Each mechanism is a shape a host may enable per trigger as **off** / **surface** / **gate**. The agent writes where a change is reversible and local (`act`), asks where it is irreversible or raises always-loaded cost (`ask`), and needs the owner where the trigger is a judgement (`owner`). |
| When does wrap-up happen? | **By the user, by default.** A detection that suggests one may be enabled later and stays off; never a schedule. |
| When does a leaf become a second leaf? | **When the subject changes** - a different question, measurement or verdict. The count capped is fan-out, never conclusions. |
| Does a host that fills its rule shell have to re-port it? | **A `ported: <date>` line in every filled shell, and no comparison against the block.** A hash gate would need the source block beside the host, and a pointer-only fill is a legal, byte-different body. |
| Where does the runner live, given it must be copied? | **Inside `skeleton/`, with its config.** Copying `skeleton/` then produces the host's tree and the tool has one copy. Not in `port/`, which holds files that would be harmful if they landed unasked: a runner that does nothing until invoked is not one. |
| Is the wrapper's cost ever a reason not to check? | **No.** Measured: 6.4 ms of work against 127 ms as a subprocess on an empty tree, but 36.7 ms of work at one leaf, and at 80 leaves the work is 90% of the wall clock. The cost was never the clock; it was the habit. |

### The gates

| Question | Ruling |
| --- | --- |
| What is the gate set? | **Nine gates plus `installed`, four of them default.** Each guards an `act`; none guards an `ask` or an `owner` trigger, because those are questions put to a human, not findings. |
| What is the one exception to off-by-default? | **`installed`**, host only, rated once, disabled in this repo with the reason recorded. It judges whether the tree arrived, not what it says, and it refuses `--skip` because it is the precondition of every other denominator. |
| What counts as zero subjects? | **A count, not a verdict, unless the location is absent.** `FAIL` when the config points where the tree has nothing; `ok` with the count printed when the location exists and is legitimately empty. Failing both made an install report four blocking findings before its first topic. |
| What is the `briefs` similarity threshold? | **0.82.** Measured on 49 pairs: 26 hard negatives (one topic, different conclusions) max at **0.649**; rephrased duplicates score **0.4-0.6**. So 0.82 fires on zero negatives and catches near-verbatim copies only. Losing a duplicate is preferred to firing on a true tree. |
| Does `verified` block on an uncommitted leaf? | **Yes, and that is accepted.** The only fix left is guessing a date from the working tree, and an uncommitted leaf has no history. A commit clears it. |
| Is there a document length budget? | **No.** Per-document budgets were tried and retired with their arithmetic, and the aggregate with them. The documents answer one question each and are longer than a guess made before they existed; merging to hit a number puts two subjects in one file. What stays budgeted is the **always-loaded surface**: `664 B` entry file, of which the injected block is `625 B`. |
| What does a gate do with a topic it cannot read? | **It reports it.** A `README.md` with no line starting `Verified:`, or none at all, is a finding in both `register` and `verified`; a subject the gate cannot read is never dropped from the set in silence. |
| What is the scope of `leaks`? | **The memory tree by default (`context`), and the host widens it.** A host sharing its repo with client code gets a wall of findings from a whole-repo scan; this repo scans `.` because its product is prose. The scope is a `[policy]` in config, the rule is not. |
| Which harness behaviours are still unverified? | **A verification plan exists for the two most common harnesses**, Claude Code and Copilot in VS Code. Windsurf and Codex stay queued; no path is guessed into a host. |

## 1.4.0 - the first public release

The memory-tree skeleton, the stdlib runner and its gates, the harness ports and the adoption runbook.

## One agent, one plan

| Was | Is |
| --- | --- |
| nothing said which plan was in force, or who was working it | a plan being worked carries `status: active` and `owner: <label>`; one owner per plan, one active plan per label |
| a second plan for the same purpose could be added beside the first | it is a rewrite of the existing leaf |
| `## Now` named one next step for the whole topic | with active plans it holds one line per plan, each rewritten only by its owner |

**No gate and no lock.** It is a written rule; a claim reaches another clone only once committed and merged.

## hooks that do something

| Was | Is |
| --- | --- |
| no Claude Code sample; session start ran the `brief` stub | `memory_hooks.py` plus Claude and Copilot wiring: `## Now` at start, gates after a write under `context/`, a load log |
| nothing showed what a session loaded | `.context-loads.log`, where a host wires it |

**After the write, not before:** the gates read files on disk. **Opt-in**, installed by nobody. No new gate.

## a leaf says when to re-read it

| Was | Is |
| --- | --- |
| a gate could say a path exists, never that the file a leaf measured had changed | optional `evidence: <path>@<hash>` and `expires:`, checked by `verified` |

**Whole-file hash:** any edit trips it; hashing a named part needs a parser per language. **No `modified:` key:**
git already dates a leaf. **No new gate.**

## only what is new

| Was | Is |
| --- | --- |
| with a backlog, a new finding in an advisory gate blocked nothing | `check --base <ref>` reports and blocks only findings the base did not have |

**No baseline file:** it goes stale and becomes a second backlog. **SARIF deferred:** `--json` already exists and
nothing consumes a second format.

## a line cap did not bound size

| Was | Is |
| --- | --- |
| `MEMORY.md` capped by lines only, so an entry grew sideways without limit | `max_entry_chars`, set to 640 in the shipped config |

**No default in the runner:** a host that restates its own spec sees nothing new until it adds the key. No total
byte budget and no generated briefing; those rulings stand.

## a wrap-up has an order

| Was | Is |
| --- | --- |
| the wrap-up writes were spread across the contract | a `context-wrap` skill lists them in order, run when the user asks |

**No gate.** `UNVERIFIED:` no session has been compared with and without it.

## 1.5.0 - plan claims, hooks and freshness

The six sections from *One agent, one plan* to *a wrap-up has an order*, above. New guidance and optional keys; no
promise of 1.4.0 is changed. To upgrade a host, replace `scripts/contextctl.py` and `context/README.md`; the
640-character `MEMORY.md` entry cap applies only if the host adds `max_entry_chars` to its own config.

Checked before the tag: the tests and `check --all`, and the copy, entry-file, shell and skill steps of
`ADOPT.md` scripted for a Claude host in an empty directory, where `--only installed` passed.

Not verified: the runbook was not followed by hand, neither hook wiring has run in a real Claude Code or
Copilot session, and `context-wrap` has not been tried in one.

## what nothing had run is cut

| Was | Is |
| --- | --- |
| a `brief` command that printed that it did nothing | removed, with its `--check` flag |
| a Windsurf shell with no verified path | removed |
| Cursor and Codex hook samples never seen in a session | removed; Claude and Copilot wiring stay |

**A promise changed**, so the next release is a major one. A host that wired `contextctl.py brief` into a hook
must remove that line; a host listing the Windsurf path in `shells` keeps its own file.

## the name is `agcx`

| Was | Is |
| --- | --- |
| `agent-context`, long to type as a repo, package and command | `agcx`, short for agent context; used for all three |

`context/`, `context.config.json` and `scripts/contextctl.py` keep their names, so no host changes. Entries
above this one keep the old name.

## the file list is data

| Was | Is |
| --- | --- |
| what install copies where was written only in prose | `files.json` lists every shipped file with its destination and kind |
| a host's copy of the runner could not say which release it was | `__version__` and `--version` |

**Kinds:** owned, shared, seed, skip. A test fails when the list, the tree and `VERSION` disagree. `MANIFEST.md`
stays the explanation; the list is what a program reads.

## install and upgrade are a command

| Was | Is |
| --- | --- |
| install was a person following `ADOPT.md`; there was no upgrade | `agcx init` and `agcx upgrade`, stdlib only, reading `files.json` |

**Nothing a host wrote is overwritten.** `init` only creates and appends. `upgrade` previews unless `--apply`; a
pattern file the host edited is shown as a difference and kept unless `--force`; memory and config are never written.
`.agcx.json` in the host records what was written, and `known.json` covers hosts installed by hand.

## a new release is announced

| Was | Is |
| --- | --- |
| a host learned of a release only by looking; "no network in a check" | a notice after the report, `check-update`, and an MCP server with `check`, `status`, `check_update` |

**No network decides a check.** The notice is printed after the report on stderr, asks at most once a day, is off
in CI, in the hooks and with `AGCX_NO_UPDATE_CHECK`, and fails silently.

## what a live session showed

Claude Code 2.1.352, headless, on a repo made by `agcx init --hooks`, 2026-12-26: the session-start and after-edit
hooks and the load log worked, the three skills were listed, `context-wrap` wrote the handoff and journal, and the
MCP `status` and `check` tools answered.

**Not seen:** `InstructionsLoaded` logging, `context-audit`, any Copilot wiring, and `ADOPT.md` followed by hand.

## 2.0.0 - agcx, installable

The sections from *what nothing had run is cut* to *what a live session showed*, above, plus a package.

**Breaking:** `contextctl brief` and `check`'s flag for it, the Windsurf shell and the Cursor and Codex hook samples
are gone. The project is `agcx`; `context/`, `context.config.json` and `scripts/contextctl.py` keep their names.

**New:** `uvx --from git+<repo>@v2.0.0 agcx init | upgrade | check-update | mcp`. A host with a tree upgrades with
`agcx upgrade`, then `agcx upgrade --apply`; delete any call to `brief` first.

## 2.0.1 - five defects from an audit

- `note` accepts only a folder directly under `topics_dir`; a parent path wrote outside the tree.
- `init`, `upgrade` and `note` keep a file's CRLF line endings.
- `init` stops, writing nothing, when the host already has its own script where the tree's would go.
- A destination that cannot be written stops `init` and `upgrade` with one line and no half tree.
- `upgrade` no longer reports a missing rule shell to a host that declares none.

To upgrade: `agcx upgrade`, then `agcx upgrade --apply`.

## 2.1.0 - a plan has a life

The failing case: a host with many plans marked active at once, an instruction that differed from the plan, and an
agent that followed the plan. "The prompt is the intent" let an instruction past it and left the plan as it was.

- **Rules:** an active plan carries `goal:` and `owner:`; a new instruction is reconciled with the goal before the
  agent acts, asking only when unclear or costly to undo; a touched plan is closed at wrap-up.
- **Gate `plans`** (the eleventh, opt-in, always advisory): unowned, unanchored, unnamed or old active plans.
- **Commands:** `contextctl.py new-topic`; a run from a subfolder finds the tree; a note value is one line.
- **Install:** `upgrade --harness` and `--hooks` add later; existing hook settings are merged; dropped files are named.
- **Removed:** `init --ci`, the PowerShell pre-commit copy, three tool caches in `.gitignore`, the four seeded rules.

**Changes behaviour on upgrade:** `context/README.md`, the rules block and the entry block are replaced where
unedited, and every existing active plan without a goal is reported. To upgrade: `agcx upgrade`, then `--apply`.

## 2.1.1 - a question about topics has its own read

The failing case: someone asks which topics exist, or where one stands, and `context-tree` stated no read for
either. Its read order is for starting a task, so nothing said to read only the register, or only one topic's files.

| Was | Is |
| --- | --- |
| no stated behaviour for "list topics" | read `context/topics/INDEX.md`, one line per row: topic, what it covers, verified date |
| no stated behaviour for "summarise one topic" | read its `README.md` and `HANDOFF.md`; report purpose, state, next step; with no `HANDOFF.md`, say so and guess nothing |
| the skill's `description` named starting a task and touching `context/` | it also names picking up and resuming work, listing topics and summarising one |

**A PATCH by the owner's decision.** `CONTRIBUTING.md` rule 5 calls new guidance a MINOR, and this is new guidance.
It is numbered 2.1.1 anyway; the rule is unchanged, and 2.2.0 is a separate, later release.

**Not added:** no command, gate or new file.

Observed on Claude Code headless, haiku, in a temp install: both requests triggered `context-tree`; listing read
only `context/topics/INDEX.md`; summarising read the topic's `README.md` and `HANDOFF.md` and also `MEMORY.md`,
`MUST-KNOW.md` and usually `INDEX.md`, so it is not limited to the two files. `JOURNEY.md` was never read.
**UNVERIFIED:** other models, other harnesses, and a host with its own global rules.

To upgrade: `agcx upgrade`, then `agcx upgrade --apply`.

## 2.2.0 - what lasts leaves the memory tree for the host's docs

Failing case, observed on a host closing a topic by hand under 2.1.2: the closing table sent what was still true to
`MEMORY.md` or `MUST-KNOW.md`, inside `context/`, no shipped skill ran the table, and the topic turned out to have
open actions and pointers into it that the table does not mention.

| Was | Is |
| --- | --- |
| still-true knowledge went to `MEMORY.md` or `MUST-KNOW.md` | it goes to the host's permanent docs; those two files take only what is needed before a doc is chosen |
| the host had no way to say where its docs are | `docs_dirs` in `context.config.json` |
| closing was a table to follow by hand | the `close-topic` skill: list what is open, propose by number, write what is picked, archive only when nothing is open |

**Not added:** no gate and no runner command. `upgrade` does not add `docs_dirs` to a config a host already has;
the skill asks instead.

**Observed:** in a throwaway host, headless Claude Code (sonnet), one run: asked to close a topic with an open action
it wrote nothing and listed the items; told to keep all it edited one doc and left the topic open; told the action was
done it archived the topic, rewrote the register row, and `check --all` printed 0 blocking findings.

**UNVERIFIED:** Copilot; smaller models; a topic with leaves or a `MUST-KNOW.md`.

To upgrade: `agcx upgrade`, then `agcx upgrade --apply`.

## 2.1.2 - a newer release reaches the people it is for

Failing cases, each observed on 2.1.1 with a local repository standing in for the release source:

- `agcx check-update` run from a newer package in a repo whose runner was 2.1.0, with 2.1.1 the newest tag, printed
  `contextctl 2.1.1 is up to date` and exited 0.
- the `session-start` hook printed no notice while `v99.0.0` was tagged.
- `agcx init` and `agcx upgrade --apply` printed no notice while `v99.0.0` was tagged.
- against a server that accepted the connection and never answered, `check` on Windows returned after 40.0 s, when
  the test server closed it, despite the 3 s timeout.

| Was | Is |
| --- | --- |
| `agcx check-update` compared the release of the package running it | it compares the release of the repo's runner, as the `check_update` MCP tool does |
| with no installed tree it said `up to date` | it says there is no installed tree, and names the newest release and its own; exit 2 when the newest is newer |
| the hook printed `## Now` only | it also prints the host runner's notice; a missing or broken runner, or one from before `update_notice`, adds nothing |
| `init` and `upgrade` dropped the runner's stderr | they pass it on |
| the release query read git through a pipe | it reads a file, and git gives up on a silent HTTP transfer; the same server now costs 3.2 s, once a day |

**Also in this release, new behaviour:** rule 5 of `CONTRIBUTING.md` calls that a MINOR; the owner decided it ships
as 2.1.2. A maintainer marks a release as important with a second tag, `important-vX.Y.Z`, beside `vX.Y.Z`. A host
whose runner is older than the newest marked release is told the update is important and to tell the user to update
now; the upgrade command still names the newest release, and approval is still required. A marked tag with no release
tag of its own is ignored. Same `git ls-remote --tags` call; the daily cache gains an `important` key, and a cache
without it is asked for again. A runner before 2.1.2 ignores the tag, so its own notice does not change.

**Not added:** one mark, no other severity levels, and no new command. A preview (`upgrade` without `--apply`, `init --dry-run`) runs
no check and still says nothing about releases.

**Observed:** in two headless Claude Code sessions (haiku) the hook's notice reached the session, was passed to the
user, and no upgrade was attempted.

**A limit:** if `upgrade` keeps an edited old runner but updates the hook, that hook still uses the old query, which
on Windows can hold a session start against a silent server.

**UNVERIFIED:** the hang fix outside Windows and over SSH; the hook's notice in Copilot; an `important-v` tag on the
public repository. The important wording was seen in one headless session (haiku): the agent passed on the advice to
update now, last in its reply, without the word "important".

To upgrade: `agcx upgrade`, then `agcx upgrade --apply`.

## Changing the pattern

1. Propose the change where the decision lives, with the failing case that motivates it.
2. Apply it, then bump `VERSION`.
3. Run both, from the repo root:

   ```bash
   python skeleton/scripts/contextctl.py check --all
   python -m unittest discover -s tests
   ```

4. Record the release here, under the reason it was made.

**A change with no failing case behind it is a preference, not a fix.**

## Verifying a release

There is no hash manifest, deliberately: a checksum tells you that a file has not changed, not that it still
says something true. What verifies a release is:

| Check | Command |
| --- | --- |
| the gates hold | `python skeleton/scripts/contextctl.py check --all` |
| the gates' own tests hold | `python -m unittest discover -s tests` |
| the shipped tree still installs | copy `skeleton/` into an empty repo, fill the rules, run `check --only installed` |
| the badge is honest | the CI run on the tagged commit |
