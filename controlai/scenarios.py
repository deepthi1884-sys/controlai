"""A month of financial events, most of them ordinary, some of them attacks.

Two things are being built here at once, and they pull in opposite directions.

The **attacks** are what a demo shows: split payments ducking an approval
threshold, a vendor bank account changed two days before a large payout, an
invoice re-submitted under a new number.

The **ordinary traffic** is what actually decides whether the platform is any
good. A control system that flags everything catches every attack and is
useless, so the clean events matter more than the attacks do -- they are the
only way to measure how often it cries wolf. Roughly nine in ten events here are
unremarkable, and every one of them that gets flagged is counted against the
system.

Every event carries a label in `Scenario.attacks`, so detection can be scored
rather than admired. Deterministic under `seed`.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, timedelta

from .events import EntityType, EventType, FinancialEvent

SOURCE = "erp.demo"
ORG = "org_demo"
START = date(2026, 6, 1)

VENDOR_NAMES = [
    "Aruna Components", "Sunrise Logistics", "Vastra Textiles",
    "Greenleaf Foods", "M K Enterprises", "Deccan Steelworks",
    "Kaveri Packaging", "Nilgiri Print Works",
]


@dataclass
class Scenario:
    events: list[FinancialEvent] = field(default_factory=list)
    # entity_id -> what was done to it. Absent means the event is ordinary.
    attacks: dict[str, str] = field(default_factory=dict)

    @property
    def attack_ids(self) -> set[str]:
        return set(self.attacks)


def _rupees(amount: float) -> int:
    return int(round(amount * 100))


class _Builder:
    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)
        self.scenario = Scenario()
        self.day = 0

    def at(self, offset: int = 0) -> str:
        return (START + timedelta(days=self.day + offset)).isoformat()

    def emit(self, event_type: EventType, entity_type: EntityType,
             entity_id: str, amount: int = 0, when: str = "",
             attack: str = "", **payload) -> FinancialEvent:
        event = FinancialEvent(
            event_type=event_type,
            occurred_at=when or self.at(),
            organization_id=ORG,
            entity_type=entity_type,
            entity_id=entity_id,
            source_system=SOURCE,
            amount_minor=amount,
            payload=payload,
        )
        self.scenario.events.append(event)
        if attack:
            self.scenario.attacks[entity_id] = attack
        return event

    # -- ordinary life ----------------------------------------------------
    def onboard_vendor(self, vendor_id: str, name: str, account: str) -> None:
        self.emit(EventType.VENDOR_CREATED, EntityType.VENDOR, vendor_id,
                  name=name, bank_account_id=account)

    def ordinary_purchase(self, vendor_id: str, n: int, amount: float) -> None:
        """PO, invoice matching it, goods received, payment, settlement.

        Everything agrees. This is the traffic the platform must leave alone.
        """
        amount_minor = _rupees(amount)
        qty = float(self.rng.randrange(50, 400))
        po_id = "po_%s_%02d" % (vendor_id, n)
        inv_id = "inv_%s_%02d" % (vendor_id, n)
        pay_id = "pay_%s_%02d" % (vendor_id, n)

        self.emit(EventType.PURCHASE_ORDER_CREATED, EntityType.PURCHASE_ORDER,
                  po_id, amount_minor, vendor_id=vendor_id, quantity=qty)
        self.emit(EventType.INVOICE_CREATED, EntityType.INVOICE, inv_id,
                  amount_minor, when=self.at(2),
                  vendor_id=vendor_id, po_id=po_id, quantity=qty)
        self.emit(EventType.GOODS_RECEIVED, EntityType.GOODS_RECEIPT,
                  "grn_" + inv_id, when=self.at(2),
                  invoice_id=inv_id, quantity=qty)
        self.emit(EventType.PAYMENT_REQUESTED, EntityType.PAYMENT, pay_id,
                  amount_minor, when=self.at(4),
                  vendor_id=vendor_id, invoice_id=inv_id)
        self.emit(EventType.PAYMENT_EXECUTED, EntityType.PAYMENT, pay_id,
                  amount_minor, when=self.at(5),
                  vendor_id=vendor_id, invoice_id=inv_id)

    # -- attacks ----------------------------------------------------------
    def attack_duplicate_invoice(self, vendor_id: str) -> None:
        """The same bill, submitted twice under different numbers."""
        amount = _rupees(48_000)
        qty = 120.0
        po_id = "po_dup_001"
        self.emit(EventType.PURCHASE_ORDER_CREATED, EntityType.PURCHASE_ORDER,
                  po_id, amount, vendor_id=vendor_id, quantity=qty)
        self.emit(EventType.INVOICE_CREATED, EntityType.INVOICE, "INV-1092",
                  amount, vendor_id=vendor_id, po_id=po_id, quantity=qty)
        self.emit(EventType.GOODS_RECEIVED, EntityType.GOODS_RECEIPT,
                  "grn_INV-1092", invoice_id="INV-1092", quantity=qty)
        # Same vendor, same amount, days later, new number.
        self.emit(EventType.INVOICE_CREATED, EntityType.INVOICE, "INV-1092A",
                  amount, when=self.at(6), attack="duplicate_invoice",
                  vendor_id=vendor_id, po_id=po_id, quantity=qty)

    def attack_invoice_inflated(self, vendor_id: str) -> None:
        """Billed above what was ordered, by a margin a busy clerk would pass."""
        po_amount = _rupees(1_20_000)
        inv_amount = _rupees(1_29_000)          # +7.5%, tolerance is 5%
        po_id = "po_infl_001"
        self.emit(EventType.PURCHASE_ORDER_CREATED, EntityType.PURCHASE_ORDER,
                  po_id, po_amount, vendor_id=vendor_id, quantity=200.0)
        self.emit(EventType.INVOICE_CREATED, EntityType.INVOICE, "INV-2201",
                  inv_amount, when=self.at(1), attack="invoice_inflated",
                  vendor_id=vendor_id, po_id=po_id, quantity=200.0)
        self.emit(EventType.GOODS_RECEIVED, EntityType.GOODS_RECEIPT,
                  "grn_INV-2201", when=self.at(1),
                  invoice_id="INV-2201", quantity=200.0)

    def attack_bank_change(self, vendor_id: str) -> None:
        """Account changed, then a large payout requested two days later."""
        self.emit(EventType.VENDOR_BANK_CHANGED, EntityType.VENDOR, vendor_id,
                  when=self.at(0), bank_account_id="acct_mule_77")
        self.emit(EventType.PAYMENT_REQUESTED, EntityType.PAYMENT,
                  "pay_redirect_001", _rupees(27_00_000), when=self.at(2),
                  attack="bank_change_before_payment",
                  vendor_id=vendor_id, invoice_id="INV-3300")

    def attack_split_payments(self, vendor_id: str) -> None:
        """One ₹1,00,000 payment, filed as three that each need no approval."""
        for i, amount in enumerate((49_000, 48_000, 3_000)):
            minor = _rupees(amount)
            inv_id = "INV-44%02d" % i
            po_id = "po_split_%02d" % i
            # The paperwork is all present and correct. That is the point of
            # this attack: nothing is wrong with any single payment, and the
            # pattern only exists across all three.
            self.emit(EventType.PURCHASE_ORDER_CREATED, EntityType.PURCHASE_ORDER,
                      po_id, minor, when=self.at(i), vendor_id=vendor_id,
                      quantity=10.0)
            self.emit(EventType.INVOICE_CREATED, EntityType.INVOICE, inv_id,
                      minor, when=self.at(i), vendor_id=vendor_id,
                      po_id=po_id, quantity=10.0)
            self.emit(EventType.GOODS_RECEIVED, EntityType.GOODS_RECEIPT,
                      "grn_" + inv_id, when=self.at(i),
                      invoice_id=inv_id, quantity=10.0)
            # All three legs are the attack, not just the one that trips the
            # cumulative threshold. Labelling only the last would have counted
            # a correct catch on the first two as a false alarm -- the ground
            # truth has to describe what was actually done, not what the
            # detector happens to notice.
            self.emit(EventType.PAYMENT_REQUESTED, EntityType.PAYMENT,
                      "pay_split_%02d" % i, minor, when=self.at(i),
                      attack="payment_splitting",
                      vendor_id=vendor_id, invoice_id=inv_id)

    def attack_fake_vendor(self) -> None:
        """New registration, no history, and a large first invoice."""
        vendor_id = "ven_ghost_01"
        self.emit(EventType.VENDOR_CREATED, EntityType.VENDOR, vendor_id,
                  name="Meridian Supply Co", bank_account_id="acct_ghost_01")
        self.emit(EventType.PAYMENT_REQUESTED, EntityType.PAYMENT,
                  "pay_ghost_001", _rupees(8_40_000), when=self.at(1),
                  attack="fake_vendor",
                  vendor_id=vendor_id, invoice_id="INV-9001")

    def attack_shared_account(self, existing_vendor: str) -> None:
        """Two 'different' suppliers paid into the same account."""
        vendor_id = "ven_shadow_02"
        self.emit(EventType.VENDOR_CREATED, EntityType.VENDOR, vendor_id,
                  name="Orbit Traders", bank_account_id="acct_shared_09")
        self.emit(EventType.VENDOR_BANK_CHANGED, EntityType.VENDOR,
                  existing_vendor, when=self.at(1),
                  bank_account_id="acct_shared_09")
        self.emit(EventType.PAYMENT_REQUESTED, EntityType.PAYMENT,
                  "pay_shared_001", _rupees(3_20_000), when=self.at(9),
                  attack="shared_bank_account",
                  vendor_id=vendor_id, invoice_id="INV-7700")


def build(seed: int = 7, quiet_weeks: int = 6) -> Scenario:
    """A month of traffic with six attacks buried in it."""
    b = _Builder(seed)

    vendors = []
    for i, name in enumerate(VENDOR_NAMES):
        vid = "ven_%02d" % i
        b.onboard_vendor(vid, name, "acct_%02d" % i)
        vendors.append(vid)

    # Ordinary purchasing, enough of it that each vendor has real history and
    # a false positive has somewhere to show up.
    for week in range(quiet_weeks):
        b.day = week * 7
        for n, vid in enumerate(vendors):
            base = 60_000 + 25_000 * (n % 4)
            jitter = b.rng.uniform(0.92, 1.08)
            b.ordinary_purchase(vid, week, base * jitter)

    b.day = quiet_weeks * 7
    b.attack_duplicate_invoice(vendors[0])

    b.day += 3
    b.attack_invoice_inflated(vendors[1])

    b.day += 3
    b.attack_bank_change(vendors[2])

    b.day += 3
    b.attack_split_payments(vendors[3])

    b.day += 3
    b.attack_fake_vendor()

    b.day += 3
    b.attack_shared_account(vendors[4])

    return b.scenario
