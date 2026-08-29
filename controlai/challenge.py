"""Challenging a decision.

A reviewer who disagrees asks two questions: *why did you stop this*, and
*what would change your mind*. The first is already answered -- the controls
recorded their evidence. This module answers the second, and it answers it by
**recomputing**, not by narrating.

Ask "what if the bank change is legitimate?" and the platform removes that one
finding, runs the decision engine again on what remains, and reports the verdict
that actually comes out. If the answer is still BLOCK, it says so and names what
is still outstanding.

**Why this is not a language model.** A model asked the same question would
produce a fluent sentence about what might help, and there would be no way to
check it. Here the answer is the decision engine's own output under a stated
assumption, so a reviewer can act on it: resolve exactly these findings and the
verdict becomes exactly this. A claim about money that cannot be checked is
worth less than a smaller claim that can.

The remediation text comes from the control that failed, because that control is
the only thing that knows what would satisfy it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .controls import ControlResult, Outcome
from .decide import Decision, Verdict, decide
from .events import FinancialEvent
from .policy import Policy

# What resolving each control would take, in the words of the person who would
# have to do it. Keyed by control, because the control defines its own remedy.
REMEDIATION = {
    "INV-001": "Obtain an amended purchase order covering the invoiced value "
               "and quantity, approved by the buyer.",
    "INV-002": "Confirm with the vendor which of the matching invoices is the "
               "live one, and void the other.",
    "PAY-001": "Verify the new bank account by calling the vendor on a number "
               "held before the change, never one supplied with it.",
    "PAY-002": "Obtain written justification for the amount from the budget "
               "owner, or confirm it against a signed contract.",
    "PAY-003": "Consolidate the related payments into one and route it through "
               "the approval its combined value requires.",
    "PAY-004": "Obtain the approval the policy requires at this value.",
    "PAY-005": "Record the goods receipt, or confirm with the requester that "
               "the goods or services were actually delivered.",
    "VEN-001": "Establish why two vendors share a bank account. Distinct "
               "suppliers do not.",
    "VEN-002": "Verify the vendor independently — registration, address, and a "
               "contact not taken from the invoice.",
    "EXP-001": "Obtain an exception approval for the amount above policy.",
}


@dataclass
class Remedy:
    """One thing a reviewer could resolve, and what happens if they do."""

    control_id: str
    title: str
    finding: str
    action: str
    verdict_if_resolved: Verdict
    risk_if_resolved: int
    sufficient: bool             # does resolving this alone clear the decision

    def to_json(self) -> dict[str, Any]:
        return {
            "control_id": self.control_id,
            "title": self.title,
            "finding": self.finding,
            "action": self.action,
            "verdict_if_resolved": self.verdict_if_resolved.value,
            "risk_if_resolved": self.risk_if_resolved,
            "sufficient": self.sufficient,
        }


@dataclass
class Challenge:
    decision: Decision
    remedies: list[Remedy] = field(default_factory=list)
    verdict_if_all_resolved: Verdict = Verdict.ALLOW
    outstanding: list[str] = field(default_factory=list)

    @property
    def any_single_fix(self) -> bool:
        return any(r.sufficient for r in self.remedies)

    def summary(self) -> str:
        if not self.remedies:
            return ("Nothing was found against this. There is no finding to "
                    "resolve.")
        if self.any_single_fix:
            fix = next(r for r in self.remedies if r.sufficient)
            return ("Resolving %s alone would clear this to %s."
                    % (fix.control_id, fix.verdict_if_resolved.value.upper()))
        if self.verdict_if_all_resolved is Verdict.ALLOW:
            return ("No single finding is enough on its own. Resolving all %d "
                    "would clear this." % len(self.remedies))
        return ("Even with every finding resolved this stays %s, because %s."
                % (self.verdict_if_all_resolved.value.upper(),
                   "; ".join(self.outstanding) or "confidence is too low"))

    def to_json(self) -> dict[str, Any]:
        return {
            "summary": self.summary(),
            "verdict_now": self.decision.verdict.value,
            "verdict_if_all_resolved": self.verdict_if_all_resolved.value,
            "remedies": [r.to_json() for r in self.remedies],
            "outstanding": self.outstanding,
        }


def _without(controls: list[ControlResult], resolved: set[str]) -> list[ControlResult]:
    """The same controls, with the named findings treated as satisfied.

    A resolved finding becomes a PASS rather than disappearing: the control
    still ran, and dropping it would silently raise confidence by shrinking the
    denominator.
    """
    out: list[ControlResult] = []
    for c in controls:
        if c.control_id in resolved and c.outcome is Outcome.FAIL:
            out.append(ControlResult(c.control_id, c.title, Outcome.PASS,
                                     c.severity,
                                     "Resolved by the reviewer: " + c.explanation,
                                     c.evidence))
        else:
            out.append(c)
    return out


def challenge(event: FinancialEvent, decision: Decision,
              policy: Policy) -> Challenge:
    """What would have to change for this decision to change."""
    failures = [c for c in decision.controls if c.outcome is Outcome.FAIL]

    remedies: list[Remedy] = []
    for c in failures:
        hypothetical = decide(event, _without(decision.controls, {c.control_id}),
                              policy)
        remedies.append(Remedy(
            control_id=c.control_id,
            title=c.title,
            finding=c.explanation,
            action=REMEDIATION.get(c.control_id,
                                   "Establish that this finding does not apply."),
            verdict_if_resolved=hypothetical.verdict,
            risk_if_resolved=hypothetical.risk,
            sufficient=hypothetical.verdict is Verdict.ALLOW,
        ))

    everything = decide(event, _without(decision.controls,
                                        {c.control_id for c in failures}), policy)

    # What survives even with every failure resolved is almost always the
    # unknowns -- the controls that could not run at all. Naming them is the
    # honest answer to "so if I fix these, are we done?"
    outstanding = list(everything.unknowns)

    remedies.sort(key=lambda r: (not r.sufficient, r.risk_if_resolved))
    return Challenge(decision, remedies, everything.verdict, outstanding)
