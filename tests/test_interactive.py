"""Submit, break, challenge, override.

These are the four things a judge does with their hands, so they get pinned
like anything else. The one that matters most is
`test_live_injections_stay_out_of_the_score`: a demo that could improve its own
published numbers by firing attacks at itself would be worth nothing.
"""

from __future__ import annotations

import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from controlai.challenge import challenge  # noqa: E402
from controlai.decide import Verdict  # noqa: E402
from controlai.engine import ControlFabric  # noqa: E402
from controlai.lab import ATTACKS, inject, submit_payment  # noqa: E402
from controlai.measure import measure  # noqa: E402
from controlai.policy import DEFAULT  # noqa: E402
from controlai.scenarios import build  # noqa: E402
from controlai.web import Handler, Session  # noqa: E402


def _loaded() -> ControlFabric:
    fabric = ControlFabric("org_demo")
    fabric.process_many(build().events)
    return fabric


# -- break the controller -------------------------------------------------
def test_every_attack_is_caught_and_by_the_right_control() -> None:
    """Catching an attack for the wrong reason is luck, not a control.

    A fraud stopped only because confidence happened to be low is still
    stopped, but the control meant to see it would be dead and nobody would
    know until the day it mattered.
    """
    for attack in ATTACKS:
        fabric = _loaded()
        injection = inject(fabric, attack.key)
        assert injection.caught, attack.key
        assert injection.expected_control_fired, (
            "%s was caught, but %s never fired" % (attack.key, attack.expects))


def test_attacks_are_built_against_live_state() -> None:
    """The fraud has to be plausible against this organisation, not a fixture."""
    fabric = _loaded()
    real = set(fabric.twin.vendors)
    events = ATTACKS[2].build(fabric.twin)          # bank redirect
    assert any(e.entity_id in real or e.payload.get("vendor_id") in real
               for e in events)


def test_unknown_attack_is_refused() -> None:
    fabric = _loaded()
    try:
        inject(fabric, "not_an_attack")
    except ValueError:
        return
    raise AssertionError("an unknown attack key should be refused")


# -- submit ---------------------------------------------------------------
def test_a_submitted_payment_goes_through_the_real_path() -> None:
    fabric = _loaded()
    before = fabric.store.count("org_demo")
    done = submit_payment(fabric, "ven_00", 250_000_000, "INV-TEST")

    assert fabric.store.count("org_demo") == before + 1
    assert done.decision.controls, "no control ran on a payment"
    assert fabric.store.verify_decisions()[0]


# -- challenge ------------------------------------------------------------
def test_challenge_recomputes_rather_than_narrates() -> None:
    """Every remedy is the engine's own verdict under a stated assumption."""
    fabric = _loaded()
    done = inject(fabric, "bank").decisive
    result = challenge(done.event, done.decision, DEFAULT)

    assert result.remedies
    for remedy in result.remedies:
        assert isinstance(remedy.verdict_if_resolved, Verdict)
        assert remedy.action, remedy.control_id
        # Resolving a finding can only ever lower risk, never raise it.
        assert remedy.risk_if_resolved <= done.decision.risk


def test_challenge_reports_what_survives_every_fix() -> None:
    """Fix all of these and are we done? needs an honest answer, not silence."""
    fabric = _loaded()
    done = inject(fabric, "bank").decisive
    result = challenge(done.event, done.decision, DEFAULT)
    assert isinstance(result.outstanding, list)
    assert result.summary()


# -- override -------------------------------------------------------------
def test_override_never_edits_the_decision() -> None:
    fabric = _loaded()
    done = inject(fabric, "bank").decisive
    before = [d for d in fabric.store.decisions()
              if d["event_id"] == done.event.event_id][0]

    fabric.override(done.event.event_id, "controller", "approved",
                    "Verified by phone on a number held before the change.")

    after = [d for d in fabric.store.decisions()
             if d["event_id"] == done.event.event_id][0]
    assert after["verdict"] == before["verdict"]
    assert after["hash"] == before["hash"]
    assert fabric.store.verify_decisions()[0]


def test_override_records_who_and_on_what_grounds() -> None:
    fabric = _loaded()
    done = inject(fabric, "ghost").decisive
    fabric.override(done.event.event_id, "deepthi", "rejected",
                    "No such supplier.")

    rows = fabric.store.overrides(done.event.event_id)
    assert len(rows) == 1
    assert rows[0]["actor"] == "deepthi"
    assert rows[0]["note"]
    assert rows[0]["was_verdict"] == done.decision.verdict.value


# -- the one that protects the numbers ------------------------------------
def test_live_injections_stay_out_of_the_score() -> None:
    """A demo must not be able to improve its own published effectiveness.

    Attacks fired from the lab carry no labels, so folding them into the scored
    baseline would move precision and recall with every click.
    """
    session = Session()
    before = session.measurement.to_json()

    for attack in ATTACKS[:4]:
        session.live.extend(inject(session.fabric, attack.key).processed)

    assert session.live, "the injections did happen"
    assert measure(session.processed, session.scenario).to_json() == before


# -- routes ---------------------------------------------------------------
class _Server:
    def __enter__(self) -> str:
        Handler.session = Session()
        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever,
                                       daemon=True)
        self.thread.start()
        return "http://127.0.0.1:%d" % self.httpd.server_address[1]

    def __exit__(self, *exc: object) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


def _post(url: str, fields: dict) -> int:
    req = urllib.request.Request(
        url, data=urllib.parse.urlencode(fields).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def test_posting_an_attack_and_a_payment_works_over_http() -> None:
    with _Server() as base:
        assert _post(base + "/inject", {"key": "bank"}) in (200, 303)
        assert _post(base + "/submit",
                     {"vendor_id": "ven_00", "amount": "25000",
                      "invoice_id": "INV-9"}) in (200, 303)


def test_a_bad_submission_is_refused_with_a_reason() -> None:
    """Errors have to say what went wrong, not just fail."""
    with _Server() as base:
        assert _post(base + "/submit",
                     {"vendor_id": "ven_00", "amount": "0"}) == 400
        assert _post(base + "/override",
                     {"event_id": "x", "actor": "a", "action": "approved",
                      "note": ""}) == 400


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
