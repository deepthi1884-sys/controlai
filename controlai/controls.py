"""Deterministic financial controls.

Every control here is a pure function of an event, the twin as it stood when
that event arrived, and the active policy. No model is involved and none may
be: these produce the financial facts everything downstream reasons about, and
a fact a language model invented is not a fact.

Each control returns evidence, not an opinion. "Invoice quantity is 1,120
against a PO of 1,000, a variance of 12%, tolerance 5%" is evidence. "This
looks risky" is not, and could not be shown to an auditor.

Four outcomes, and the fourth is the one most systems get wrong:

    PASS               the control was satisfied
    FAIL               the control was violated
    WARN               satisfied, but something about it is notable
    INSUFFICIENT_DATA  the control could not run

A control that cannot run has *not* passed. Treating missing data as a pass is
how an unmatched invoice sails through a three-way match, so the distinction is
kept all the way to the decision engine rather than collapsed here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

from .events import EventType, FinancialEvent, rupees
from .twin import Twin, _days_between


class Outcome(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    WARN = "warn"
    INSUFFICIENT_DATA = "insufficient_data"


class Severity(str, Enum):
    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


@dataclass(frozen=True)
class Evidence:
    """A factual reference. Always points at something in the system."""

    kind: str            # "purchase_order", "vendor_history", "policy", ...
    reference: str       # the id, so a reviewer can go and look
    detail: str          # what it says, stated plainly

    def to_json(self) -> dict[str, str]:
        return {"kind": self.kind, "reference": self.reference,
                "detail": self.detail}


@dataclass
class ControlResult:
    control_id: str
    title: str
    outcome: Outcome
    severity: Severity = Severity.INFO
    explanation: str = ""
    evidence: list[Evidence] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        return self.outcome is Outcome.FAIL

    @property
    def unknown(self) -> bool:
        return self.outcome is Outcome.INSUFFICIENT_DATA

    def to_json(self) -> dict[str, Any]:
        return {
            "control_id": self.control_id,
            "title": self.title,
            "outcome": self.outcome.value,
            "severity": self.severity.value,
            "explanation": self.explanation,
            "evidence": [e.to_json() for e in self.evidence],
        }


Runner = Callable[[FinancialEvent, Twin, Any], ControlResult | None]


@dataclass(frozen=True)
class Control:
    control_id: str
    title: str
    applies_to: frozenset
    run: Runner


def _days(n: int) -> str:
    """"1 day", not "1 day(s)". The parenthesis is a note to the reader that
    nobody finished writing the sentence."""
    return "1 day" if n == 1 else "%d days" % n


def _result(control: str, title: str, outcome: Outcome, severity: Severity,
            explanation: str, evidence: list[Evidence] | None = None) -> ControlResult:
    return ControlResult(control, title, outcome, severity, explanation,
                         evidence or [])


# ---------------------------------------------------------------- invoices
def _invoice_vs_po(event: FinancialEvent, twin: Twin, policy: Any) -> ControlResult | None:
    """At invoice time, only the PO can be checked.

    Goods routinely arrive after the invoice does, so demanding a receipt here
    fails ordinary purchasing and teaches a finance team to ignore the alert.
    The receipt is checked where it actually matters -- see PAY-005, which gates
    the payment rather than the paperwork.
    """
    cid, title = "INV-001", "Invoice matched to purchase order"
    invoice = twin.invoices.get(event.entity_id)
    if invoice is None:
        return None

    if not invoice.po_id:
        return _result(cid, title, Outcome.FAIL, Severity.HIGH,
                       "No purchase order is referenced by this invoice.",
                       [Evidence("invoice", invoice.invoice_id,
                                 "%s, no PO reference" % rupees(invoice.amount_minor))])

    po = twin.purchase_orders.get(invoice.po_id)
    if po is None:
        # Referenced but absent. Not the same as no reference, and not a pass.
        return _result(cid, title, Outcome.INSUFFICIENT_DATA, Severity.MEDIUM,
                       "The invoice names purchase order %s, which this platform "
                       "has never seen." % invoice.po_id,
                       [Evidence("invoice", invoice.invoice_id,
                                 "references PO %s" % invoice.po_id)])

    evidence = [
        Evidence("purchase_order", po.po_id,
                 "%s, quantity %g" % (rupees(po.amount_minor), po.quantity)),
        Evidence("invoice", invoice.invoice_id,
                 "%s, quantity %g" % (rupees(invoice.amount_minor), invoice.quantity)),
    ]

    tolerance = policy.price_tolerance_pct
    problems: list[str] = []

    if po.amount_minor:
        variance = 100.0 * (invoice.amount_minor - po.amount_minor) / po.amount_minor
        if variance > tolerance:
            problems.append("value is %.1f%% above the PO (tolerance %.1f%%)"
                            % (variance, tolerance))

    if po.quantity:
        qty_variance = 100.0 * (invoice.quantity - po.quantity) / po.quantity
        if qty_variance > policy.quantity_tolerance_pct:
            problems.append("quantity is %.1f%% above the PO (tolerance %.1f%%)"
                            % (qty_variance, policy.quantity_tolerance_pct))

    if invoice.goods_received:
        evidence.append(Evidence("goods_receipt", invoice.invoice_id,
                                 "received, quantity %g" % invoice.received_quantity))

    if problems:
        return _result(cid, title, Outcome.FAIL, Severity.HIGH,
                       "Invoice does not agree with its purchase order: "
                       + "; ".join(problems) + ".", evidence)

    return _result(cid, title, Outcome.PASS, Severity.INFO,
                   "Invoice agrees with its purchase order within tolerance.",
                   evidence)


def _duplicate_invoice(event: FinancialEvent, twin: Twin, policy: Any) -> ControlResult | None:
    cid, title = "INV-002", "Duplicate invoice"
    invoice = twin.invoices.get(event.entity_id)
    if invoice is None:
        return None

    twins = twin.invoices_like(invoice, policy.duplicate_window_days)
    if not twins:
        return _result(cid, title, Outcome.PASS, Severity.INFO,
                       "No other invoice from this vendor matches this amount "
                       "and period.")

    return _result(
        cid, title, Outcome.FAIL, Severity.HIGH,
        "Same vendor, same amount, within %d days of %d other invoice(s). "
        "Invoice numbers differ, which is what a re-submission changes."
        % (policy.duplicate_window_days, len(twins)),
        [Evidence("invoice", other.invoice_id,
                  "%s dated %s" % (rupees(other.amount_minor), other.created_at))
         for other in twins])


# ---------------------------------------------------------------- payments
def _bank_change_before_payment(event: FinancialEvent, twin: Twin,
                                policy: Any) -> ControlResult | None:
    cid, title = "PAY-001", "Vendor bank account changed shortly before payment"
    payment = twin.payments.get(event.entity_id)
    if payment is None:
        return None

    vendor = twin.vendors.get(payment.vendor_id)
    if vendor is None:
        return _result(cid, title, Outcome.INSUFFICIENT_DATA, Severity.MEDIUM,
                       "Payment names vendor %s, which this platform has never "
                       "seen." % payment.vendor_id)

    if not vendor.bank_changed_at:
        return _result(cid, title, Outcome.PASS, Severity.INFO,
                       "This vendor's bank account has not changed.")

    gap = _days_between(vendor.bank_changed_at, payment.requested_at)
    if gap > policy.bank_change_window_days:
        return _result(cid, title, Outcome.PASS, Severity.INFO,
                       "Bank account last changed %s before this payment."
                       % _days(gap))

    return _result(
        cid, title, Outcome.FAIL, Severity.CRITICAL,
        "Bank account changed %s before this payment. That is the shape of an "
        "invoice-redirection attempt, and is worth a phone call to a number "
        "held before the change." % _days(gap),
        [Evidence("vendor", vendor.vendor_id,
                  "account changed on %s" % vendor.bank_changed_at),
         Evidence("bank_account", vendor.bank_account_id or "unknown",
                  "current account, first seen %s" % vendor.bank_changed_at),
         Evidence("bank_account", ", ".join(vendor.previous_bank_ids) or "none",
                  "previous account(s)")])


def _payment_amount_anomaly(event: FinancialEvent, twin: Twin,
                            policy: Any) -> ControlResult | None:
    cid, title = "PAY-002", "Payment size against this vendor's history"
    payment = twin.payments.get(event.entity_id)
    if payment is None:
        return None

    vendor = twin.vendors.get(payment.vendor_id)
    if vendor is None or vendor.is_new:
        settled = len(vendor.paid_amounts) if vendor else 0
        return _result(
            cid, title, Outcome.INSUFFICIENT_DATA, Severity.MEDIUM,
            "%s to this vendor — too little history to say what is normal."
            % ("No settled payments" if not settled
               else "Only %d settled payment%s" % (settled,
                    "" if settled == 1 else "s")),
            [Evidence("vendor", payment.vendor_id,
                      "%d settled payments on record" % settled)])

    median, spread = vendor.typical_payment()
    deviation = vendor.deviation(payment.amount_minor)
    evidence = [Evidence("vendor_history", vendor.vendor_id,
                         "usually %s across %d settled payments"
                         % (rupees(median), len(vendor.paid_amounts)))]

    if deviation < policy.amount_deviation_sigma:
        return _result(cid, title, Outcome.PASS, Severity.INFO,
                       "%s is in line with this vendor's usual %s."
                       % (rupees(payment.amount_minor), rupees(median)), evidence)

    return _result(
        cid, title, Outcome.FAIL, Severity.HIGH,
        "%.1f times the normal spread for this vendor, which usually sees %s."
        % (deviation, rupees(median)), evidence)


def _payment_splitting(event: FinancialEvent, twin: Twin,
                       policy: Any) -> ControlResult | None:
    cid, title = "PAY-003", "Payments split below an approval threshold"
    payment = twin.payments.get(event.entity_id)
    if payment is None or not policy.approval_threshold_minor:
        return None

    threshold = policy.approval_threshold_minor
    if payment.amount_minor >= threshold:
        return _result(cid, title, Outcome.PASS, Severity.INFO,
                       "This payment is above the approval threshold, so it is "
                       "not avoiding one.")

    siblings = [
        p for p in twin.payments.values()
        if p.payment_id != payment.payment_id
        and p.vendor_id == payment.vendor_id
        and p.amount_minor < threshold
        and p.status != "rejected"
        and _days_between(p.requested_at, payment.requested_at)
        <= policy.splitting_window_days
    ]
    total = payment.amount_minor + sum(p.amount_minor for p in siblings)

    if not siblings or total < threshold:
        return _result(cid, title, Outcome.PASS, Severity.INFO,
                       "Nothing else to this vendor in the window combines past "
                       "the threshold.")

    # Someone evading an approval lands just the other side of it. A vendor
    # simply being paid a lot in one week clears it by miles, and reading that
    # as evasion flags exactly the customers who buy the most.
    if total > threshold * policy.splitting_overshoot:
        return _result(
            cid, title, Outcome.PASS, Severity.INFO,
            "These payments total %s, far past the %s threshold. Evading an "
            "approval means landing just over it, not %.1f times over."
            % (rupees(total), rupees(threshold), total / threshold))

    return _result(
        cid, title, Outcome.FAIL, Severity.CRITICAL,
        "%d payments to this vendor within %s total %s, each below the %s "
        "approval threshold. Individually they need no approval; together they "
        "do."
        % (len(siblings) + 1, _days(policy.splitting_window_days),
           rupees(total), rupees(threshold)),
        [Evidence("payment", p.payment_id,
                  "%s requested %s" % (rupees(p.amount_minor), p.requested_at))
         for p in siblings])


def _approval_required(event: FinancialEvent, twin: Twin,
                       policy: Any) -> ControlResult | None:
    cid, title = "PAY-004", "Approval threshold"
    payment = twin.payments.get(event.entity_id)
    if payment is None or not policy.approval_threshold_minor:
        return None

    if payment.amount_minor < policy.approval_threshold_minor:
        return _result(cid, title, Outcome.PASS, Severity.INFO,
                       "Below the approval threshold.")

    return _result(
        cid, title, Outcome.WARN, Severity.MEDIUM,
        "%s is at or above the %s threshold and needs %s approval."
        % (rupees(payment.amount_minor),
           rupees(policy.approval_threshold_minor), policy.approver_role),
        [Evidence("policy", policy.version,
                  "payments at or above %s require %s"
                  % (rupees(policy.approval_threshold_minor),
                     policy.approver_role))])


def _payment_three_way(event: FinancialEvent, twin: Twin,
                       policy: Any) -> ControlResult | None:
    """The full three-way match, at the moment money would move.

    This is where a missing goods receipt is a real finding: paying for
    something nobody recorded receiving is the whole reason the control exists.
    """
    cid, title = "PAY-005", "Goods received before payment"
    payment = twin.payments.get(event.entity_id)
    if payment is None:
        return None
    if not payment.invoice_id:
        return _result(cid, title, Outcome.INSUFFICIENT_DATA, Severity.MEDIUM,
                       "This payment names no invoice, so there is nothing to "
                       "match a receipt against.")

    invoice = twin.invoices.get(payment.invoice_id)
    if invoice is None:
        return _result(cid, title, Outcome.INSUFFICIENT_DATA, Severity.HIGH,
                       "Payment names invoice %s, which this platform has never "
                       "seen." % payment.invoice_id,
                       [Evidence("payment", payment.payment_id,
                                 "references invoice %s" % payment.invoice_id)])

    if invoice.goods_received:
        return _result(cid, title, Outcome.PASS, Severity.INFO,
                       "Goods were recorded as received against this invoice.",
                       [Evidence("goods_receipt", invoice.invoice_id,
                                 "quantity %g" % invoice.received_quantity)])

    return _result(
        cid, title, Outcome.FAIL, Severity.HIGH,
        "Nobody has recorded receiving the goods on invoice %s."
        % invoice.invoice_id,
        [Evidence("invoice", invoice.invoice_id,
                  "%s, no goods receipt on record" % rupees(invoice.amount_minor))])


# ----------------------------------------------------------------- vendors
def _shared_bank_account(event: FinancialEvent, twin: Twin,
                         policy: Any) -> ControlResult | None:
    cid, title = "VEN-001", "Bank account shared between parties"
    payment = twin.payments.get(event.entity_id)
    vendor_id = payment.vendor_id if payment else event.entity_id
    vendor = twin.vendors.get(vendor_id)
    if vendor is None or not vendor.bank_account_id:
        return None

    shared = twin.accounts_shared_with(vendor_id)
    if not shared:
        return _result(cid, title, Outcome.PASS, Severity.INFO,
                       "This vendor's account is not used by anyone else.")

    evidence = [Evidence("bank_account", account,
                         "also used by " + ", ".join(sorted(others)))
                for account, others in shared.items()]
    return _result(
        cid, title, Outcome.FAIL, Severity.CRITICAL,
        "This vendor shares a bank account with %d other part(ies). Distinct "
        "suppliers do not normally share an account."
        % sum(len(v) for v in shared.values()), evidence)


def _new_vendor_large_payment(event: FinancialEvent, twin: Twin,
                              policy: Any) -> ControlResult | None:
    cid, title = "VEN-002", "Large payment to a vendor with no history"
    payment = twin.payments.get(event.entity_id)
    if payment is None:
        return None

    vendor = twin.vendors.get(payment.vendor_id)
    if vendor is None or not vendor.is_new:
        return _result(cid, title, Outcome.PASS, Severity.INFO,
                       "This vendor has settled history to judge against.")

    if payment.amount_minor < policy.new_vendor_ceiling_minor:
        return _result(cid, title, Outcome.PASS, Severity.INFO,
                       "New vendor, but the amount is modest.")

    # A first payment backed by a purchase order that was raised and goods
    # somebody recorded receiving is a new supplier being paid properly. What
    # this control is for is a large payment to an unknown party with nothing
    # corroborating it but the invoice itself.
    invoice = twin.invoices.get(payment.invoice_id)
    if invoice is not None and invoice.po_id and invoice.goods_received:
        return _result(
            cid, title, Outcome.PASS, Severity.INFO,
            "New vendor, but the payment is backed by purchase order %s and a "
            "recorded goods receipt." % invoice.po_id,
            [Evidence("purchase_order", invoice.po_id, "raised before invoice"),
             Evidence("goods_receipt", invoice.invoice_id, "goods recorded as received")])

    return _result(
        cid, title, Outcome.FAIL, Severity.HIGH,
        "This vendor has %s on record. A large first payment is worth "
        "verifying against something other than the invoice itself."
        % ("no settled payments" if not vendor.paid_amounts
           else "only %d settled payment%s" % (len(vendor.paid_amounts),
                "" if len(vendor.paid_amounts) == 1 else "s")),
        [Evidence("vendor", vendor.vendor_id,
                  "created %s, %d settled payments"
                  % (vendor.created_at or "unknown", len(vendor.paid_amounts)))])


# --------------------------------------------------------------- expenses
def _expense_policy(event: FinancialEvent, twin: Twin,
                    policy: Any) -> ControlResult | None:
    cid, title = "EXP-001", "Expense within policy"
    limit = policy.expense_limits.get(event.payload.get("category", ""), 0)
    if not limit:
        return _result(cid, title, Outcome.INSUFFICIENT_DATA, Severity.LOW,
                       "No policy limit is defined for category %r."
                       % event.payload.get("category", ""))

    if event.amount_minor <= limit:
        return _result(cid, title, Outcome.PASS, Severity.INFO,
                       "%s is within the %s limit."
                       % (rupees(event.amount_minor), rupees(limit)))

    return _result(
        cid, title, Outcome.FAIL, Severity.MEDIUM,
        "%s exceeds the %s limit for %s by %s."
        % (rupees(event.amount_minor), rupees(limit),
           event.payload.get("category", "this category"),
           rupees(event.amount_minor - limit)),
        [Evidence("policy", policy.version,
                  "%s limit is %s" % (event.payload.get("category", ""),
                                      rupees(limit)))])


INVOICE_EVENTS = frozenset({EventType.INVOICE_CREATED, EventType.INVOICE_UPDATED})
PAYMENT_EVENTS = frozenset({EventType.PAYMENT_REQUESTED, EventType.PAYMENT_APPROVED})
EXPENSE_EVENTS = frozenset({EventType.EXPENSE_SUBMITTED})

REGISTRY: tuple[Control, ...] = (
    Control("INV-001", "Invoice against PO", INVOICE_EVENTS, _invoice_vs_po),
    Control("INV-002", "Duplicate invoice", INVOICE_EVENTS, _duplicate_invoice),
    Control("PAY-001", "Bank change before payment", PAYMENT_EVENTS,
            _bank_change_before_payment),
    Control("PAY-002", "Payment amount anomaly", PAYMENT_EVENTS,
            _payment_amount_anomaly),
    Control("PAY-003", "Payment splitting", PAYMENT_EVENTS, _payment_splitting),
    Control("PAY-004", "Approval threshold", PAYMENT_EVENTS, _approval_required),
    Control("PAY-005", "Goods received before payment", PAYMENT_EVENTS,
            _payment_three_way),
    Control("VEN-001", "Shared bank account", PAYMENT_EVENTS, _shared_bank_account),
    Control("VEN-002", "New vendor, large payment", PAYMENT_EVENTS,
            _new_vendor_large_payment),
    Control("EXP-001", "Expense policy", EXPENSE_EVENTS, _expense_policy),
)


def run_controls(event: FinancialEvent, twin: Twin, policy: Any) -> list[ControlResult]:
    """Every control that applies to this event, in registry order.

    A control raising is itself a finding: it means the platform could not
    evaluate something it was supposed to, which is reported rather than
    swallowed into a pass.
    """
    out: list[ControlResult] = []
    for control in REGISTRY:
        if event.event_type not in control.applies_to:
            continue
        try:
            result = control.run(event, twin, policy)
        except Exception as exc:                          # noqa: BLE001
            out.append(_result(control.control_id, control.title,
                               Outcome.INSUFFICIENT_DATA, Severity.MEDIUM,
                               "This control could not be evaluated (%s)."
                               % type(exc).__name__))
            continue
        if result is not None:
            out.append(result)
    return out
