# Roadmap

Where this is, and what each step after it would actually take. Version numbers
are honest about scope rather than aspirational.

---

## v0.1 — Live control engine · **here now**

Events in, evidence-backed verdicts out, chained and measurable.

- Canonical event model, 20 types
- Append-only log: idempotent, replayable, dead-lettered
- Digital twin, rebuildable to any past moment
- Nine deterministic controls
- Policy as versioned data
- Decision engine with risk and confidence held apart
- Hash-chained decisions, separately chained human overrides
- Control cockpit: queue, drill-down, submit, attack, challenge, override
- Adversarial lab and measured effectiveness
- 38 tests, benchmark at 6,434 events

**What it cannot do:** read a real system, or stop a real payment.

---

## v0.2 — One real connector

The single largest jump in usefulness, and the smallest in code.

- One accounting or ERP source, ingesting over webhook or API
- Field mapping into the canonical event, with the mapping itself versioned
- Backfill: replay a real historical month through the engine
- **Shadow mode** — decide on everything, act on nothing, and compare against
  what humans actually did

Shadow mode is the point of this version. Every number in v0.1 is measured
against labels its own author wrote; shadow mode is the first time the platform
is scored by reality. Expect the effectiveness figures to fall, and expect that
fall to be the most valuable information the project has produced.

---

## v0.3 — Enforcement

- Preventive hooks into an approval or payment workflow
- Configurable fail-safe: what happens when the platform is unreachable
- Break-glass path with its own audit
- Reviewer SLAs, so a held payment cannot sit forever

The engineering here is modest. The organisational work — agreeing that software
may hold a supplier payment, and who answers for it when it is wrong — is not,
and should not be underestimated.

---

## v0.4 — Behavioural depth

Vendor behaviour today is a median and a spread. Enough to catch an 87× outlier;
useless against a slow drift, and blind to relationships.

- Seasonality and cadence, so a quarterly vendor is not an anomaly nine months a year
- Entity relationship graph: shared addresses, directors, circular payment chains
- Employee and department profiles
- Anomaly models where a rule genuinely cannot express the pattern — with the
  same rule as everywhere else: the model produces a candidate, something
  deterministic checks it

---

## v0.5 — Multi-tenant and secure

Everything in [security.md](security.md) that currently says *not defended*.

- Authentication, authorisation, hard tenant isolation
- Encryption at rest, secrets management
- Postgres and a real broker — `store.py` changes, nothing above it does
- External anchoring of chain digests
- Observability: control execution rates, model drift, decision latency

---

## v1.0 — Enterprise control fabric

Several connectors, continuous control monitoring, model governance with
staged rollout and rollback, and the compliance work — SOC 2, and whatever the
jurisdiction demands of software that touches payments.

---

## What would change the order

The plan above assumes the useful thing is depth of control. Two findings would
reorder it:

**If shadow mode shows high false positives on real data**, everything stops
until that is fixed. A control system that cries wolf gets ignored, and an
ignored control system is worse than none because it manufactures the appearance
of coverage.

**If the connector work turns out to dominate**, the ontology is wrong. The
whole claim of system-independence rests on the event model absorbing whatever a
source throws at it. If each new connector needs engine changes, that is a
design failure worth stopping to correct rather than routing around.
