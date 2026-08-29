# Architecture

**ControlAI — a real-time financial control fabric**

Why the system is shaped this way. Results and how to run it are in
[README.md](README.md); the generated reference is under [docs/](docs/).

---

## 1. The shape of the problem

An organisation's money moves through systems that do not talk to each other: a
purchase order in one, an invoice in another, a goods receipt in a third, a
payment in a fourth, and a bank that knows only that money left. Fraud and error
both live in the gaps between them, because no single system can see the whole
picture.

Traditional control is periodic: sample some transactions after the fact and
test them. That leaves two holes. Anything outside the sample is never looked
at, and by the time a quarterly review runs, the money is gone.

ControlAI evaluates **every** financial event **as it happens**, and — where a
workflow will let it — before the money moves rather than after.

---

## 2. The idea it turns on

> **Risk and confidence are different numbers, and averaging them destroys the
> only one that matters.**

**Risk** is how bad it would be if something is wrong.
**Confidence** is whether the platform understood the situation at all.

```
risk 90, confidence 0.95   →  BLOCK    sure, and serious
risk 90, confidence 0.42   →  REVIEW   looks serious, but we may have misread it
risk 10, confidence 0.40   →  REVIEW   nothing looks wrong, but we did not check enough
```

The third line is where most systems fail. A control that could not run returns
`INSUFFICIENT_DATA`, which lowers confidence **without** lowering risk — so
missing data produces a review, never a quiet approval.

**Uncertainty is not safety.** A system that cannot tell *"this is fine"* from
*"I could not check"* will eventually approve something nobody looked at.

The engine also refuses to **block** on low confidence. Stopping a legitimate
payment has a real cost to a real supplier; doing it on evidence the platform is
unsure of trades one failure for another.

---

## 3. The path an event takes

```
   connector
       │  translates a vendor system's schema into one canonical event
       ▼
   ┌────────────────────────────────────────────────┐
   │  EVENT LOG          append-only · idempotent   │
   │                     replayable · dead-lettered │
   └───────────────┬────────────────────────────────┘
                   │  fold
                   ▼
   ┌────────────────────────────────────────────────┐
   │  DIGITAL TWIN       who the vendors are, what   │
   │                     they are normally paid      │
   └───────────────┬────────────────────────────────┘
                   │  read by
                   ▼
   ┌────────────────────────────────────────────────┐
   │  CONTROLS           9 deterministic checks      │
   │                     each returns evidence       │
   └───────────────┬────────────────────────────────┘
                   │  risk ⊥ confidence
                   ▼
   ┌────────────────────────────────────────────────┐
   │  DECISION           allow · review · block      │
   │                     · escalate                  │
   └───────────────┬────────────────────────────────┘
                   ▼
        chained record  ──▶  cockpit  ──▶  human override
                                              │
                                              ▼
                                        its own chain
```

Two properties hold at every step and are easy to lose:

**The twin is never the source of truth.** It is a fold over the log, so it can
be rebuilt from scratch and wound back to any past moment. A control asking *"is
this unusual for this vendor"* needs the answer as it stood **when the payment
arrived**, not as it stands now that the payment has landed.

**A payment is never part of its own baseline.** Only `payment.executed` enters
a vendor's history — a requested payment is a claim, not a fact. Without that,
"is this unusual" quietly answers itself and every payment looks normal.

---

## 4. Where a model is, and is not

Nowhere, currently — and that is a position rather than an omission.

Every control here is arithmetic and date logic over structured records. There
is no free text in the pipeline: no bank narration to parse, no invoice PDF to
read, no policy prose to interpret. A language model adds nothing to *"is
₹18.5L more than three standard deviations from this vendor's median"*, and
introduces a way to get it wrong.

The places a model **would** earn its place, and where it would go:

| Task | Why a model | Where it attaches |
|---|---|---|
| Reading invoice PDFs and bank narration | genuinely unstructured text | a connector, before the event model |
| Interpreting a policy written in prose | ambiguity is the point | compile to a `Policy`, reviewed by a human |
| Summarising a week of exceptions | many findings, one narrative | on top of the decision log, read-only |

Note what all three have in common: the model produces a **candidate**, and
something deterministic checks it. None of them decide anything about money.

The [challenge feature](docs/demo.md) is the clearest case. Asked *"what would
make you approve this?"*, the platform removes that finding, re-runs the
decision engine, and reports the verdict that actually comes out. A model asked
the same question produces a fluent sentence nobody can check. This produces one
a reviewer can act on.

---

## 5. Refusal is an output

Four verdicts, and they route to different places:

| Verdict | What happens |
|---|---|
| `allow` | proceeds |
| `review` | a human looks at it |
| `block` | stopped |
| `escalate` | stopped, and a controller is told |

