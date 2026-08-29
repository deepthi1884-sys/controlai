# ControlAI

**A real-time financial control fabric.** Events from an organisation's
financial systems arrive continuously; each one is evaluated against policy and
learned behaviour, decided with evidence, and recorded in a chain nobody can
quietly edit.

**New here?** [docs/demo.md](docs/demo.md) evaluates the whole thing in ten
minutes with no installs. [ARCHITECTURE.md](ARCHITECTURE.md) explains why it is
shaped this way, and [docs/decisions.md](docs/decisions.md) records every design
call with the alternative that was rejected.

---

## What this is, and what it is not

The specification behind this describes 54 sections and thirteen build phases,
and estimates **44 to 69 weeks**. This is **Stages 0–4** of that, built
properly rather than all of it sketched badly:

| Built | Not built |
|---|---|
| Control cockpit — queue, drill-down, evidence | dashboards beyond one page |
| Submit · break · challenge · override | hooks into a real approval workflow |
| Canonical event model, 20 event types | ERP / bank / procurement connectors |
| Append-only log — idempotent, replayable, dead-lettered | Kafka, multi-tenancy, RBAC |
| Financial digital twin, rebuildable to any past moment | ML risk models, graph analytics |
| Nine deterministic controls with evidence | AI investigation agents |
| Policy-as-code, versioned | Continuous learning, model governance |
| Decision engine — risk and confidence held apart | Preventive hooks into real payment rails |
| Hash-chained decision log | Dashboard, natural-language interface |

Preventive control is *decided* but not *enforced*: `intercepted` reports what
would have been held, because nothing here is wired to a payment rail. That is
the honest state of it.

---

## The idea the whole thing turns on

> **Risk and confidence are different numbers, and averaging them destroys the
> only one that matters.**

Risk is how bad it would be if something is wrong. Confidence is how sure the
platform is that it understood the situation at all.

```
risk 90, confidence 0.95   →  BLOCK    sure, and serious
risk 90, confidence 0.42   →  REVIEW   looks serious, but we may have misread it
risk 10, confidence 0.40   →  REVIEW   nothing looks wrong, but we did not check enough
```

That last line is the one most systems get wrong. A control that could not run
returns `INSUFFICIENT_DATA`, which lowers confidence **without** lowering risk —
so missing data produces a review, never a quiet approval.

**Uncertainty is not safety.** A system that cannot tell "this is fine" from "I
could not check" will eventually approve something nobody looked at.

The engine also refuses to *block* on low confidence. Stopping a legitimate
payment has a real cost to a real supplier, and doing it on evidence the
platform is unsure of just trades one failure for another.

---

## Running it

Standard library only. No installs, no broker, no credentials.

```bash
python -m controlai.cli serve
```

Opens the control cockpit: the exception queue first, every row drilling into
the controls that ran, what each found, and the evidence it rested on. Bound to
`127.0.0.1` — this reads an organisation's entire financial history and has no
authentication.

```bash
python -m controlai.cli demo
```

```bash
python -m controlai.cli attack list && python -m controlai.cli attack bank
```

```bash
python -m controlai.cli bench
```

```bash
python -m controlai.cli explain <event_id>
```

```bash
for t in core web interactive docs; do python tests/test_$t.py; done
```

---

## Measured

A month of synthetic traffic — 274 events, eight of them fraudulent — scored
against known labels:

```
  control points evaluated   108
  events with no control     166   (coverage 39.4%)

  precision                  100.0%
  recall                     100.0%
  false positives            0   (0.0% of ordinary traffic)
  MISSED ATTACKS             0
```

Six attack patterns, all caught: duplicate invoice, inflated invoice, vendor
bank change before a payout, split payments below an approval threshold, a fake
vendor with no history, and two "different" suppliers sharing one bank account.

### Why you should not believe that 100%

**The same author wrote the attacks and the detectors.** That number says the
controls catch the frauds I thought of. It says nothing about the ones I did
not, and a real attacker is not constrained by my imagination.

The honest version of this test uses real transaction data with real outcomes,
or attacks designed by someone who has not seen the control set. Until then,
read the table as a regression test rather than as evidence of effectiveness.

**The false-positive number is the one worth trusting more.** 90% of the events
are ordinary purchasing, and flagging them would be an unforced error the
scenario had every chance to catch. A control system that cries wolf teaches its
users to ignore it, at which point catching every attack is worth nothing.

---

## What a reviewer can actually do

Four things, all on the real engine. Nothing is staged, and a test pins each.

**Submit a payment.** Choose a vendor, enter an amount, watch it appended to the
log, folded into the twin, run through every applicable control, decided and
chained.

**Break the controller.** Eight fraud patterns, each built against *this*
organisation's real vendors and their real history. The verdict is whatever the
engine returns.

```
  duplicate   Duplicate invoice          review    risk 35   INV-002 fired
  inflate     Inflated invoice           review    risk 35   INV-001 fired
  bank        Bank account redirected    escalate  risk 98   PAY-001 fired
  split       Split payment              block     risk 100  PAY-003 fired
  ghost       Fake vendor                review    risk 35   VEN-002 fired
  shared      Shared bank account        review    risk 80   VEN-001 fired
  noreceipt   Missing goods receipt      escalate  risk 100  PAY-005 fired
  unusual     Unusual amount             escalate  risk 100  PAY-002 fired
```

A test asserts each attack is caught **by the control meant to see it**.
Catching one for the wrong reason is luck, and a control that never fires is
dead code nobody notices until the day it matters.

