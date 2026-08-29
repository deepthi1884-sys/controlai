"""The control fabric: one event in, one decided verdict out.

    event ─▶ log ─▶ twin ─▶ controls ─▶ decision ─▶ chained record
                     ▲                                    │
                     └──── rebuilt from the log ──────────┘

Two properties are worth stating because they are easy to lose.

**Controls see the twin as it stood *before* this event was folded in.** A
payment must be judged against what was known when it arrived, not against a
world that already contains it. Otherwise "is this unusual for this vendor"
quietly includes the payment in its own definition of usual, and every payment
looks normal.

**Preventive control is the same decision, applied earlier.** Nothing separate
happens for a payment about to execute -- §21's "before" is the same evaluation
as §18's "after", reaching the workflow at a point where a hold still means
something. What differs is only whether anyone is listening to the verdict,
which is why `intercepted` is reported rather than assumed.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .controls import ControlResult, run_controls
from .decide import Decision, Verdict, decide
from .events import FinancialEvent
from .policy import DEFAULT, Policy
from .store import EventStore
from .twin import Twin


@dataclass
class Processed:
    event: FinancialEvent
    seq: int
    decision: Decision
    duplicate: bool = False
    intercepted: bool = False        # would have been held before execution
    chain_hash: str = ""


class ControlFabric:
    """Holds the log, the twin and the active policy for one organisation."""

    def __init__(self, organization_id: str, store: EventStore | None = None,
                 policy: Policy | None = None) -> None:
        self.organization_id = organization_id
        self.store = store or EventStore()
        self.policy = policy or DEFAULT
        self.twin = Twin(organization_id)
        self._folded_to = 0

    # -- rebuilding -------------------------------------------------------
    def rebuild(self, until_seq: int | None = None) -> Twin:
        """Fold the log from scratch. The twin is never the source of truth."""
        self.twin = Twin(self.organization_id)
        self.twin.fold(self.store.read(self.organization_id, until_seq=until_seq))
        self._folded_to = self.twin.seq
        return self.twin

    # -- the main path ----------------------------------------------------
    def process(self, event: FinancialEvent) -> Processed:
        appended = self.store.append(event)
        if appended.duplicate:
            # Already seen. Re-deciding would double-count it in the twin and
            # write a second verdict for the same fact.
            return Processed(event, appended.seq,
                             Decision(Verdict.ALLOW, 0, 1.0,
                                      "Already processed; ignored as a duplicate "
                                      "delivery.", [], self.policy.version),
                             duplicate=True)

        # Fold first, then evaluate. A control needs the entity it is judging
        # to exist -- PAY-002 cannot ask about a payment the twin has not seen.
        #
        # This is only safe because of a deliberate property of the twin: a
        # requested payment does not enter the vendor's `paid_amounts`. Only
        # `payment.executed` does. So a payment can never appear in the history
        # it is being compared against, and "is this unusual for this vendor"
        # stays an honest question. The same holds for expenses and invoices --
        # a claim is not a fact until it settles.
        self.twin.apply(appended.seq, event)
        controls: list[ControlResult] = run_controls(event, self.twin, self.policy)

        decision = decide(event, controls, self.policy)
        digest = self.store.record_decision(event, appended.seq, decision.to_json())

        return Processed(
            event=event,
            seq=appended.seq,
            decision=decision,
            intercepted=event.interceptable and decision.blocked,
            chain_hash=digest,
        )

    def process_many(self, events: list[FinancialEvent]) -> list[Processed]:
        return [self.process(e) for e in events]

    # -- human authority --------------------------------------------------
    def override(self, event_id: str, actor: str, action: str,
                 note: str = "") -> str:
        """Record a human accepting or rejecting what the platform decided.

        The original decision is never edited. Both stand, in order, so the
        history shows what the platform concluded *and* what a person did about
        it -- which is the pair an auditor actually needs.
        """
        prior = [d for d in self.store.decisions(self.organization_id)
                 if d["event_id"] == event_id]
        was = prior[-1]["verdict"] if prior else "unknown"
        return self.store.record_override(
            event_id, self.organization_id, actor, action, was, note)

    # -- reporting --------------------------------------------------------
    def summary(self) -> dict[str, Any]:
        decisions = self.store.decisions(self.organization_id)
        counts: dict[str, int] = {}
        for d in decisions:
            counts[d["verdict"]] = counts.get(d["verdict"], 0) + 1

        unknown = sum(1 for d in decisions if d["body"].get("unknowns"))
        tip = self.store.chain_tip()
        return {
            "events": self.store.count(self.organization_id),
            "decisions": len(decisions),
            "verdicts": counts,
            "with_unknowns": unknown,
            "dead_letters": len(self.store.dead_letters()),
            "chain_tip": tip[:16],
            "chain": "%d decisions, tip %s" % (len(decisions), tip[:16] or "-"),
            "policy_version": self.policy.version,
        }

    def exceptions(self) -> list[dict[str, Any]]:
        """Everything a human still has to look at, worst first."""
        rows = [d for d in self.store.decisions(self.organization_id)
                if d["verdict"] in ("review", "block", "escalate")]
        return sorted(rows, key=lambda d: (-d["risk"], d["confidence"]))


def open_fabric(organization_id: str, db: str | Path = ":memory:",
                policy_path: str | Path | None = None) -> ControlFabric:
    policy = Policy.load(policy_path) if policy_path else DEFAULT
    fabric = ControlFabric(organization_id, EventStore(db), policy)
    fabric.rebuild()
    return fabric
