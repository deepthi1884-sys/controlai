# Security

What this protects against, what it does not, and what would have to change
before it went anywhere near a real organisation's ledger.

Written honestly. A security page that only lists what was done is a marketing
page.

---

## What it currently assumes

**One machine, one operator, no network.** The cockpit binds to `127.0.0.1` and
a test enforces it. There is no authentication, no session, no user model — and
that is only acceptable *because* of the binding. Exposing this on `0.0.0.0`
would hand an organisation's entire financial history to anyone who can reach
the port.

**The data is trusted at rest.** The SQLite file is unencrypted. Anyone with
filesystem access can read every transaction.

---

## What is actually defended

**Tamper-evidence, not tamper-resistance.** Decisions are hash-chained: each is
hashed with the one before, so altering or deleting a record breaks every hash
downstream and `verify` names the first bad entry.

This does **not** stop someone rewriting the whole chain — with write access to
the file, they can recompute every hash. What it stops is a *quiet* edit, which
is the realistic threat: someone changing one verdict and hoping nobody
recomputes. Real tamper-resistance needs the digests published somewhere the
same person cannot write to.

**Chain forking under concurrency.** Reading the chain tip and appending to it
is atomic under a lock. Two threads deciding simultaneously would otherwise
chain onto the same predecessor and fork the log, which a chain cannot survive.

**Untrusted text reaching HTML.** Event payloads are written by other people's
systems and rendered in the cockpit. Everything is escaped, and a test pushes an
`<img onerror=...>` vendor name through the real path and asserts it comes out
inert.

**Malformed input.** An event that cannot be parsed goes to the dead-letter
table with its reason. It is never dropped, because an event the platform failed
to understand is exactly the one an auditor will ask about.

**Idempotency.** Events are content-addressed, so a retrying connector or a
replayed webhook cannot double-count money.

---

## The threats that matter most, and where they stand

| Threat | Status |
|---|---|
| Quiet edit of a past decision | detected by the chain |
| Deleting an inconvenient decision | detected by the chain |
| Full chain rewrite by someone with file access | **not defended** — needs external digest anchoring |
| Injected script in a vendor name | escaped, tested |
| Replayed or duplicated events | idempotent, tested |
| Reading the ledger off disk | **not defended** — no encryption at rest |
| Reaching the cockpit over a network | prevented by loopback binding, tested |
| A control silently failing | surfaces as `INSUFFICIENT_DATA`, lowers confidence, forces review |
| A control that never fires at all | caught by per-attack control assertions |

That last row is a security property people rarely name. A dead control is
indistinguishable from a working one until the day it matters. Two were found
this way during development.

---

## AI-specific concerns

There is currently **no model in the pipeline**, so the usual list — prompt
injection, hallucinated financial facts, exfiltration through a model call —
does not apply.

That is worth keeping when a model is added. The rules it would have to follow,
all of which the architecture already enforces on its deterministic components:

- A model may produce a **candidate**, never a fact. Something deterministic
  checks it before it reaches a decision.
- A model never does arithmetic. Every number it sees was computed and verified
  first.
- A model's confidence may never exceed the ceiling its evidence class allows.
- A model call that fails must be **visible**, not silently degraded — a model
  that could not be reached must never look like a model that considered the
  evidence and declined. (This exact bug occurred in a sibling project and cost
  a false measurement.)
- Tool access is scoped. No unrestricted database writes.

---

## Before this touches real money

In rough order of necessity:

1. **Authentication and authorisation.** Nothing exists today.
2. **Encryption at rest**, and secrets management for connector credentials.
3. **Multi-tenancy with hard isolation.** One organisation's data must be
   unreachable from another's session — currently there is only a column.
4. **External anchoring of chain digests**, so a full rewrite is detectable.
5. **Append-only storage at the infrastructure layer**, not only by convention.
6. **Audit of the audit** — who read what, not just who decided what.
7. **Shadow mode against real transactions** before any preventive control is
   allowed to hold real money.

Item 7 is not a security control in the usual sense, but it belongs on this
list: a system that blocks payments incorrectly does real financial harm, and
the only responsible way to find out is to run it alongside humans and compare
before giving it authority.
