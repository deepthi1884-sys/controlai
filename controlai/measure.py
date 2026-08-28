"""Scoring the control fabric against a scenario with known attacks.

Detection rate on its own means nothing -- a platform that flags everything
catches every attack and is worthless, because a finance team stops reading an
alert queue that is wrong most of the time. So both numbers are reported, and
the false positives are counted against the ordinary traffic, which is the
majority of any real month.

Only events that were **control points** are scored. A vendor rename is not a
money movement and no control applies to it; counting it as a correct allow
would inflate every figure here. Coverage is reported separately so a gap in
the control set shows up as coverage falling rather than hiding inside a
denominator.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .decide import Verdict
from .engine import Processed
from .scenarios import Scenario


@dataclass
class Measurement:
    true_positive: list[str] = field(default_factory=list)
    false_negative: list[str] = field(default_factory=list)   # attack, allowed
    false_positive: list[str] = field(default_factory=list)   # ordinary, flagged
    true_negative: list[str] = field(default_factory=list)

    control_points: int = 0
    not_control_points: int = 0
    caught_by_attack: dict[str, str] = field(default_factory=dict)
    missed_attacks: dict[str, str] = field(default_factory=dict)

    @property
    def precision(self) -> float:
        claimed = len(self.true_positive) + len(self.false_positive)
        return len(self.true_positive) / claimed if claimed else 0.0

    @property
    def recall(self) -> float:
        actual = len(self.true_positive) + len(self.false_negative)
        return len(self.true_positive) / actual if actual else 0.0

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if (p + r) else 0.0

    @property
    def false_positive_rate(self) -> float:
        ordinary = len(self.false_positive) + len(self.true_negative)
        return len(self.false_positive) / ordinary if ordinary else 0.0

    @property
    def coverage(self) -> float:
        total = self.control_points + self.not_control_points
        return self.control_points / total if total else 0.0

    def to_json(self) -> dict[str, Any]:
        return {
            "precision": round(self.precision, 4),
            "recall": round(self.recall, 4),
            "f1": round(self.f1, 4),
            "false_positive_rate": round(self.false_positive_rate, 4),
            "coverage": round(self.coverage, 4),
            "true_positive": len(self.true_positive),
            "false_negative": len(self.false_negative),
            "false_positive": len(self.false_positive),
            "true_negative": len(self.true_negative),
            "caught": self.caught_by_attack,
            "missed": self.missed_attacks,
        }


FLAGGED = (Verdict.REVIEW, Verdict.BLOCK, Verdict.ESCALATE)


def measure(processed: list[Processed], scenario: Scenario) -> Measurement:
    m = Measurement()

    for p in processed:
        if p.duplicate:
            continue
        if not p.decision.evaluated:
            m.not_control_points += 1
            continue

        m.control_points += 1
        entity = p.event.entity_id
        attack = scenario.attacks.get(entity, "")
        flagged = p.decision.verdict in FLAGGED

        if attack and flagged:
            m.true_positive.append(entity)
            m.caught_by_attack[attack] = p.decision.verdict.value
        elif attack and not flagged:
            m.false_negative.append(entity)
            m.missed_attacks[attack] = "allowed"
        elif flagged:
            m.false_positive.append(entity)
        else:
            m.true_negative.append(entity)

    return m


def render(m: Measurement) -> str:
    L: list[str] = []
    w = 66
    L.append("=" * w)
    L.append("CONTROL EFFECTIVENESS")
    L.append("=" * w)
    L.append("")
    L.append("  control points evaluated   %d" % m.control_points)
    L.append("  events with no control     %d   (coverage %.1f%%)"
             % (m.not_control_points, m.coverage * 100))
    L.append("")
    L.append("  precision                  %.1f%%   of what it flagged, this "
             "much was real" % (m.precision * 100))
    L.append("  recall                     %.1f%%   of the attacks, it caught "
             "this many" % (m.recall * 100))
    L.append("  F1                         %.3f" % m.f1)
    L.append("  false positives            %d   (%.1f%% of ordinary traffic)"
             % (len(m.false_positive), m.false_positive_rate * 100))
    L.append("  MISSED ATTACKS             %d   <- the number that matters"
             % len(m.false_negative))

    L.append("")
    L.append("-- attacks " + "-" * (w - 12))
    for name, verdict in sorted(m.caught_by_attack.items()):
        L.append("  %-28s caught   %s" % (name, verdict))
    for name in sorted(m.missed_attacks):
        L.append("  %-28s MISSED" % name)

    if m.false_positive:
        L.append("")
        L.append("-- ordinary traffic wrongly flagged " + "-" * (w - 37))
        for entity in m.false_positive[:12]:
            L.append("  %s" % entity)
        if len(m.false_positive) > 12:
            L.append("  ... %d more" % (len(m.false_positive) - 12))

    L.append("=" * w)
    return "\n".join(L)
