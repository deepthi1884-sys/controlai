"""The decision engine.

Takes what the controls found and produces one verdict with a reason. Two
numbers drive it, and keeping them apart is the most important idea in this
file.

**Risk** is how bad it would be if something is wrong. 0 to 100.

**Confidence** is how sure the platform is that it understood the situation at
all. 0.0 to 1.0.

They are computed separately and never averaged together, because they answer
different questions and combining them destroys the only one that matters:

    risk 90, confidence 0.95   →  BLOCK    we are sure, and it is serious
    risk 90, confidence 0.42   →  REVIEW   it looks serious, but we may have
                                           misread it — a human decides
    risk 10, confidence 0.40   →  REVIEW   nothing looks wrong, but we did not
                                           understand enough to say so

That last line is the one most systems get wrong. A control that could not run
returns INSUFFICIENT_DATA, which lowers confidence without lowering risk — so
missing data produces a review, never a quiet approval. **Uncertainty is not
safety.** A system that cannot tell the difference between "this is fine" and
"I could not check" will eventually approve something nobody looked at.

The engine also refuses to block on low confidence. Stopping a legitimate
payment has a real cost to a real supplier, and doing it on evidence the
platform is unsure of trades one failure for another.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from .controls import ControlResult, Outcome, Severity
from .events import FinancialEvent, rupees
from .policy import Policy


class Verdict(str, Enum):
    ALLOW = "allow"
    REVIEW = "review"
    BLOCK = "block"
    ESCALATE = "escalate"


# What a failed control of each severity contributes to risk. Additive with
# diminishing returns: three medium failures should outrank one, but ten should
# not outrank a single critical one.
#
# CRITICAL is deliberately above the default block threshold. The word has to
# mean "this alone is enough to stop" -- a vendor bank account changed two days
# before a large payout should not need a second finding to keep company. If a
# control's failure is not sufficient on its own, it is not critical, and the
# fix is to lower the control's severity rather than to raise this number.
RISK_WEIGHT = {
    Severity.INFO: 0,
    Severity.LOW: 5,
    Severity.MEDIUM: 15,
    Severity.HIGH: 35,
    Severity.CRITICAL: 80,
}

# What not being able to run a control costs in confidence.
CONFIDENCE_COST = {
    Severity.INFO: 0.02,
    Severity.LOW: 0.05,
    Severity.MEDIUM: 0.15,
    Severity.HIGH: 0.30,
    Severity.CRITICAL: 0.40,
}


@dataclass
class Decision:
    verdict: Verdict
    risk: int
    confidence: float
    reason: str
    controls: list[ControlResult] = field(default_factory=list)
    policy_version: str = ""
    unknowns: list[str] = field(default_factory=list)
    # False means no control applies to this event type at all. That is not an
    # exception and must not be counted as one -- a vendor address change is
    # not a money movement. It is reported separately so that a control gap
    # shows up as coverage falling, rather than hiding inside a pile of
    # allows.
    evaluated: bool = True

    @property
    def failed_controls(self) -> list[ControlResult]:
        return [c for c in self.controls if c.outcome is Outcome.FAIL]

    @property
    def blocked(self) -> bool:
        return self.verdict in (Verdict.BLOCK, Verdict.ESCALATE)

    def to_json(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict.value,
            "risk": self.risk,
            "confidence": round(self.confidence, 3),
            "reason": self.reason,
            "policy_version": self.policy_version,
            "unknowns": self.unknowns,
            "evaluated": self.evaluated,
            "controls": [c.to_json() for c in self.controls],
        }


def score_risk(controls: list[ControlResult]) -> int:
    """How serious the failures are, ignoring how sure we are of them."""
    failures = [c for c in controls if c.outcome is Outcome.FAIL]
    if not failures:
        return 0

    weights = sorted((RISK_WEIGHT[c.severity] for c in failures), reverse=True)
    # The worst failure counts fully; each additional one adds a diminishing
    # share, so a pile of small findings cannot manufacture a critical.
    total = float(weights[0])
    for i, w in enumerate(weights[1:], start=1):
        total += w / (i + 1)
    return int(min(100, round(total)))


def score_confidence(controls: list[ControlResult]) -> tuple[float, list[str]]:
    """How much of the picture the platform actually managed to check."""
    confidence = 1.0
    unknowns: list[str] = []
    for c in controls:
        if c.outcome is Outcome.INSUFFICIENT_DATA:
            confidence -= CONFIDENCE_COST[c.severity]
            unknowns.append("%s: %s" % (c.control_id, c.explanation))
    return max(0.05, min(1.0, confidence)), unknowns


def decide(event: FinancialEvent, controls: list[ControlResult],
           policy: Policy) -> Decision:
    if not controls:
        # No control is defined for this event type. Saying "review" here would
        # bury the real exceptions under every vendor rename in the log, and
        # saying "we checked and it is fine" would be a lie. It is neither: the
        # event simply is not a control point, and coverage metrics count it.
        return Decision(Verdict.ALLOW, 0, 1.0,
                        "No control applies to %s." % event.event_type.value,
                        [], policy.version, [], evaluated=False)

    risk = score_risk(controls)
    confidence, unknowns = score_confidence(controls)

    def done(verdict: Verdict, reason: str) -> Decision:
        return Decision(verdict, risk, confidence, reason, controls,
                        policy.version, unknowns)

    material = event.amount_minor >= policy.escalate_above_minor

    # 1. Not confident enough to act on anything. Risk is irrelevant here --
    #    high or low, we did not understand enough to be trusted with it.
    if confidence < policy.min_confidence_to_act:
        return done(Verdict.REVIEW,
                    "Confidence is %.0f%%: %s. Sending to a human rather than "
                    "treating what we could not check as satisfactory."
                    % (confidence * 100,
                       unknowns[0] if unknowns else "not enough of this event "
                       "could be evaluated"))

    # 2. Confident, serious, and large enough that a controller should see it.
    if risk >= policy.block_risk and material:
        return done(Verdict.ESCALATE,
                    "Risk %d of 100 on %s, above the %s escalation line. %s"
                    % (risk, rupees(event.amount_minor),
                       rupees(policy.escalate_above_minor),
                       _headline(controls)))

    # 3. Confident and serious.
    if risk >= policy.block_risk:
        return done(Verdict.BLOCK,
                    "Risk %d of 100 at %.0f%% confidence. %s"
                    % (risk, confidence * 100, _headline(controls)))

    # 4. Something is off, but not enough to stop it outright.
    if risk >= policy.review_risk:
        return done(Verdict.REVIEW,
                    "Risk %d of 100. %s" % (risk, _headline(controls)))

    # 5. Everything that applied was checked, and passed.
    return done(Verdict.ALLOW,
                "%d control(s) evaluated, none failed, confidence %.0f%%."
                % (len(controls), confidence * 100))


def _headline(controls: list[ControlResult]) -> str:
    """Name the worst thing found, rather than a count of findings."""
    failures = [c for c in controls if c.outcome is Outcome.FAIL]
    if not failures:
        return "No control failed."
    worst = max(failures, key=lambda c: RISK_WEIGHT[c.severity])
    extra = len(failures) - 1
    tail = " (%d other control%s also failed.)" % (extra, "" if extra == 1 else "s")
    return worst.explanation + (tail if extra else "")
