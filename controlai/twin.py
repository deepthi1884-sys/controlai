"""The financial digital twin.

A continuously updated picture of what the organisation currently looks like,
built by folding the event log. Nothing here is stored independently: the twin
at sequence N is a pure function of events 1..N, so it can always be rebuilt,
and any past moment can be reconstructed by folding to that point instead.

That property is the whole reason the twin exists. A control asking "is this
payment unusual for this vendor" needs the answer *as it stood when the payment
arrived*, not as it stands today after the payment landed. A twin you can wind
back gives an honest answer; a mutable table of current balances does not.

The twin holds facts and observed behaviour. It holds no opinions -- no risk
scores, no verdicts. Controls read it and form their own, which keeps the
question "what did we know" separate from "what did we conclude".
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from .events import EntityType, EventType, FinancialEvent


def _as_date(stamp: str) -> date:
    """Source timestamps arrive in whatever shape the source likes."""
    text = (stamp or "").strip()
    for cut in (10, 19):
        try:
            return datetime.fromisoformat(text[:cut] if cut == 19 else text[:10]).date()
        except ValueError:
            continue
    return date.min


def _days_between(a: str, b: str) -> int:
    da, db = _as_date(a), _as_date(b)
    if date.min in (da, db):
        return 10_000                      # unknown reads as "long ago"
    return abs((da - db).days)


@dataclass
class BankAccount:
    account_id: str
    first_seen_at: str = ""
    owner_id: str = ""


@dataclass
class Vendor:
    vendor_id: str
    name: str = ""
    created_at: str = ""
    bank_account_id: str = ""
    bank_changed_at: str = ""
    previous_bank_ids: list[str] = field(default_factory=list)
    invoice_amounts: list[int] = field(default_factory=list)
    paid_amounts: list[int] = field(default_factory=list)
    last_activity_at: str = ""

    # -- observed behaviour, not judgement --------------------------------
    @property
    def invoice_count(self) -> int:
        return len(self.invoice_amounts)

    @property
    def is_new(self) -> bool:
        """No settled history to compare anything against.

        Four rather than three: with three samples a single close pair drives
        the standard deviation to near zero and every subsequent payment looks
        wildly anomalous. Small samples do not get to make confident claims.
        """
        return len(self.paid_amounts) < 4

    def typical_payment(self) -> tuple[int, int]:
        """(median, spread) over settled payments, in minor units.

        Median rather than mean: one ₹18L outlier should not redefine what
        normal looks like for a vendor that usually sees ₹2L.
        """
        if not self.paid_amounts:
            return 0, 0
        median = int(statistics.median(self.paid_amounts))
        if len(self.paid_amounts) < 2:
            return median, 0
        spread = int(statistics.pstdev(self.paid_amounts))
        return median, spread

    def deviation(self, amount_minor: int) -> float:
        """How many typical spreads away from normal this amount sits.

        Returns 0.0 when there is not enough history to say -- an unknown is
        not a zero, and callers are expected to treat "no basis" differently
        from "looks normal".
        """
        median, spread = self.typical_payment()
        if not median or self.is_new:
            return 0.0

        # A spread that has collapsed to almost nothing is an artefact of a
        # short history, not a discovery that this vendor pays exactly the same
        # amount forever. Fall back to a proportional band so a 10% swing reads
        # as roughly one unit of normal variation, rather than as infinity.
        floor = max(1, int(0.08 * median))
        return abs(amount_minor - median) / max(spread, floor)


@dataclass
class PurchaseOrder:
    po_id: str
    vendor_id: str = ""
    amount_minor: int = 0
    quantity: float = 0.0
    created_at: str = ""


@dataclass
class Invoice:
    invoice_id: str
    vendor_id: str = ""
    amount_minor: int = 0
    quantity: float = 0.0
    po_id: str = ""
    created_at: str = ""
    goods_received: bool = False
    received_quantity: float = 0.0


@dataclass
class Payment:
    payment_id: str
    vendor_id: str = ""
    invoice_id: str = ""
    amount_minor: int = 0
    requested_at: str = ""
    status: str = "requested"
    bank_account_id: str = ""


@dataclass
class Employee:
    employee_id: str
    name: str = ""
    department: str = ""
    expense_amounts: list[int] = field(default_factory=list)


class Twin:
    """The organisation's financial state, as of the events folded so far."""

    def __init__(self, organization_id: str) -> None:
        self.organization_id = organization_id
        self.seq = 0
        self.vendors: dict[str, Vendor] = {}
        self.invoices: dict[str, Invoice] = {}
        self.purchase_orders: dict[str, PurchaseOrder] = {}
        self.payments: dict[str, Payment] = {}
        self.employees: dict[str, Employee] = {}
        self.bank_accounts: dict[str, BankAccount] = {}
        # Which parties have ever used a given account. Two vendors sharing
        # one is the single strongest relationship signal in payables fraud.
        self.account_users: dict[str, set[str]] = {}

    # -- folding ----------------------------------------------------------
    def apply(self, seq: int, event: FinancialEvent) -> None:
        handler = _HANDLERS.get(event.event_type)
        if handler:
            handler(self, event)
        self.seq = max(self.seq, seq)

    def fold(self, events: Any) -> Twin:
        for seq, event in events:
            self.apply(seq, event)
        return self

    # -- lookups the controls need ----------------------------------------
    def vendor(self, vendor_id: str) -> Vendor:
        return self.vendors.setdefault(vendor_id, Vendor(vendor_id))

    def employee(self, employee_id: str) -> Employee:
        return self.employees.setdefault(employee_id, Employee(employee_id))

    def accounts_shared_with(self, party_id: str) -> dict[str, set[str]]:
        """Accounts this party uses that somebody else uses too."""
        out: dict[str, set[str]] = {}
        for account, users in self.account_users.items():
            if party_id in users and len(users) > 1:
                out[account] = users - {party_id}
        return out

    def invoices_like(self, invoice: Invoice, within_days: int = 30) -> list[Invoice]:
        """Same vendor, same amount, close in time -- a possible re-submission.

        Deliberately not keyed on invoice number: the number is the one field a
        duplicate submission changes.
        """
        return [
            other for other in self.invoices.values()
            if other.invoice_id != invoice.invoice_id
            and other.vendor_id == invoice.vendor_id
            and other.amount_minor == invoice.amount_minor
            and _days_between(other.created_at, invoice.created_at) <= within_days
        ]

    def bank_changed_within(self, vendor_id: str, reference_at: str,
                            days: int) -> bool:
        v = self.vendors.get(vendor_id)
        if not v or not v.bank_changed_at:
            return False
        return _days_between(v.bank_changed_at, reference_at) <= days


