# ControlAI

**A real-time financial control fabric.** Events from an organisation's
financial systems arrive continuously; each one is evaluated against policy and
learned behaviour, decided with evidence, and recorded in a chain nobody can
quietly edit.

---

## What this is, and what it is not

The specification behind this describes 54 sections and thirteen build phases,
and estimates **44 to 69 weeks**. This is **Stages 0–4** of that, built
properly rather than all of it sketched badly:

| Built | Not built |
|---|---|
| Control cockpit — queue, drill-down, evidence | dashboards beyond one page |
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
python -m controlai.cli explain <event_id>
```

```bash
python tests/test_core.py && python tests/test_web.py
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
- [x] Control cockpit — 27 tests across two suites
- [ ] Connectors to real financial systems
- [ ] ML risk models and behavioural graph
- [ ] AI investigation agents
- [ ] Preventive enforcement wired to a payment rail
- [ ] Shadow-mode comparison against real human outcomes

Python 3.14, standard library only.
