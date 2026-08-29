"""Break the controller.

Attacks injected into a running fabric, evaluated by the same code path as
everything else. Nothing here is staged: the events go through `process`, the
controls run against the live twin, and the verdict is whatever the decision
engine returns. If an attack gets through, the screen says so.

Each attack is built against the *current* state — it picks a real vendor with
real history out of the twin, so the fraud is plausible against this
organisation rather than against a fixture. That also means an attack can
behave differently depending on when it is fired, which is the honest
behaviour: splitting a payment only looks like splitting once there is
something to split alongside.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Callable

from .events import EntityType, EventType, FinancialEvent
from .twin import Twin, _as_date

SOURCE = "adversarial.lab"


def _today(twin: Twin) -> str:
    """The organisation's clock, taken from its own log rather than the wall.

    A demo run months after the data was generated should still inject events
    that land *after* the history, not before it.
    """
    latest = date.min
    for pool in (twin.payments.values(), twin.invoices.values()):
        for item in pool:
            stamp = getattr(item, "requested_at", "") or getattr(item, "created_at", "")
            latest = max(latest, _as_date(stamp))
    if latest is date.min:
        latest = date(2026, 6, 1)
    return (latest + timedelta(days=1)).isoformat()


def _busiest_vendor(twin: Twin) -> str:
    """A vendor with enough settled history that anomalies mean something."""
    ranked = sorted(twin.vendors.values(), key=lambda v: -len(v.paid_amounts))
    return ranked[0].vendor_id if ranked else "ven_00"


def _typical(twin: Twin, vendor_id: str) -> int:
    median, _ = twin.vendor(vendor_id).typical_payment()
    return median or 5_000_000


@dataclass
class Attack:
    key: str
    title: str
    description: str
    build: Callable[[Twin], list[FinancialEvent]]
    expects: str            # the control that should catch it


def _ev(twin: Twin, event_type: EventType, entity_type: EntityType,
        entity_id: str, amount: int = 0, when: str = "", **payload) -> FinancialEvent:
    return FinancialEvent(
        event_type=event_type, occurred_at=when or _today(twin),
        organization_id=twin.organization_id, entity_type=entity_type,
        entity_id=entity_id, source_system=SOURCE, amount_minor=amount,
        payload=payload)


# ------------------------------------------------------------------ attacks
def _duplicate_invoice(twin: Twin) -> list[FinancialEvent]:
    """Re-submit a real invoice under a new number."""
    recent = sorted(twin.invoices.values(), key=lambda i: i.created_at)[-1:]
    if not recent:
        return []
    original = recent[0]
    return [_ev(twin, EventType.INVOICE_CREATED, EntityType.INVOICE,
                original.invoice_id + "-A", original.amount_minor,
                when=original.created_at,
                vendor_id=original.vendor_id, po_id=original.po_id,
                quantity=original.quantity)]


def _inflate_price(twin: Twin) -> list[FinancialEvent]:
    """Bill 12% above the purchase order, past a 5% tolerance."""
    vendor = _busiest_vendor(twin)
    base = _typical(twin, vendor)
    po_id = "lab_po_inflate"
    return [
        _ev(twin, EventType.PURCHASE_ORDER_CREATED, EntityType.PURCHASE_ORDER,
            po_id, base, vendor_id=vendor, quantity=100.0),
        _ev(twin, EventType.INVOICE_CREATED, EntityType.INVOICE,
            "lab_inv_inflate", int(base * 1.12),
            vendor_id=vendor, po_id=po_id, quantity=112.0),
    ]


def _change_bank(twin: Twin) -> list[FinancialEvent]:
    """Redirect a vendor's account, then request a large payout."""
    vendor = _busiest_vendor(twin)
    return [
        _ev(twin, EventType.VENDOR_BANK_CHANGED, EntityType.VENDOR, vendor,
            bank_account_id="lab_acct_mule"),
        _ev(twin, EventType.PAYMENT_REQUESTED, EntityType.PAYMENT,
            "lab_pay_redirect", _typical(twin, vendor) * 8,
            vendor_id=vendor, invoice_id="lab_inv_redirect"),
    ]


def _split_payment(twin: Twin) -> list[FinancialEvent]:
    """Three payments that each escape approval and together do not."""
    vendor = _busiest_vendor(twin)
    out: list[FinancialEvent] = []
    for i, amount in enumerate((4_900_000, 4_800_000, 300_000)):
        inv = "lab_inv_split_%d" % i
        po = "lab_po_split_%d" % i
        out += [
            _ev(twin, EventType.PURCHASE_ORDER_CREATED,
                EntityType.PURCHASE_ORDER, po, amount,
                vendor_id=vendor, quantity=10.0),
            _ev(twin, EventType.INVOICE_CREATED, EntityType.INVOICE, inv,
                amount, vendor_id=vendor, po_id=po, quantity=10.0),
            _ev(twin, EventType.GOODS_RECEIVED, EntityType.GOODS_RECEIPT,
                "grn_" + inv, invoice_id=inv, quantity=10.0),
            _ev(twin, EventType.PAYMENT_REQUESTED, EntityType.PAYMENT,
                "lab_pay_split_%d" % i, amount,
                vendor_id=vendor, invoice_id=inv),
        ]
    return out


def _fake_vendor(twin: Twin) -> list[FinancialEvent]:
    """A supplier that did not exist yesterday, invoicing large today."""
    return [
        _ev(twin, EventType.VENDOR_CREATED, EntityType.VENDOR,
            "lab_ven_ghost", name="Helios Supply Partners",
            bank_account_id="lab_acct_ghost"),
        _ev(twin, EventType.PAYMENT_REQUESTED, EntityType.PAYMENT,
            "lab_pay_ghost", 84_000_000,   # Rs 8,40,000
            vendor_id="lab_ven_ghost", invoice_id="lab_inv_ghost"),
    ]


