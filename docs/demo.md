# Evaluating this in ten minutes

Written for someone who has just cloned the repository and wants to decide
whether it does what it claims. No installs, no keys, no network.

```bash
git clone https://github.com/deepthi1884-sys/controlai && cd controlai
```

---

## 1. Check that it runs, and that the tests are real

```bash
for t in core web interactive; do python tests/test_$t.py; done
```

38 tests, three suites. Two worth opening rather than trusting:

`test_uncertainty_is_never_safety` in `tests/test_core.py` — the decision matrix
the platform is built on. It asserts that a serious finding the platform is
unsure about goes to a human rather than being blocked, **and** that a clean
result nobody could verify also goes to a human rather than being allowed.

`test_live_injections_stay_out_of_the_score` in `tests/test_interactive.py` —
proves the demo cannot improve its own published numbers by being used.

---

## 2. See a month of traffic scored

```bash
python -m controlai.cli demo
```

274 events, 8 of them fraudulent. Precision, recall, false positives, missed
attacks, and per-attack results.

**The 100% is the least interesting number on that screen**, and the README says
why: the same author wrote the attacks and the controls. The figure worth
weighing is `false positives: 0` — nine in ten events are ordinary purchasing,
and flagging them would be an unforced error the scenario had every chance to
catch. It did catch three, during development.

---

## 3. Attack it yourself

```bash
python -m controlai.cli attack list
python -m controlai.cli attack bank
```

Eight fraud patterns. Each is built against the loaded organisation's **real
vendors and their real history**, not a fixture, and goes through the same code
path as everything else.

```
  verdict      ESCALATE
  risk         98 of 100
  confidence   70%
  PAY-001 fired     yes

  FAIL PAY-001   Bank account changed 0 day(s) before a payment of ₹4,74,321.04.
  FAIL PAY-002   ₹4,74,321.04 against a usual ₹59,290.13 — 87.5 times the normal spread.
  ???? PAY-005   Payment names invoice lab_inv_redirect, which this platform has never seen.
```

Read the last line. That `????` is a control that **could not run** — and it is
why confidence sits at 70% rather than 100% despite risk 98. The platform is
telling you what it does not know, unprompted.

---

## 4. Open the cockpit

```bash
python -m controlai.cli serve
```

The exception queue comes first, worst first, because that is the work. Tiles
below it are reassurance.

Click any row for the full trace: which controls ran, what each found, the
evidence each rested on, and the hashes linking it to the decision before.

On the same page:

- **Submit a payment** — pick a vendor, enter an amount, watch it evaluated
- **Break the controller** — eight buttons, live injection
- **Challenge this decision** — see below
- **Human decision** — override with your name and grounds

---

## 5. The part worth arguing with

On any blocked decision, the **Challenge** section answers *"what would make you
approve this?"*

Each line is the verdict the decision engine **actually returns** when that
finding is treated as resolved and the decision recomputed. It is not a
description of what might help.

```
  resolve PAY-001 → ESCALATE (risk 98)
      Verify the new bank account by calling the vendor on a number held
      before the change, never one supplied with it.

  Still outstanding even then: PAY-005 — payment names an invoice this
  platform has never seen.
```

So the honest answer to *"the bank change is legitimate, approve it"* is **no,
and here is what is still unresolved**. That exchange is the point of the whole
system.

Ask a language model the same question and you get a fluent sentence nobody can
check. This one a reviewer can act on.

---

## 6. Check the chain

```bash
python -m controlai.cli verify
```

Then break it deliberately — edit a decision's body in the SQLite file — and run
it again. It names the first altered entry.

Overrides live in their own chain. The original decision is never edited, so the
record shows what the platform concluded **and** what a person did about it.

---

## 7. Push it

```bash
python -m controlai.cli bench
```

6,434 events. Throughput, and latency as percentiles rather than an average —
end to end, including the chained write, because that is what a payment workflow
would wait on.

---

## What to be sceptical about

The README and [ARCHITECTURE.md §10](../ARCHITECTURE.md) list this in full. The
short version:

- **Synthetic data, and the attacks share an author with the controls.** The
  effectiveness figure is a regression test, not evidence about real fraud.
- **No connectors.** Nothing reads a real ERP or bank.
- **Preventive control is decided, not enforced.** `intercepted` reports what
  *would* have been held.
- **Vendor behaviour is a median and a spread.** Enough to catch an 87× outlier;
  not enough to catch a slow drift.
- **No authentication.** The cockpit binds to loopback, which is the only reason
  that is acceptable.