A fifth state matters as much: `evaluated = False`, meaning **no control applies
to this event type**. A vendor rename is not a money movement. Calling it a
review would bury real exceptions under routine traffic; calling it "checked and
fine" would be a lie. It is neither, and coverage metrics count it separately so
a gap in the control set shows up as coverage falling rather than hiding inside
a pile of allows.

---

## 6. Evidence, and why it is not a log line

Every finding points at something a reviewer can go and look at:

```
FAIL PAY-001   Bank account changed 2 days before a payment of ₹27,00,000
       vendor         ven_02         account changed on 2026-07-19
       bank_account   acct_mule_77   current account, first seen 2026-07-19
       bank_account   acct_02        previous account
```

*"This looks risky"* is an opinion. The above is evidence, and it survives being
shown to an auditor who was not in the room.

Decisions are **hash-chained**: each is hashed together with the one before it,
so altering or removing one breaks every hash downstream. Reading the chain tip
and appending to it is atomic — two concurrent decisions chaining onto the same
predecessor would fork the log, which is the one thing a tamper-evident chain
cannot survive.

A human override is chained too, separately. The original decision is **never
edited**. Both stand, in order, because what an auditor needs is the pair: what
the platform concluded, and what a person did about it.

---

## 7. How it is measured, and why not to believe it

Ordinary traffic and planted attacks, scored against known labels:

```
precision 100%   recall 100%   false positives 0   missed attacks 0
```

**The same author wrote the attacks and the controls.** That number says the
controls catch the frauds that author imagined. It says nothing about the ones
they did not, and an attacker is not constrained by anyone's imagination.

**The false-positive count is the more trustworthy figure.** Nine in ten events
are ordinary purchasing, and flagging them would be an unforced error the
scenario had every chance to catch. Three separate bugs were found exactly this
way — see the README.

A test also asserts each attack is caught **by the control meant to see it**.
Catching one for the wrong reason is luck, and it hides a dead control until the
day it matters.

---

## 8. Alternatives rejected

**A model reading transactions directly.** No auditable evidence, nondeterministic
at exactly the point where reproducibility matters most, and worse at arithmetic
than arithmetic. The measured result argues the same way: every attack here is
caught by deterministic logic.

**A single risk score.** Collapsing risk and confidence into one number is the
intuitive design and it destroys the distinction between *"this is dangerous"*
and *"I do not understand this"* — which need opposite responses.

**Confidence-based escalation only.** Escalating when a component reports low
confidence misses the dangerous case: a rule that is confidently wrong. Escalation
here is triggered by the *kind* of evidence, not the number attached to it.

**Kafka and Postgres now.** Both are right eventually and neither is right today.
They would make the project impossible to clone and run, which is the property
that makes every number in it checkable by a stranger.

---

## 9. Module map

| Module | Responsibility |
|---|---|
| `events.py` | The canonical event. Integer minor units, content-addressed ids. |
| `store.py` | Append-only log, idempotent, replayable, dead-letter, chains |
| `twin.py` | Digital twin — a fold over the log |
| `controls.py` | Nine deterministic controls, evidence-producing |
| `policy.py` | Thresholds as versioned data |
| `decide.py` | Risk ⊥ confidence → verdict |
| `engine.py` | The fabric: ingest → fold → evaluate → decide → chain |
| `challenge.py` | What would change this decision, by recomputing |
| `lab.py` | Adversarial injection against live state |
| `measure.py` | Precision, recall, false positives, coverage |
| `benchmark.py` | Throughput and latency percentiles at volume |
| `web.py` | The cockpit |
| `cli.py` | Terminal entry points |
| `docs.py` | Renders `docs/` from the code so it cannot drift |

---

## 10. What production needs that this does not have

Stated plainly, because the gap is the honest part.

- **Connectors.** Nothing reads a real ERP or bank. The event model is designed
  for it; no adapter exists.
- **Enforcement.** Preventive control is *decided*, not *applied*. `intercepted`
  reports what would have been held. Wiring it to a payment rail is a
  organisational change as much as a technical one.
- **Postgres, and a real broker.** SQLite and an in-process log stop being right
  somewhere above one machine.
- **Multi-tenancy, RBAC, encryption at rest.** The cockpit binds to loopback and
  has no authentication, which is the only reason that is currently acceptable.
- **Shadow mode against real outcomes.** The measurement compares against labels
  its own author wrote. Running against real transactions and comparing to what
  humans actually decided is the only test that would mean anything.
- **ML and behavioural graphs.** Vendor behaviour today is a median and a spread.
  That is enough to catch an 87× outlier and not enough to catch a slow drift.