# -- event handlers -------------------------------------------------------
def _vendor_created(t: Twin, e: FinancialEvent) -> None:
    v = t.vendor(e.entity_id)
    v.name = e.payload.get("name", v.name)
    v.created_at = v.created_at or e.occurred_at
    v.last_activity_at = e.occurred_at
    account = e.payload.get("bank_account_id", "")
    if account:
        v.bank_account_id = account
        t.bank_accounts.setdefault(account, BankAccount(account, e.occurred_at,
                                                        e.entity_id))
        t.account_users.setdefault(account, set()).add(e.entity_id)


def _vendor_updated(t: Twin, e: FinancialEvent) -> None:
    v = t.vendor(e.entity_id)
    v.name = e.payload.get("name", v.name)
    v.last_activity_at = e.occurred_at


def _vendor_bank_changed(t: Twin, e: FinancialEvent) -> None:
    v = t.vendor(e.entity_id)
    account = e.payload.get("bank_account_id", "")
    if v.bank_account_id and v.bank_account_id != account:
        v.previous_bank_ids.append(v.bank_account_id)
    v.bank_account_id = account
    v.bank_changed_at = e.occurred_at
    v.last_activity_at = e.occurred_at
    if account:
        t.bank_accounts.setdefault(account, BankAccount(account, e.occurred_at,
                                                        e.entity_id))
        t.account_users.setdefault(account, set()).add(e.entity_id)


def _po_created(t: Twin, e: FinancialEvent) -> None:
    t.purchase_orders[e.entity_id] = PurchaseOrder(
        po_id=e.entity_id,
        vendor_id=e.payload.get("vendor_id", ""),
        amount_minor=e.amount_minor,
        quantity=float(e.payload.get("quantity", 0) or 0),
        created_at=e.occurred_at,
    )


def _po_updated(t: Twin, e: FinancialEvent) -> None:
    po = t.purchase_orders.get(e.entity_id)
    if not po:
        _po_created(t, e)
        return
    po.amount_minor = e.amount_minor or po.amount_minor
    if e.payload.get("quantity") is not None:
        po.quantity = float(e.payload["quantity"])