**Challenge the decision.** *What would make you approve this?* Each answer is
the verdict the engine **actually returns** when that finding is treated as
resolved and the decision recomputed — not a guess about what might help. Ask a
language model and you get a fluent sentence nobody can check. Here a reviewer
can act on it: resolve exactly these findings, and the verdict becomes exactly
this. What survives even after every fix is named separately.

**Override it.** A human accepts or rejects, with their name and their grounds.
The original decision is never edited — both stand, in order, in their own
chain. The pair is what an auditor needs.

Live activity is deliberately kept **out of the scored baseline**. An attack
fired from the lab carries no label, so folding it into the published precision
would let the demo improve its own numbers with every click. A test fails if
that ever changes.

---

## At volume

```
  events processed       6434
  control points         2572
  throughput             11343 events/sec

  latency per event, end to end (append, fold, control, decide, record)
    median               0.05 ms
    p95                  0.28 ms
    p99                  0.46 ms

  decision chain         intact
  precision / recall     100.0% / 100.0%
  false positives        0  (0.00% of ordinary traffic)
```

Latency covers the whole path including the chained write, because that is what
a payment workflow would wait on. Percentiles rather than an average: a mean
hides the slow tail, and the slow tail is what times out.

---

## What broke while building it

**Every invoice failed the three-way match.** 49 of them, for "no goods
receipt". Goods routinely arrive *after* the invoice, so the receipt cannot be
checked at invoice time — the three-way match belongs at payment, where paying
for goods nobody recorded receiving is a real finding. False positives fell from
77.8% to 28.3%.

**Every vendor's first payment was flagged.** The "large first payment" ceiling
was ₹5,000 against ordinary purchases of ₹58,000. The threshold was wrong, but
so was the logic: a large first payment backed by a purchase order and a
recorded goods receipt is a new supplier being paid properly. The control now
fires only when nothing but the invoice corroborates it.

**A vanishing standard deviation made ordinary payments look infinite.** With
three near-identical payments the spread collapses to nearly zero, and the next
value reads as wildly anomalous. Small samples do not get to make confident
claims: four settled payments minimum, and a proportional floor under the
spread.

**SQLite connections cannot cross threads.** The store opened its connection on
one thread and the web handler answered on another. The single-threaded
`HTTPServer` hid it — that was luck, not design, and any real server would have
broken immediately. The connection is now shared explicitly and every statement
runs under a lock, with reading the chain tip and appending to it held atomic so
two concurrent decisions cannot fork the log.

**The split-payment control had never once fired.** The approval threshold
defaulted to ₹10,000 against ordinary purchases of ₹58,000 — so every routine
payment tripped the approval warning, and nothing was ever *below* the threshold
to be split. The attack was being caught by the amount-anomaly control instead,
and the measurement reported it as working.

**Then recurring payments started looking like fraud.** With a realistic
threshold and a seven-day window, two ordinary weekly payments to one vendor
summed past it and read as evasion — false positives hit 20%. A vendor paid
weekly has payments exactly seven days apart; someone chopping up a payment does
it in one sitting. Three-day window, plus a cap on how far past the threshold a
cluster may sit: evasion lands just the other side of a limit, a busy week
clears it by miles.

**Two lab attacks sat under the thresholds they existed to trip.** Their amounts
were an order of magnitude short. Both were still caught — by the wrong control,
which is luck rather than a control.

**`CRITICAL` could not block on its own.** Weighted 60 against a block threshold
of 75, so "bank account changed two days before a ₹27L payout" needed a second
finding to keep it company. A test caught it. If a control's failure is not
sufficient alone, it is not critical — the fix is to lower the control, not
raise the threshold.

**And one label was wrong, not one detector.** Two payments were counted as
false alarms when they were the first two legs of the split-payment attack; I
had labelled only the third. Ground truth has to describe what was actually
done, not what the detector happens to notice.

---

## Design notes

**SQLite, not Postgres and Kafka.** The schema maps to Postgres unchanged and
the append/read interface is what a partitioned topic would expose, so the
substitution is confined to one file. It buys a system that runs from a clone
with nothing installed, which matters more today than scale it does not yet
need.

**The twin is never the source of truth.** It is a fold over the log, so it can
always be rebuilt, and any past moment reconstructed. A test asserts a rebuilt
twin equals the incremental one.

**A payment is never part of its own baseline.** Only `payment.executed` enters
a vendor's history — a requested payment is a claim, not a fact. Otherwise "is
this unusual for this vendor" quietly answers itself.

**Controls produce evidence, not opinions.** Every finding points at something
a reviewer can go and look at: a PO number, a prior invoice, a policy version.

---

## Status

- [x] Event model and canonical ontology
- [x] Append-only log — idempotent, replayable, dead-letter
- [x] Financial digital twin
- [x] Nine deterministic controls
- [x] Policy-as-code, versioned per decision
- [x] Decision engine with risk and confidence separated
- [x] Hash-chained decision log, tamper detection tested
- [x] Adversarial scenarios and measured effectiveness
- [x] Control cockpit
- [x] Submit, break, challenge, override
- [x] Handover documentation, part of it generated from the code —
      44 tests across four suites
- [x] Benchmark — throughput, latency percentiles, effectiveness at scale
- [ ] Connectors to real financial systems
- [ ] ML risk models and behavioural graph
- [ ] AI investigation agents
- [ ] Preventive enforcement wired to a payment rail
- [ ] Shadow-mode comparison against real human outcomes

Python 3.14, standard library only.
