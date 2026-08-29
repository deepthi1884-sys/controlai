# Decisions

Why things are the way they are. Written for whoever inherits this and asks
*"why on earth did they do that?"* — each entry names the alternative that was
rejected and what it would have cost.

---

## Risk and confidence are separate numbers

**Decision.** Compute how bad a finding would be, and how much of the picture
was actually checkable, independently. Never average them.

**Alternative rejected.** A single risk score, which is what almost everything
does.

**Why.** The two answer different questions and demand opposite responses. A
combined score cannot distinguish *"this is dangerous"* from *"I do not
understand this"*, and both end up in the middle of the range where nothing
happens. Keeping them apart is what makes `risk 10, confidence 0.40 → REVIEW`
possible: nothing looks wrong, but too little was checked to say so.

**Consequence.** Missing data can never produce an approval, and the platform
refuses to block on evidence it is unsure of.

---

## A control that could not run has not passed

**Decision.** `INSUFFICIENT_DATA` is a first-class outcome, distinct from
`pass`, and it costs confidence without lowering risk.

**Alternative rejected.** Treating an unrunnable control as a pass, or skipping
it silently.

**Why.** An invoice with no matching purchase order in the system is exactly the
one worth looking at. A pipeline that treats "no data" as "no problem" is
optimised to miss precisely the cases it exists to find.

---

## No control applying is not an exception

**Decision.** An event no control covers is marked `evaluated = False` and
counted in a separate coverage figure.

**Alternative rejected.** Routing it to review (the safe-looking option), or
counting it as a clean allow.

**Why.** A vendor rename is not a money movement. Reviewing every one buries
real exceptions under routine traffic until the queue gets ignored, which is the
failure mode that kills control systems in practice. Counting them as clean
allows inflates every number and hides a control gap. Coverage makes a gap
visible as coverage falling.

---

## `CRITICAL` must be sufficient on its own

**Decision.** A critical failure is weighted above the block threshold, so one
is enough to stop a payment.

**Alternative rejected.** A gentler weighting where several findings must
combine.

**Why.** *"Vendor bank account changed two days before a ₹27L payout"* should not
need a second finding to keep it company. If a control's failure is not
sufficient alone, it is not critical — and the fix is to lower that control's
severity, not to raise the threshold. A test caught this: the word did not mean
what it said.

---

## The twin is a fold, never a source of truth

**Decision.** All state is derived from the event log and can be rebuilt.

**Alternative rejected.** Mutable tables of current vendor balances and
profiles, updated in place.

**Why.** A control asking *"is this unusual for this vendor"* needs the answer as
it stood **when the payment arrived**. A mutable table only knows now. Being able
to wind the twin back to any sequence number is also what makes shadow mode
possible at all — replay a real month and compare what the platform would have
decided against what humans actually did.

**Cost.** Rebuilding is O(events). Fine at 6,434; a snapshotting scheme becomes
necessary well before a million.

---

## A payment is never part of its own baseline

**Decision.** Only `payment.executed` enters a vendor's payment history. A
requested payment is a claim, not a fact.

**Why.** Otherwise the fold happens before the control runs, the payment lands
in the median it is being compared against, and every payment looks normal. This
is subtle enough that it has its own test.

---

## Thresholds that quietly killed a control

Two defaults were wrong in ways that made a control useless while the
measurement reported success. Both are worth understanding before changing them.

**The approval threshold was ₹10,000** against ordinary purchases of ₹58,000.
Every routine payment tripped the approval warning, and — worse — nothing was
ever *below* the threshold, so the split-payment control could never fire.
Splitting a payment to duck an approval you are already over is meaningless. The
attack was being caught by the amount-anomaly control instead, and nothing said
so.

**Then a seven-day splitting window made recurring payments look like fraud.**
With a realistic threshold, two ordinary weekly payments to one vendor summed
past it and read as evasion. False positives hit 20%. A vendor paid weekly has
payments exactly seven days apart; someone chopping up a payment does it in one
sitting. Now: a three-day window, plus a cap on how far past the threshold a
cluster may sit — evasion lands just the other side of a limit, a busy week
clears it by miles.

**The lesson.** A control that never fires is indistinguishable from a control
that works, unless something checks *which* control caught each attack. A test
now asserts each attack is caught by the control meant to see it.

---

## Small samples do not get to be confident

**Decision.** A vendor needs four settled payments before anomaly detection
applies, and the standard deviation has a proportional floor under it.

**Why.** With three near-identical payments the spread collapses to nearly zero
and the next value reads as infinitely anomalous. That produced a run of false
positives that looked like a detection breakthrough.

---

## SQLite rather than Postgres and Kafka

**Decision.** One SQLite file, an in-process append-only log.

**Alternative rejected.** The Postgres + Kafka stack the specification calls
for.

**Why.** Both are correct eventually and neither is correct today. What SQLite
buys is a system a stranger can clone and run with nothing installed, which is
the property that makes every number in this repository checkable rather than
claimed. The schema maps to Postgres unchanged and the append/read interface is
what a partitioned topic would expose, so the substitution is confined to
`store.py`. When throughput demands it, that file changes and nothing above it
does.

**Known cost.** One writer. No horizontal scale. Measured at 11,343 events/sec
on a laptop, which is far past what this needs today.

---

## The connection is shared across threads, under a lock

**Decision.** `check_same_thread=False` plus an `RLock` around every statement.

**Why.** The store opened its connection on one thread and the web handler
answered on another. The single-threaded `HTTPServer` hid it — that was luck,
not design, and any real server would have broken immediately. Reading the chain
tip and appending to it is held atomic: two concurrent decisions chaining onto
the same predecessor would fork the log.

---

## Challenge recomputes; it does not narrate

**Decision.** *"What would make you approve this?"* removes the finding, re-runs
the decision engine, and reports the verdict that actually comes out.

**Alternative rejected.** Asking a language model.

**Why.** A model produces a fluent, plausible sentence about what might help,
and there is no way to check it. Recomputation produces something a reviewer can
act on: resolve exactly these findings and the verdict becomes exactly this. A
claim about money that cannot be checked is worth less than a smaller claim that
can.

---

## An override never edits the decision

**Decision.** Human decisions are appended to their own chain. The original
verdict is immutable.

**Why.** What an auditor needs is the pair — what the platform concluded, and
what a person did about it. A record that only shows the final state cannot
answer *"did anyone disagree, and on what grounds?"*

---

## Live activity stays out of the scored baseline

**Decision.** Attacks fired from the adversarial lab are tracked separately and
never enter the published precision and recall.

**Why.** Lab injections carry no ground-truth labels. Folding them in would move
the numbers with every click, which means a demo could improve its own published
effectiveness by being used. A test fails if that ever changes.

---

## Documentation is generated from the code

**Decision.** `docs/controls.md`, `docs/policy.md` and `docs/data-model.md` are
rendered by `python -m controlai.cli docs`, and a test fails if the committed
files have drifted.

**Why.** A control catalogue maintained by hand goes stale the first time
somebody changes a threshold and forgets. This turns stale documentation into a
failing build rather than a discovery six months later.