def _invoice_created(t: Twin, e: FinancialEvent) -> None:
    inv = Invoice(
        invoice_id=e.entity_id,
        vendor_id=e.payload.get("vendor_id", ""),
        amount_minor=e.amount_minor,
        quantity=float(e.payload.get("quantity", 0) or 0),
        po_id=e.payload.get("po_id", ""),
        created_at=e.occurred_at,
    )
    t.invoices[e.entity_id] = inv
    v = t.vendor(inv.vendor_id)
    v.invoice_amounts.append(e.amount_minor)
    v.last_activity_at = e.occurred_at


def _invoice_updated(t: Twin, e: FinancialEvent) -> None:
    inv = t.invoices.get(e.entity_id)
    if not inv:
        _invoice_created(t, e)
        return
    if e.amount_minor:
        inv.amount_minor = e.amount_minor
    if e.payload.get("quantity") is not None:
        inv.quantity = float(e.payload["quantity"])
    if e.payload.get("po_id"):
        inv.po_id = e.payload["po_id"]


def _goods_received(t: Twin, e: FinancialEvent) -> None:
    invoice_id = e.payload.get("invoice_id", "")
    inv = t.invoices.get(invoice_id)
    if inv:
        inv.goods_received = True
        inv.received_quantity = float(e.payload.get("quantity", 0) or 0)


def _payment_requested(t: Twin, e: FinancialEvent) -> None:
    vendor_id = e.payload.get("vendor_id", "")
    t.payments[e.entity_id] = Payment(
        payment_id=e.entity_id,
        vendor_id=vendor_id,
        invoice_id=e.payload.get("invoice_id", ""),
        amount_minor=e.amount_minor,
        requested_at=e.occurred_at,
        status="requested",
        bank_account_id=e.payload.get("bank_account_id", "")
                        or t.vendor(vendor_id).bank_account_id,
    )


def _payment_status(status: str):
    def handler(t: Twin, e: FinancialEvent) -> None:
        pay = t.payments.get(e.entity_id)
        if not pay:
            _payment_requested(t, e)
            pay = t.payments[e.entity_id]
        pay.status = status
        if status == "executed":
            # Only settled money shapes what "normal" means for a vendor.
            # A requested payment is a claim; an executed one is a fact.
            v = t.vendor(pay.vendor_id)
            v.paid_amounts.append(pay.amount_minor)
            v.last_activity_at = e.occurred_at
    return handler


def _expense_submitted(t: Twin, e: FinancialEvent) -> None:
    employee_id = e.payload.get("employee_id", "") or e.actor_id
    emp = t.employee(employee_id)
    emp.department = e.payload.get("department", emp.department)
    emp.expense_amounts.append(e.amount_minor)


def _employee_upsert(t: Twin, e: FinancialEvent) -> None:
    emp = t.employee(e.entity_id)
    emp.name = e.payload.get("name", emp.name)
    emp.department = e.payload.get("department", emp.department)


def _bank_transaction(t: Twin, e: FinancialEvent) -> None:
    account = e.payload.get("bank_account_id", "") or e.entity_id
    t.bank_accounts.setdefault(account, BankAccount(account, e.occurred_at))


_HANDLERS = {
    EventType.VENDOR_CREATED: _vendor_created,
    EventType.VENDOR_UPDATED: _vendor_updated,
    EventType.VENDOR_BANK_CHANGED: _vendor_bank_changed,
    EventType.PURCHASE_ORDER_CREATED: _po_created,
    EventType.PURCHASE_ORDER_UPDATED: _po_updated,
    EventType.INVOICE_CREATED: _invoice_created,
    EventType.INVOICE_UPDATED: _invoice_updated,
    EventType.GOODS_RECEIVED: _goods_received,
    EventType.PAYMENT_REQUESTED: _payment_requested,
    EventType.PAYMENT_APPROVED: _payment_status("approved"),
    EventType.PAYMENT_REJECTED: _payment_status("rejected"),
    EventType.PAYMENT_EXECUTED: _payment_status("executed"),
    EventType.EXPENSE_SUBMITTED: _expense_submitted,
    EventType.EMPLOYEE_CREATED: _employee_upsert,
    EventType.EMPLOYEE_UPDATED: _employee_upsert,
    EventType.BANK_TRANSACTION: _bank_transaction,
}


def build(store: Any, organization_id: str, until_seq: int | None = None) -> Twin:
    """Rebuild the twin from the log, optionally as it stood at a past point."""
    twin = Twin(organization_id)
    return twin.fold(store.read(organization_id, until_seq=until_seq))
