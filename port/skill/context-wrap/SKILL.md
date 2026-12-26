---
name: context-wrap
description: "Ordered checklist for wrapping up a session in this repo's context/ memory tree: handoff, journal entry, durable facts, plan owner. Use only when the user says to wrap up or hand off."
---

# context-wrap

The rules are `context/README.md`; the contract wins if this file and it disagree. This file is only the
**write order**.

Wrap-up is the user's call. Run this when they ask for it, never on a schedule or at the end of every turn.

## Write, in this order

1. **Durable facts** - a conclusion with evidence is a leaf, named in its topic `README.md` in the same turn;
   a choice with a reason is a `decisions.md` row; a fact with neither is one line in `context/MEMORY.md`.
   Nothing durable, write nothing.
2. **Close your plans** - set each plan you touched to `done`, `superseded` or `parked`, or keep `status: active`
   with its `owner:` and `goal:` if work continues. Leave other owners' plans alone.
3. **`HANDOFF.md`** - rewrite it whole: the date and short commit on top, then `## Now`. Where the topic has
   active plans, rewrite only your own `## Now` line. A count you quote names its command and day.
4. **`JOURNEY.md`** - append one entry: `python scripts/contextctl.py note --topic <topic> --did "..." --produced <id>`.
5. **Register** - if the topic `README.md`'s `Verified:` date moved, give its row in `context/topics/INDEX.md`
   the same date.

## Then check

```bash
python scripts/contextctl.py check
```

Say what it printed, and what was not written or not verified. A claim that the wrap-up is complete names the
diff it rests on.