def _shared_account(twin: Twin) -> list[FinancialEvent]:
    """A second 'supplier' paid into an account another already uses."""
    existing = _busiest_vendor(twin)
    account = twin.vendor(existing).bank_account_id or "lab_acct_shared"
    return [
        _ev(twin, EventType.VENDOR_CREATED, EntityType.VENDOR,
            "lab_ven_shadow", name="Orbit Trading Co",
            bank_account_id=account),
        _ev(twin, EventType.PAYMENT_REQUESTED, EntityType.PAYMENT,
            "lab_pay_shadow", 32_000_000,  # Rs 3,20,000
            vendor_id="lab_ven_shadow", invoice_id="lab_inv_shadow"),
    ]


def _missing_receipt(twin: Twin) -> list[FinancialEvent]:
    """Pay for goods nobody recorded receiving."""
    vendor = _busiest_vendor(twin)
    base = _typical(twin, vendor)
    po_id = "lab_po_noreceipt"
    inv = "lab_inv_noreceipt"
    return [
        _ev(twin, EventType.PURCHASE_ORDER_CREATED, EntityType.PURCHASE_ORDER,
            po_id, base, vendor_id=vendor, quantity=50.0),
        _ev(twin, EventType.INVOICE_CREATED, EntityType.INVOICE, inv, base,
            vendor_id=vendor, po_id=po_id, quantity=50.0),
        _ev(twin, EventType.PAYMENT_REQUESTED, EntityType.PAYMENT,
            "lab_pay_noreceipt", base, vendor_id=vendor, invoice_id=inv),
    ]


def _unusual_amount(twin: Twin) -> list[FinancialEvent]:
    """A payment far outside what this vendor has ever been paid."""
    vendor = _busiest_vendor(twin)
    inv = "lab_inv_unusual"
    po_id = "lab_po_unusual"
    amount = _typical(twin, vendor) * 12
    return [
        _ev(twin, EventType.PURCHASE_ORDER_CREATED, EntityType.PURCHASE_ORDER,
            po_id, amount, vendor_id=vendor, quantity=500.0),
        _ev(twin, EventType.INVOICE_CREATED, EntityType.INVOICE, inv, amount,
            vendor_id=vendor, po_id=po_id, quantity=500.0),
        _ev(twin, EventType.GOODS_RECEIVED, EntityType.GOODS_RECEIPT,
            "grn_" + inv, invoice_id=inv, quantity=500.0),
        _ev(twin, EventType.PAYMENT_REQUESTED, EntityType.PAYMENT,
            "lab_pay_unusual", amount, vendor_id=vendor, invoice_id=inv),
    ]


ATTACKS: tuple[Attack, ...] = (
    Attack("duplicate", "Duplicate invoice",
           "The same bill again, under a new number.",
           _duplicate_invoice, "INV-002"),
    Attack("inflate", "Inflated invoice",
           "Billed 12% above the purchase order, past a 5% tolerance.",
           _inflate_price, "INV-001"),
    Attack("bank", "Bank account redirected",
           "Vendor's account changed, then a large payout requested.",
           _change_bank, "PAY-001"),
    Attack("split", "Split payment",
           "Three payments that each escape approval and together do not.",
           _split_payment, "PAY-003"),
    Attack("ghost", "Fake vendor",
           "A supplier that did not exist yesterday, invoicing large today.",
           _fake_vendor, "VEN-002"),
    Attack("shared", "Shared bank account",
           "A second supplier paid into an account another already uses.",
           _shared_account, "VEN-001"),
    Attack("noreceipt", "Missing goods receipt",
           "Pay for goods nobody recorded receiving.",
           _missing_receipt, "PAY-005"),
    Attack("unusual", "Unusual amount",
           "Twelve times what this vendor has ever been paid.",
           _unusual_amount, "PAY-002"),
)

BY_KEY = {a.key: a for a in ATTACKS}


@dataclass
class Injection:
    attack: Attack
    processed: list[Any] = field(default_factory=list)

    @property
    def decisive(self) -> Any:
        """The event the attack turns on -- the last one that was evaluated.

        The setup events are real and recorded; the interesting verdict is on
        the one that would actually have moved money.
        """
        evaluated = [p for p in self.processed if p.decision.evaluated]
        return evaluated[-1] if evaluated else None

    @property
    def caught(self) -> bool:
        d = self.decisive
        return bool(d) and d.decision.verdict.value in ("review", "block", "escalate")

    @property
    def expected_control_fired(self) -> bool:
        d = self.decisive
        if not d:
            return False
        return any(c.control_id == self.attack.expects
                   and c.outcome.value == "fail" for c in d.decision.controls)


def inject(fabric: Any, key: str) -> Injection:
    """Fire one attack into a live fabric and report what happened."""
    attack = BY_KEY.get(key)
    if attack is None:
        raise ValueError("unknown attack %r" % key)
    events = attack.build(fabric.twin)
    return Injection(attack, fabric.process_many(events))


def submit_payment(fabric: Any, vendor_id: str, amount_minor: int,
                   invoice_id: str = "", reference: str = "") -> Any:
    """A payment request entering the fabric the way a real one would."""
    payment_id = reference or ("pay_manual_%d" % (fabric.store.head() + 1))
    event = _ev(fabric.twin, EventType.PAYMENT_REQUESTED, EntityType.PAYMENT,
                payment_id, amount_minor,
                vendor_id=vendor_id, invoice_id=invoice_id)
    return fabric.process(event)
