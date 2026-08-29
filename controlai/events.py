"""The canonical financial event.

Everything in ControlAI is a projection of this one type. The platform is
system-independent because nothing downstream ever sees an ERP's schema -- a
connector translates whatever it receives into a FinancialEvent, and from that
point the control engine, the twin, the policy engine and the audit trail all
speak one language.

Three properties the rest of the system relies on.

**Idempotent.** An event carries a stable `event_id` derived from its content,
so the same event delivered twice is stored once. Connectors retry, webhooks
duplicate, and replays re-read the log; none of that may double-count money.

**Ordered and replayable.** Events are appended, never mutated. The state of the
organisation at any moment is a fold over the log up to that point, which is
what makes shadow mode and post-hoc investigation possible at all.

**Self-describing.** `source_system` and `correlation_id` survive into every
decision, so an auditor asking "where did this come from" gets an answer that
reaches back to the originating system.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any


class EventType(str, Enum):
    """The vocabulary of things that happen to money.

    Deliberately closed. A connector that cannot express what it saw in these
    terms is telling us the ontology is incomplete, and that is a design
    conversation rather than something to paper over with a free-text type.
    """

    INVOICE_CREATED = "invoice.created"
    INVOICE_UPDATED = "invoice.updated"
    PURCHASE_ORDER_CREATED = "purchase_order.created"
    PURCHASE_ORDER_UPDATED = "purchase_order.updated"
    GOODS_RECEIVED = "goods_received"
    VENDOR_CREATED = "vendor.created"
    VENDOR_UPDATED = "vendor.updated"
    VENDOR_BANK_CHANGED = "vendor.bank_changed"
    PAYMENT_REQUESTED = "payment.requested"
    PAYMENT_APPROVED = "payment.approved"
    PAYMENT_REJECTED = "payment.rejected"
    PAYMENT_EXECUTED = "payment.executed"
    EXPENSE_SUBMITTED = "expense.submitted"
    EXPENSE_APPROVED = "expense.approved"
    EXPENSE_REJECTED = "expense.rejected"
    JOURNAL_CREATED = "journal.created"
    JOURNAL_UPDATED = "journal.updated"
    BANK_TRANSACTION = "bank.transaction"
    EMPLOYEE_CREATED = "employee.created"
    EMPLOYEE_UPDATED = "employee.updated"


class EntityType(str, Enum):
    ORGANIZATION = "organization"
    EMPLOYEE = "employee"
    VENDOR = "vendor"
    CUSTOMER = "customer"
    BANK_ACCOUNT = "bank_account"
    INVOICE = "invoice"
    PURCHASE_ORDER = "purchase_order"
    GOODS_RECEIPT = "goods_receipt"
    PAYMENT = "payment"
    EXPENSE = "expense"
    JOURNAL_ENTRY = "journal_entry"
    ACCOUNT = "account"
    COST_CENTER = "cost_center"
    DEPARTMENT = "department"
    CONTRACT = "contract"
    TRANSACTION = "transaction"


# Events that can move money out of the organisation. These are the only ones a
# preventive control is allowed to intercept, and naming them here rather than
# scattering the check keeps that boundary in one auditable place.
INTERCEPTABLE = frozenset({
    EventType.PAYMENT_REQUESTED,
    EventType.PAYMENT_APPROVED,
    EventType.EXPENSE_SUBMITTED,
})


@dataclass(frozen=True)
class FinancialEvent:
    """One thing that happened, in the platform's own vocabulary.

    Amounts are integer minor units -- paise for INR. No floats touch money
    anywhere in this system; a control that computes 0.1 + 0.2 has already lost.
    """

    event_type: EventType
    occurred_at: str                 # ISO-8601, from the source system
    organization_id: str
    entity_type: EntityType
    entity_id: str
    source_system: str
    amount_minor: int = 0
    currency: str = "INR"
    actor_id: str = ""               # who caused it, where the source knows
    correlation_id: str = ""         # ties related events into one story
    payload: dict[str, Any] = field(default_factory=dict)
    event_id: str = ""               # derived; see __post_init__

    def __post_init__(self) -> None:
        if not self.event_id:
            object.__setattr__(self, "event_id", self.fingerprint())

    def fingerprint(self) -> str:
        """Content address. Two deliveries of the same event collapse to one.

        The payload is included: an invoice corrected to a new amount is a
        genuinely different event and must not be swallowed as a duplicate of
        the original.
        """
        material = json.dumps({
            "t": self.event_type.value,
            "at": self.occurred_at,
            "org": self.organization_id,
            "et": self.entity_type.value,
            "eid": self.entity_id,
            "src": self.source_system,
            "amt": self.amount_minor,
            "cur": self.currency,
            "actor": self.actor_id,
            "payload": self.payload,
        }, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]

    @property
    def interceptable(self) -> bool:
        return self.event_type in INTERCEPTABLE

    def to_json(self) -> dict[str, Any]:
        d = asdict(self)
        d["event_type"] = self.event_type.value
        d["entity_type"] = self.entity_type.value
        return d

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> FinancialEvent:
        return cls(
            event_type=EventType(raw["event_type"]),
            occurred_at=raw["occurred_at"],
            organization_id=raw["organization_id"],
            entity_type=EntityType(raw["entity_type"]),
            entity_id=raw["entity_id"],
            source_system=raw["source_system"],
            amount_minor=int(raw.get("amount_minor", 0)),
            currency=raw.get("currency", "INR"),
            actor_id=raw.get("actor_id", ""),
            correlation_id=raw.get("correlation_id", ""),
            payload=raw.get("payload") or {},
            event_id=raw.get("event_id", ""),
        )


def rupees(minor: int) -> str:
    """Format paise the way an Indian finance team writes it.

    Grouping is lakh/crore -- the last three digits, then twos -- so ₹27,00,000
    rather than ₹2,700,000. Every reader of this product reads the second one
    twice, and a payments platform that formats money like a spreadsheet from
    somewhere else looks like it was built for somewhere else.

    Whole amounts drop the paise. Most payouts are round, and two zeroes on
    every row is noise that makes the ones that matter harder to see.
    """
    negative = minor < 0
    whole, paise = divmod(abs(int(minor)), 100)

    digits = str(whole)
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        grouped = ",".join(groups + [tail])
    else:
        grouped = digits

    text = "₹" + grouped + ("" if paise == 0 else ".%02d" % paise)
    return "-" + text if negative else text
