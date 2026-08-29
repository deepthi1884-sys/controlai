"""The cockpit.

It is a surface onto decisions that already exist, so what needs pinning is the
surface: the queue is complete and ordered by urgency, every row opens into its
full trace, the effectiveness caveat is not quietly dropped, and it does not
listen on a network.
"""

from __future__ import annotations

import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from controlai.web import Handler, Session, cockpit, decision_page  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SESSION = Session()


class _Server:
    def __enter__(self) -> str:
        Handler.session = SESSION
        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return "http://127.0.0.1:%d" % self.httpd.server_address[1]

    def __exit__(self, *exc: object) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


def _get(url: str) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=60) as r:
            return r.status, r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8")


def test_every_open_exception_reaches_the_queue() -> None:
    """The queue is the reason anyone opens the page. Nothing may be dropped."""
    page = cockpit(SESSION)
    for row in SESSION.fabric.exceptions():
        assert row["event_id"][:16] in page, row["event_id"]


def test_queue_is_ordered_by_urgency() -> None:
    risks = [r["risk"] for r in SESSION.fabric.exceptions()]
    assert risks == sorted(risks, reverse=True)


def test_every_row_opens_into_its_full_trace() -> None:
    for row in SESSION.fabric.exceptions():
        page = decision_page(SESSION, row["event_id"][:16])
        for control in row["body"]["controls"]:
            assert control["control_id"] in page, control["control_id"]


def test_what_was_not_checked_is_shown() -> None:
    """Confidence dropped for a reason; the reason has to be on the page."""
    with_unknowns = [r for r in SESSION.fabric.exceptions()
                     if r["body"].get("unknowns")]
    assert with_unknowns
    page = decision_page(SESSION, with_unknowns[0]["event_id"][:16])
    assert "What was not checked" in page


def test_the_effectiveness_caveat_is_not_dropped() -> None:
    """A 100% built on self-written attacks must never appear unqualified."""
    page = cockpit(SESSION)
    assert "100%" in page
    assert "Read this sceptically" in page
    assert "same author wrote the attacks" in page


def test_untrusted_text_is_escaped() -> None:
    """Event payloads are written by other people's systems, and land in HTML.

    The vendor name here arrives from a connector and is rendered on the
    decision page, so it has to come out inert.
    """
    from controlai.engine import ControlFabric
    from controlai.events import EntityType, EventType, FinancialEvent

    hostile = "<img src=x onerror=alert(1)>"
    fabric = ControlFabric("org_x")
    fabric.process(FinancialEvent(
        event_type=EventType.VENDOR_CREATED, occurred_at="2026-06-01",
        organization_id="org_x", entity_type=EntityType.VENDOR,
        entity_id=hostile, source_system=hostile,
        payload={"name": hostile}))
    payment = FinancialEvent(
        event_type=EventType.PAYMENT_REQUESTED, occurred_at="2026-06-02",
        organization_id="org_x", entity_type=EntityType.PAYMENT,
        entity_id="pay_x", source_system=hostile, amount_minor=9_000_000,
        payload={"vendor_id": hostile, "invoice_id": hostile})
    fabric.process(payment)

    # A deliberate stub: a full Session would build the whole scenario, and
    # what is under test is the rendering of one hostile decision.
    session = Session.__new__(Session)
    session.fabric = fabric
    session.policy = fabric.policy
    session.processed = []
    session.live = []
    page = decision_page(session, payment.event_id[:16])
    assert hostile not in page
    assert "&lt;img" in page


def test_serves_the_cockpit_and_a_decision() -> None:
    with _Server() as base:
        status, page = _get(base + "/")
        assert status == 200 and "Waiting on a decision" in page

        first = SESSION.fabric.exceptions()[0]["event_id"][:16]
        status, detail = _get(base + "/decision/" + first)
        assert status == 200 and "Controls executed" in detail


def test_unknown_path_is_handled() -> None:
    with _Server() as base:
        status, page = _get(base + "/nope")
    assert status == 404 and "does not exist" in page


def test_api_reports_both_summary_and_effectiveness() -> None:
    with _Server() as base:
        status, raw = _get(base + "/api/state")
    assert status == 200
    data = json.loads(raw)
    assert data["summary"]["chain_ok"] is True
    assert "precision" in data["effectiveness"]


def test_binds_loopback_only() -> None:
    source = (ROOT / "controlai" / "web.py").read_text(encoding="utf-8")
    assert '"127.0.0.1"' in source
    assert "0.0.0.0" not in source


if __name__ == "__main__":
    import traceback

    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    fns = [(n, f) for n, f in sorted(globals().items())
           if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in fns:
        try:
            fn()
            print("  PASS  %s" % name)
        except Exception:
            failed += 1
            print("  FAIL  %s" % name)
            traceback.print_exc()
    print("\n%d passed, %d failed" % (len(fns) - failed, failed))
    raise SystemExit(1 if failed else 0)
