"""Policy as data, versioned.

Every organisation draws its lines somewhere different, and none of those lines
belong in source code. A policy is a document with a version, and every decision
records which version was in force when it was made -- so "why was this allowed
in March" has an answer even after the thresholds changed in April.

Nothing here is clever. That is deliberate: thresholds are the part of a control
system a finance team must be able to read, argue with and change without a
developer.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Policy:
    version: str = "default-v1"
    description: str = "Starting thresholds. Every organisation should edit these."

    # -- invoice ----------------------------------------------------------
    price_tolerance_pct: float = 5.0
    quantity_tolerance_pct: float = 5.0
    duplicate_window_days: int = 30

    # -- payment ----------------------------------------------------------
    # Rs 1,00,000. A business whose routine purchases are Rs 58,000 does not
    # send every one of them to the CFO. Set too low, this control fires on
    # all ordinary traffic and the splitting control below becomes dead --
    # nobody splits a payment to duck a threshold they are already over.
    approval_threshold_minor: int = 10_000_000       # Rs 1,00,000
    approver_role: str = "CFO"
    bank_change_window_days: int = 14
    amount_deviation_sigma: float = 3.0
    # Three days, not seven. A vendor paid weekly has payments exactly seven
    # days apart, and a window that wide makes ordinary recurring purchasing
    # indistinguishable from evasion. Someone chopping up a payment does it
    # in one sitting.
    splitting_window_days: int = 3
    # How far past the approval threshold a cluster may sit and still read as
    # deliberate evasion. Someone dodging an approval lands just the other side
    # of it; a vendor having a busy week clears it by miles, and reading that as
    # evasion flags the suppliers you buy the most from.
    splitting_overshoot: float = 2.0
    new_vendor_ceiling_minor: int = 50_000_000       # ₹5,00,000

    # -- expense ----------------------------------------------------------
    expense_limits: dict[str, int] = field(default_factory=lambda: {
        "hotel": 1_000_000,        # ₹10,000
        "travel": 2_000_000,       # ₹20,000
        "meals": 250_000,          # ₹2,500
    })

    # -- decision ---------------------------------------------------------
    # Risk at or above this is material enough to stop, *if* the platform is
    # also confident. The two are checked separately -- see decide.py.
    block_risk: int = 75
    review_risk: int = 25
    min_confidence_to_act: float = 0.70
    escalate_above_minor: int = 5_000_000            # ₹50,000

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> Policy:
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in raw.items() if k in known})

    @classmethod
    def load(cls, path: str | Path) -> Policy:
        p = Path(path)
        if not p.exists():
            return cls()
        return cls.from_json(json.loads(p.read_text(encoding="utf-8")))

    def save(self, path: str | Path) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.to_json(), indent=2, ensure_ascii=False),
                     encoding="utf-8")
        return p


DEFAULT = Policy()
