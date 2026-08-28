"""Properties the control fabric has to hold.

The decision matrix in `test_uncertainty_is_never_safety` is the one that
matters most. Everything else here guards plumbing; that one guards the idea
the platform is built on.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from controlai.controls import (ControlResult, Evidence, Outcome, Severity,  # noqa: E402
                                run_controls)
from controlai.decide import Verdict, decide, score_confidence, score_risk  # noqa: E402
from controlai.engine import ControlFabric  # noqa: E402
from controlai.events import EntityType, EventType, FinancialEvent  # noqa: E402
from controlai.measure import measure  # noqa: E402
from controlai.policy import DEFAULT, Policy  # noqa: E402
from controlai.scenarios import build  # noqa: E402
from controlai.store import EventStore  # noqa: E402
from controlai.twin import Twin  # noqa: E402


def _event(**kw) -> FinancialEvent:
    base = dict(event_type=EventType.PAYMENT_REQUESTED,
                occurred_at="2026-06-01", organization_id="org",
                entity_type=EntityType.PAYMENT, entity_id="pay_1",
                source_system="test", amount_minor=100_000)
    base.update(kw)
    return FinancialEvent(**base)


def _control(outcome: Outcome, severity: Severity) -> ControlResult:
    return ControlResult("X-001", "test", outcome, severity, "because")


# -- events ---------------------------------------------------------------
def test_same_content_is_the_same_event() -> None:
    assert _event().event_id == _event().event_id


def test_different_amount_is_a_different_event() -> None:
    """An invoice corrected to a new amount is a new fact, not a re-delivery."""
    assert _event().event_id != _event(amount_minor=200_000).event_id


# -- store ----------------------------------------------------------------
def test_appending_twice_stores_once() -> None:
    with EventStore() as store:
        first = store.append(_event())
        second = store.append(_event())
        assert first.accepted and second.duplicate
        assert store.count() == 1


def test_malformed_events_are_parked_not_dropped() -> None:
    with EventStore() as store:
        assert store.ingest({"event_type": "nonsense"}) is None
        assert store.count() == 0
        assert len(store.dead_letters()) == 1


def test_decision_chain_detects_tampering() -> None:
    fabric = ControlFabric("org")
    fabric.process(_event())
    ok, _ = fabric.store.verify_decisions()
    assert ok

    fabric.store._db.execute(
        "UPDATE decisions SET body = ? WHERE seq = 1", ('{"verdict":"allow"}',))
    bad, message = fabric.store.verify_decisions()
    assert not bad and "altered" in message


# -- twin -----------------------------------------------------------------
def test_rebuilding_gives_the_same_state() -> None:
    """The twin is a fold, never a source of truth."""
    scenario = build()
    fabric = ControlFabric("org_demo")
    fabric.process_many(scenario.events)

    live = {v.vendor_id: v.paid_amounts for v in fabric.twin.vendors.values()}
    rebuilt = fabric.rebuild()
    assert {v.vendor_id: v.paid_amounts for v in rebuilt.vendors.values()} == live


def test_a_payment_is_not_part_of_its_own_baseline() -> None:
    """Otherwise "is this unusual for this vendor" answers itself."""
    twin = Twin("org")
    twin.apply(1, _event(event_type=EventType.PAYMENT_REQUESTED,
                         entity_id="pay_x",
                         payload={"vendor_id": "ven_1"}))
    assert twin.vendor("ven_1").paid_amounts == []


def test_short_history_does_not_produce_confident_anomalies() -> None:
    """Two near-identical payments must not make a third look infinite."""
    twin = Twin("org")
    vendor = twin.vendor("ven_1")
    vendor.paid_amounts = [100_000, 100_000, 100_000]
    assert vendor.is_new
    assert vendor.deviation(180_000) == 0.0


# -- the core idea --------------------------------------------------------
def test_uncertainty_is_never_safety() -> None:
    """Risk and confidence are separate, and low confidence never allows.

    A control that could not run lowers confidence without lowering risk, so
    missing data must produce a review -- never a quiet approval.
    """
    policy = DEFAULT

    sure_and_serious = [_control(Outcome.FAIL, Severity.CRITICAL)]
    assert decide(_event(), sure_and_serious, policy).verdict in (
        Verdict.BLOCK, Verdict.ESCALATE)

    # Same seriousness, but half the picture could not be checked.
    unsure = [_control(Outcome.FAIL, Severity.CRITICAL),
              _control(Outcome.INSUFFICIENT_DATA, Severity.HIGH),
              _control(Outcome.INSUFFICIENT_DATA, Severity.MEDIUM)]
    assert decide(_event(), unsure, policy).verdict is Verdict.REVIEW

    # Nothing looks wrong, but we could not check. Still not an allow.
    blind = [_control(Outcome.PASS, Severity.INFO),
             _control(Outcome.INSUFFICIENT_DATA, Severity.CRITICAL)]
    assert decide(_event(), blind, policy).verdict is Verdict.REVIEW


def test_a_pile_of_small_findings_is_not_a_critical_one() -> None:
    many_small = [_control(Outcome.FAIL, Severity.LOW) for _ in range(10)]
    one_critical = [_control(Outcome.FAIL, Severity.CRITICAL)]
    assert score_risk(many_small) < score_risk(one_critical)


def test_no_control_applying_is_not_an_exception() -> None:
    """A vendor rename is not a money movement and must not fill the queue."""
    decision = decide(_event(event_type=EventType.VENDOR_UPDATED), [], DEFAULT)
    assert decision.verdict is Verdict.ALLOW
    assert decision.evaluated is False


def test_clean_controls_are_confident() -> None:
    confidence, unknowns = score_confidence([_control(Outcome.PASS, Severity.INFO)])
    assert confidence == 1.0 and not unknowns


# -- end to end -----------------------------------------------------------
def test_every_planted_attack_is_caught() -> None:
    scenario = build()
    fabric = ControlFabric("org_demo")
    m = measure(fabric.process_many(scenario.events), scenario)
    assert not m.false_negative, m.missed_attacks


def test_ordinary_traffic_is_left_alone() -> None:
    """The number that decides whether anyone would use this.

    A control system that flags ordinary purchasing teaches its users to ignore
    it, at which point catching every attack is worth nothing.
    """
    scenario = build()
    fabric = ControlFabric("org_demo")
    m = measure(fabric.process_many(scenario.events), scenario)
    assert m.false_positive_rate <= 0.05, m.false_positive[:10]


def test_replayed_events_do_not_double_count() -> None:
    scenario = build()
    fabric = ControlFabric("org_demo")
    fabric.process_many(scenario.events)
    before = fabric.summary()

    again = fabric.process_many(scenario.events)
    assert all(p.duplicate for p in again)
    assert fabric.summary()["events"] == before["events"]
    assert fabric.summary()["decisions"] == before["decisions"]


def test_policy_version_is_recorded_on_every_decision() -> None:
    """"Why was this allowed in March" needs an answer after April's edit."""
    fabric = ControlFabric("org", policy=Policy(version="strict-v2"))
    fabric.process(_event())
    assert all(d["policy_version"] == "strict-v2"
               for d in fabric.store.decisions())


def test_findings_carry_evidence_not_opinions() -> None:
    scenario = build()
    fabric = ControlFabric("org_demo")
    processed = fabric.process_many(scenario.events)

    failures = [c for p in processed for c in p.decision.controls
                if c.outcome is Outcome.FAIL]
    assert failures
    for c in failures:
        assert c.explanation
        # Every failure points at something a reviewer can go and look at.
        if c.control_id not in ("INV-001",):
            assert c.evidence, c.control_id


if __name__ == "__main__":
    import traceback

    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    fns = [(n, f) for n, f in sorted(globals().items())
           if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in fns:
        try:
            fn()
            print("  PASS  %s" % name)
        except Exception:
            failed += 1
            print("  FAIL  %s" % name)
            traceback.print_exc()
    print("\n%d passed, %d failed" % (len(fns) - failed, failed))
    raise SystemExit(1 if failed else 0)
