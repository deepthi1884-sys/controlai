"""The control cockpit.

A finance controller does not read a terminal. They open one page and want the
same three answers every morning: what came in, what is waiting on me, and can
I trust what this thing decided.

So the page is built in that order. The exception queue sits above the summary
tiles, because the tiles are reassurance and the queue is work. Every row opens
into the full control trace -- what ran, what each one found, what evidence it
rested on, and the hash linking it to the decision before.

Standard library only, and bound to 127.0.0.1. This reads an organisation's
entire financial history and has no authentication; it has no business
listening on a network.
"""

from __future__ import annotations

import html
import json
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from .challenge import challenge
from .decide import Verdict
from .engine import ControlFabric
from .events import rupees
from .lab import ATTACKS, inject, submit_payment
from .measure import measure
from .policy import DEFAULT, Policy
from .scenarios import build
from .store import EventStore

VERDICT_TONE = {"allow": "ok", "review": "warn", "block": "bad",
                "escalate": "bad"}
VERDICT_WORD = {"allow": "Cleared", "review": "Needs a human",
                "block": "Blocked", "escalate": "Escalated"}
OUTCOME_MARK = {"pass": ("ok", "passed"), "fail": ("bad", "FAILED"),
                "warn": ("warn", "noted"), "insufficient_data": ("dim", "not checked")}


def _e(text: object) -> str:
    return html.escape(str(text))


class Session:
    """One loaded month. Rebuilt on demand rather than held as global state."""

    def __init__(self, seed: int = 7, policy: Policy | None = None) -> None:
        self.seed = seed
        self.policy = policy or DEFAULT
        self.scenario = build(seed=seed)
        self.fabric = ControlFabric("org_demo", EventStore(), self.policy)
        # The scored baseline. Anything injected live afterwards is kept out of
        # it -- an attack fired from the lab has no place in a precision figure
        # measured against the scenario's labels, and folding it in would let
        # the demo quietly improve its own numbers.
        self.processed = self.fabric.process_many(self.scenario.events)
        self.measurement = measure(self.processed, self.scenario)
        self.live: list[Any] = []          # injections and manual submissions

    def decision_for(self, prefix: str) -> dict | None:
        for d in self.fabric.store.decisions():
            if d["event_id"].startswith(prefix):
                return d
        return None

    def event_for(self, event_id: str):
        for p in list(self.processed) + list(self.live):
            if p.event.event_id == event_id:
                return p
        return None


# ---------------------------------------------------------------- rendering
def cockpit(session: Session) -> str:
    fab = session.fabric
    summary = fab.summary()
    m = session.measurement
    verdicts = summary["verdicts"]

    queue = fab.exceptions()
    held = [p for p in session.processed if p.intercepted]

    P: list[str] = [_STYLE, '<div class="wrap">']
    A = P.append

    A('<header class="head">')
    A('<p class="eyebrow">Control cockpit · %s</p>' % _e(summary["policy_version"]))
    A("<h1>%d financial events evaluated</h1>" % summary["events"])
    # The tip is free; verifying re-hashes every record. Claiming "verified"
    # on a page that renders constantly would either be a lie or make the page
    # slow, so the page states the tip and offers the audit as an action.
    A('<p class="meta">%d decisions &nbsp;·&nbsp; chain tip <b>%s</b> '
      '&nbsp;·&nbsp; <a class="verify" href="/verify">verify the chain</a> '
      '&nbsp;·&nbsp; %d dead letters</p>'
      % (summary["decisions"], _e(summary["chain_tip"] or "—"),
         summary["dead_letters"]))
    A("</header>")

    # The work comes before the reassurance.
    A('<section><h2>Waiting on a decision <span class="count">%d</span></h2>'
      % len(queue))
    if not queue:
        A('<p class="empty">Nothing is waiting.</p>')
    else:
        A('<div class="queue">')
        for row in queue:
            body = row["body"]
            tone = VERDICT_TONE.get(row["verdict"], "warn")
            p = session.event_for(row["event_id"])
            amount = rupees(p.event.amount_minor) if p else ""
            A('<a class="item %s" href="/decision/%s">' % (tone, row["event_id"][:16]))
            A('<div class="item-top"><span class="amt">%s</span>'
              '<span class="tag %s">%s</span></div>'
              % (_e(amount), tone, VERDICT_WORD.get(row["verdict"], row["verdict"])))
            A('<div class="why">%s</div>' % _e(body["reason"]))
            A('<div class="bars"><span>risk %d</span><span>confidence %.0f%%</span>'
              % (row["risk"], row["confidence"] * 100))
            if body.get("unknowns"):
                A('<span class="dim">%d not checked</span>' % len(body["unknowns"]))
            A("</div></a>")
        A("</div>")
    A("</section>")

    A('<div class="tiles">')
    for key in ("allow", "review", "block", "escalate"):
        if key == "block" and not verdicts.get(key):
            continue
        A('<div class="tile %s"><span class="n">%d</span><span class="l">%s</span></div>'
          % (VERDICT_TONE[key], verdicts.get(key, 0), VERDICT_WORD[key]))
    A("</div>")

    if held:
        A('<div class="callout"><b>%d payment(s) would have been held before '
          'execution</b> — %s. Preventive control is decided here but not wired '
          'to a payment rail.</div>'
          % (len(held), ", ".join(_e(p.event.entity_id) for p in held)))

    # Effectiveness, with the caveat attached rather than in a footnote.
    A('<section><h2>Control effectiveness</h2>')
    A('<div class="strip">')
    for label, value, tone in (
        ("precision", "%.0f%%" % (m.precision * 100), "ok"),
        ("recall", "%.0f%%" % (m.recall * 100), "ok"),
        ("false positives", str(len(m.false_positive)),
         "ok" if not m.false_positive else "warn"),
        ("missed attacks", str(len(m.false_negative)),
         "ok" if not m.false_negative else "bad"),
        ("coverage", "%.0f%%" % (m.coverage * 100), "dim"),
    ):
        A('<div class="stat %s"><span class="n">%s</span><span class="l">%s</span></div>'
          % (tone, value, label))
    A("</div>")
    A('<p class="caveat"><b>Read this sceptically.</b> The same author wrote the '
      'attacks and the controls, so it measures whether the controls catch the '
      'frauds that author imagined. The false-positive count is the more '
      'trustworthy number — nine in ten events here are ordinary purchasing, and '
      'flagging them would be an unforced error.</p>')

    A('<div class="scroll"><table><thead><tr><th>Attack</th><th>Result</th>'
      "</tr></thead><tbody>")
    for name, verdict in sorted(m.caught_by_attack.items()):
        A('<tr><td>%s</td><td class="ok">caught — %s</td></tr>'
          % (_e(name.replace("_", " ")), _e(verdict)))
    for name in sorted(m.missed_attacks):
        A('<tr><td>%s</td><td class="bad">MISSED</td></tr>' % _e(name))
    A("</tbody></table></div></section>")

    # -- live: submit a payment ------------------------------------------
    A('<section><h2>Submit a payment</h2>')
    A('<p class="sub">Goes through the same path as everything above: appended '
      'to the log, folded into the twin, every applicable control run, decided, '
      'and chained. Nothing about it is staged.</p>')
    A('<form class="panel" method="post" action="/submit">')
    A('<div class="fields">')
    vendors = sorted(session.fabric.twin.vendors.values(),
                     key=lambda v: -len(v.paid_amounts))[:8]
    A('<label>Vendor<select name="vendor_id">')
    for v in vendors:
        A('<option value="%s">%s — usually %s across %d payments</option>'
          % (_e(v.vendor_id), _e(v.name or v.vendor_id),
             _e(rupees(v.typical_payment()[0])), len(v.paid_amounts)))
    A("</select></label>")
    A('<label>Amount in rupees<input name="amount" type="number" min="1" '
      'step="1" value="2500000" required></label>')
    A('<label>Invoice reference<input name="invoice_id" '
      'placeholder="INV-1234"></label>')
    A("</div>")
    A('<button type="submit">Evaluate payment</button>')
    A("</form></section>")

    # -- live: adversarial lab -------------------------------------------
    A('<section><h2>Break the controller</h2>')
    A('<p class="sub">Each button injects a real fraud pattern into the running '
      'fabric, built against this organisation\'s actual vendors. The verdict is '
      'whatever the engine returns. If one gets through, it says so.</p>')
    A('<div class="attacks">')
    for a in ATTACKS:
        A('<form method="post" action="/inject" class="attack">')
        A('<input type="hidden" name="key" value="%s">' % _e(a.key))
        A('<button type="submit" class="ghost">%s</button>' % _e(a.title))
        A('<span class="adesc">%s</span>' % _e(a.description))
        A("</form>")
    A("</div>")

    if session.live:
        A('<div class="livelog"><h3>Fired in this session</h3>')
        for p in reversed(session.live[-10:]):
            tone = VERDICT_TONE.get(p.decision.verdict.value, "warn")
            A('<a class="liverow %s" href="/decision/%s">'
              '<span class="tag %s">%s</span>'
              '<span class="lid">%s</span>'
              '<span class="lamt">%s</span>'
              '<span class="lrisk">risk %d</span></a>'
              % (tone, p.event.event_id[:16], tone,
                 VERDICT_WORD.get(p.decision.verdict.value, "?"),
                 _e(p.event.entity_id), _e(rupees(p.event.amount_minor)),
                 p.decision.risk))
        A("</div>")
    A("</section>")

    A('<footer>controlai · stages 0–4 · standard library only · '
      'bound to 127.0.0.1</footer>')
    A("</div>")
    return "\n".join(P)


def decision_page(session: Session, prefix: str) -> str:
    row = session.decision_for(prefix)
    if row is None:
        return _oops("No decision recorded for %s." % prefix,
                     "Open a row from the queue rather than typing an id.")

    body = row["body"]
    p = session.event_for(row["event_id"])
    tone = VERDICT_TONE.get(body["verdict"], "warn")

    P: list[str] = [_STYLE, '<div class="wrap">']
    A = P.append
    A('<p class="back"><a href="/">← back to the cockpit</a></p>')

    A('<header class="head">')
    A('<p class="eyebrow">Decision · %s</p>' % _e(row["event_id"][:16]))
    if p:
        A("<h1>%s &nbsp;<span class='tag %s'>%s</span></h1>"
          % (_e(rupees(p.event.amount_minor)), tone,
             VERDICT_WORD.get(body["verdict"], body["verdict"])))
        A('<p class="meta">%s &nbsp;·&nbsp; %s &nbsp;·&nbsp; from %s</p>'
          % (_e(p.event.event_type.value), _e(p.event.occurred_at),
             _e(p.event.source_system)))
    A("</header>")

    A('<div class="strip">')
    A('<div class="stat %s"><span class="n">%d</span><span class="l">risk of 100</span></div>'
      % ("bad" if body["risk"] >= 75 else "warn" if body["risk"] else "ok",
         body["risk"]))
    A('<div class="stat %s"><span class="n">%.0f%%</span>'
      '<span class="l">confidence</span></div>'
      % ("warn" if body["confidence"] < 0.7 else "ok", body["confidence"] * 100))
    A('<div class="stat dim"><span class="n">%d</span>'
      '<span class="l">controls run</span></div>' % len(body["controls"]))
    A("</div>")

    A('<p class="reason">%s</p>' % _e(body["reason"]))

    A('<section><h2>Controls executed</h2><div class="controls">')
    for c in body["controls"]:
        cls, word = OUTCOME_MARK.get(c["outcome"], ("dim", c["outcome"]))
        A('<div class="control %s">' % cls)
        A('<div class="c-top"><span class="cid">%s</span>'
          '<span class="cstate %s">%s</span></div>' % (_e(c["control_id"]), cls, word))
        A('<div class="ctitle">%s</div>' % _e(c["title"]))
        A('<div class="cwhy">%s</div>' % _e(c["explanation"]))
        for ev in c["evidence"]:
            A('<div class="ev"><span class="ekind">%s</span>'
              '<span class="eref">%s</span><span class="edet">%s</span></div>'
              % (_e(ev["kind"]), _e(ev["reference"]), _e(ev["detail"])))
        A("</div>")
    A("</div></section>")

    if body.get("unknowns"):
        A('<section><h2>What was not checked</h2><div class="unknowns">')
        for u in body["unknowns"]:
            A("<div>%s</div>" % _e(u))
        A("</div>")
        A('<p class="caveat">These lowered confidence without lowering risk, '
          'which is why this reached a human rather than being cleared.</p>')
        A("</section>")

    # -- challenge the decision -------------------------------------------
    if p is not None and body["controls"]:
        ch = challenge(p.event, p.decision, session.policy)
        A('<section><h2>Challenge this decision</h2>')
        A('<p class="sub">Each line below is the verdict the engine actually '
          'returns when that finding is treated as resolved and the decision is '
          'recomputed. It is not a guess about what might help.</p>')
        A('<p class="reason">%s</p>' % _e(ch.summary()))
        if ch.remedies:
            A('<div class="remedies">')
            for r in ch.remedies:
                A('<div class="remedy %s">' % ("ok" if r.sufficient else "dim"))
                A('<div class="r-top"><span class="cid">%s</span>'
                  '<span class="rverdict">resolve this → <b>%s</b> (risk %d)</span></div>'
                  % (_e(r.control_id), _e(r.verdict_if_resolved.value.upper()),
                     r.risk_if_resolved))
                A('<div class="raction">%s</div>' % _e(r.action))
                A("</div>")
            A("</div>")
        if ch.outstanding:
            A('<p class="caveat"><b>Still outstanding even then:</b> %s</p>'
              % _e("; ".join(ch.outstanding)))
        A("</section>")

    # -- human authority ---------------------------------------------------
    existing = session.fabric.store.overrides(row["event_id"])
    A('<section><h2>Human decision</h2>')
    if existing:
        A('<div class="overrides">')
        for o in existing:
            A('<div class="ov"><span class="tag ok">%s</span>'
              '<span>%s</span><span class="dim">was %s</span></div>'
              % (_e(o["action"]), _e(o["actor"]), _e(o["was_verdict"])))
            if o["note"]:
                A('<div class="ovnote">%s</div>' % _e(o["note"]))
        A("</div>")
    A('<form class="panel" method="post" action="/override">')
    A('<input type="hidden" name="event_id" value="%s">' % _e(row["event_id"]))
    A('<div class="fields">')
    A('<label>Reviewer<input name="actor" value="controller" required></label>')
    A('<label>Decision<select name="action">'
      '<option value="approved">Approve anyway</option>'
      '<option value="rejected">Reject</option>'
      '<option value="escalated">Escalate further</option></select></label>')
    A('<label>Grounds<input name="note" required '
      'placeholder="What you verified, and how"></label>')
    A("</div>")
    A('<button type="submit">Record decision</button>')
    A('<p class="sub">The original verdict is never edited. Both stand, in '
      'order, so the record shows what the platform concluded and what a person '
      'did about it.</p>')
    A("</form></section>")

    A('<footer>policy %s &nbsp;·&nbsp; prev %s &nbsp;·&nbsp; this %s</footer>'
      % (_e(body["policy_version"]), _e(row["prev_hash"][:16] or "—"),
         _e(row["hash"][:16])))
    A("</div>")
    return "\n".join(P)


def _verify_page(ok: bool, message: str) -> str:
    """The result of actually re-walking the chain."""
    tone = "ok" if ok else "bad"
    return ("%s<div class='wrap'>"
            "<p class='back'><a href='/'>← back to the cockpit</a></p>"
            "<header class='head'><p class='eyebrow'>Chain audit</p>"
            "<h1><span class='tag %s'>%s</span></h1>"
            "<p class='meta'>%s</p></header>"
            "<p class='sub'>Every decision is re-hashed with the one before it. "
            "A record altered or removed after the fact breaks every hash from "
            "that point on, and this names the first one. It cannot detect a "
            "rewrite by somebody who can recompute the whole chain — see "
            "docs/security.md.</p></div>"
            % (_STYLE, tone, "INTACT" if ok else "BROKEN", _e(message)))


def _oops(headline: str, hint: str) -> str:
    return ("%s<div class='wrap'><header class='head'>"
            "<p class='eyebrow'>Not found</p><h1>%s</h1>"
            "<p class='meta'>%s</p></header>"
            "<p class='back'><a href='/'>← back to the cockpit</a></p></div>"
            % (_STYLE, _e(headline), _e(hint)))


# ------------------------------------------------------------------ serving
class Handler(BaseHTTPRequestHandler):
    session: Session | None = None

    def log_message(self, fmt: str, *args: object) -> None:
        pass

    def _send(self, body: str, status: int = 200,
              ctype: str = "text/html") -> None:
        raw = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "%s; charset=utf-8" % ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        url = urlparse(self.path)
        session = Handler.session
        assert session is not None

        if url.path in ("/", "/index.html"):
            self._send(cockpit(session))
        elif url.path.startswith("/decision/"):
            self._send(decision_page(session, url.path.split("/")[-1]))
        elif url.path == "/verify":
            ok, message = session.fabric.store.verify_decisions()
            self._send(_verify_page(ok, message))
        elif url.path == "/api/state":
            ok, message = session.fabric.store.verify_decisions()
            self._send(json.dumps({
                "summary": session.fabric.summary(),
                "chain_ok": ok,
                "chain_detail": message,
                "effectiveness": session.measurement.to_json(),
            }, indent=2), ctype="application/json")
        elif url.path == "/reload":
            seed = int(parse_qs(url.query).get("seed", ["7"])[0])
            Handler.session = Session(seed=seed, policy=session.policy)
            self.send_response(303)
            self.send_header("Location", "/")
            self.end_headers()
        else:
            self._send(_oops("That page does not exist here.",
                             "The cockpit is at /."), 404)

    def _form(self) -> dict[str, str]:
        length = int(self.headers.get("Content-Length") or 0)
        if length > 64 * 1024:
            return {}
        raw = self.rfile.read(length).decode("utf-8", "replace")
        return {k: v[0] for k, v in parse_qs(raw).items()}

    def _redirect(self, to: str) -> None:
        self.send_response(303)
        self.send_header("Location", to)
        self.end_headers()

    def do_POST(self) -> None:
        url = urlparse(self.path)
        session = Handler.session
        assert session is not None
        form = self._form()

        try:
            if url.path == "/inject":
                injection = inject(session.fabric, form.get("key", ""))
                session.live.extend(injection.processed)
                target = injection.decisive
                self._redirect("/decision/%s" % target.event.event_id[:16]
                               if target else "/")

            elif url.path == "/submit":
                rupees_in = float(form.get("amount", "0") or 0)
                if rupees_in <= 0:
                    raise ValueError("Enter an amount greater than zero.")
                done = submit_payment(
                    session.fabric, form.get("vendor_id", ""),
                    int(round(rupees_in * 100)),
                    form.get("invoice_id", "").strip())
                session.live.append(done)
                self._redirect("/decision/%s" % done.event.event_id[:16])

            elif url.path == "/override":
                if not form.get("note", "").strip():
                    raise ValueError("Record the grounds for the decision.")
                session.fabric.override(
                    form.get("event_id", ""), form.get("actor", "reviewer"),
                    form.get("action", "approved"), form.get("note", ""))
                self._redirect("/decision/%s" % form.get("event_id", "")[:16])

            else:
                self._send(_oops("Nothing here accepts a form.",
                                 "The cockpit is at /."), 404)
        except Exception as exc:                             # noqa: BLE001
            self._send(_oops(str(exc) or type(exc).__name__,
                             "Nothing was recorded. Go back and try again."), 400)


def serve(port: int = 8770, seed: int = 7, policy: Policy | None = None,
          open_browser: bool = True) -> None:
    Handler.session = Session(seed=seed, policy=policy)
    server = HTTPServer(("127.0.0.1", port), Handler)
    url = "http://127.0.0.1:%d/" % port
    print("Control cockpit running at %s" % url)
    print("  %d events loaded · Ctrl-C to stop"
          % Handler.session.fabric.summary()["events"])
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:                                    # noqa: BLE001
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        server.server_close()


_STYLE = """<meta charset="utf-8"><title>Control cockpit</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500;600&family=Sora:wght@400;500;600&display=swap">
<style>
:root{--bg:#0B0E13;--surface:#141922;--raised:#1B2029;--ink:#EEF1F6;
 --muted:#9BA6B7;--faint:#6B7688;--rule:#262D39;--gold:#E3B341;--ok:#45D3A0;
 --ok-soft:#10291F;--warn:#E3B341;--warn-soft:#2A2314;--bad:#F0785F;
 --bad-soft:#2C1712;--f:"Sora",system-ui,sans-serif;
 --m:"IBM Plex Mono",ui-monospace,monospace}
@media (prefers-color-scheme:light){:root:not([data-theme="dark"]){
 --bg:#FAF8F3;--surface:#FFFFFF;--raised:#F3EFE6;--ink:#15181E;--muted:#5A6473;
 --faint:#8A94A3;--rule:#E3DED2;--gold:#96690B;--ok:#17795A;--ok-soft:#E4F4ED;
 --warn:#96690B;--warn-soft:#F7EFD9;--bad:#B14127;--bad-soft:#FAE9E4}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font-family:var(--f);
 font-size:16px;line-height:1.6;-webkit-font-smoothing:antialiased}
.wrap{max-width:880px;margin:0 auto;padding:48px 24px 80px;display:flex;
 flex-direction:column;gap:40px}
h1{margin:0;font-size:1.85rem;font-weight:600;letter-spacing:-0.02em;line-height:1.2}
h2{margin:0;font-size:1.2rem;font-weight:600;letter-spacing:-0.01em;
 display:flex;align-items:center;gap:10px}
p{margin:0}
a{color:inherit}
.head{display:flex;flex-direction:column;gap:10px;border-bottom:1px solid var(--rule);
 padding-bottom:26px}
.eyebrow{font-family:var(--m);font-size:0.7rem;letter-spacing:0.18em;
 text-transform:uppercase;color:var(--gold)}
.meta{font-family:var(--m);font-size:0.78rem;color:var(--faint)}
.back{font-family:var(--m);font-size:0.82rem}
.back a,.verify{color:var(--gold);text-decoration:none}
.verify:hover{text-decoration:underline}
section{display:flex;flex-direction:column;gap:14px}
.count{font-family:var(--m);font-size:0.8rem;background:var(--raised);
 border:1px solid var(--rule);border-radius:999px;padding:2px 10px;color:var(--muted)}
.queue{display:flex;flex-direction:column;gap:8px}
.item{display:flex;flex-direction:column;gap:6px;padding:14px 18px;
 background:var(--surface);border:1px solid var(--rule);border-left:3px solid var(--warn);
 border-radius:6px;text-decoration:none;transition:border-color .12s}
.item.bad{border-left-color:var(--bad)}
.item:hover{border-color:var(--gold)}
.item-top{display:flex;justify-content:space-between;align-items:center;gap:14px}
.amt{font-family:var(--f);font-size:1.15rem;font-weight:600;
 letter-spacing:-0.01em;font-variant-numeric:tabular-nums}
.tag{font-family:var(--m);font-size:0.68rem;letter-spacing:0.08em;
 text-transform:uppercase;border-radius:999px;padding:3px 10px;font-weight:600}
.tag.ok{background:var(--ok);color:var(--bg)}
.tag.warn{background:var(--warn);color:var(--bg)}
.tag.bad{background:var(--bad);color:var(--bg)}
.why{font-size:0.93rem;color:var(--muted)}
.bars{display:flex;gap:16px;font-family:var(--m);font-size:0.75rem;color:var(--faint)}
.empty{background:var(--ok-soft);border:1px solid var(--rule);border-radius:6px;
 padding:16px 18px;font-size:0.95rem}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px}
.tile,.stat{background:var(--surface);border:1px solid var(--rule);
 border-top:2px solid var(--faint);border-radius:6px;padding:16px;min-width:0;
 display:flex;flex-direction:column;gap:4px}
.tile.ok,.stat.ok{border-top-color:var(--ok)}
.tile.warn,.stat.warn{border-top-color:var(--warn)}
.tile.bad,.stat.bad{border-top-color:var(--bad)}
.tile .n,.stat .n{font-family:var(--m);font-size:1.8rem;font-weight:600;
 line-height:1;letter-spacing:-0.03em;font-variant-numeric:tabular-nums}
.tile.ok .n,.stat.ok .n{color:var(--ok)}
.tile.warn .n,.stat.warn .n{color:var(--warn)}
.tile.bad .n,.stat.bad .n{color:var(--bad)}
.tile .l,.stat .l{font-size:0.85rem;color:var(--muted)}
.strip{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:12px}
.caveat{font-size:0.9rem;color:var(--muted);background:var(--warn-soft);
 border:1px solid var(--rule);border-left:3px solid var(--warn);
 border-radius:6px;padding:14px 18px}
.caveat b{color:var(--ink)}
.callout{background:var(--bad-soft);border:1px solid var(--rule);
 border-left:3px solid var(--bad);border-radius:6px;padding:14px 18px;font-size:0.93rem}
.reason{font-size:1.02rem;border-left:3px solid var(--gold);padding-left:18px}
.controls{display:flex;flex-direction:column;gap:8px}
.control{background:var(--surface);border:1px solid var(--rule);border-radius:6px;
 padding:13px 16px;display:flex;flex-direction:column;gap:4px}
.control.bad{border-left:3px solid var(--bad)}
.control.warn{border-left:3px solid var(--warn)}
.control.dim{border-left:3px solid var(--faint)}
.c-top{display:flex;justify-content:space-between;gap:12px;align-items:center}
.cid{font-family:var(--m);font-size:0.82rem;color:var(--muted)}
.cstate{font-family:var(--m);font-size:0.68rem;letter-spacing:0.1em;
 text-transform:uppercase}
.cstate.ok{color:var(--ok)}.cstate.bad{color:var(--bad)}
.cstate.warn{color:var(--warn)}.cstate.dim{color:var(--faint)}
.ctitle{font-size:0.93rem;font-weight:500}
.cwhy{font-size:0.9rem;color:var(--muted)}
.ev{display:grid;grid-template-columns:120px 160px 1fr;gap:12px;
 font-family:var(--m);font-size:0.76rem;color:var(--faint);
 padding-top:6px;margin-top:4px;border-top:1px dashed var(--rule)}
.ev .eref{color:var(--muted)}
.unknowns{display:flex;flex-direction:column;gap:6px;font-family:var(--m);
 font-size:0.82rem;color:var(--muted)}
.scroll{overflow-x:auto;border:1px solid var(--rule);border-radius:6px;
 background:var(--surface)}
table{width:100%;border-collapse:collapse;font-size:0.9rem}
th,td{padding:11px 16px;text-align:left;border-bottom:1px solid var(--rule)}
thead th{font-family:var(--m);font-size:0.68rem;letter-spacing:0.12em;
 text-transform:uppercase;color:var(--faint);font-weight:500;background:var(--raised)}
tbody tr:last-child td{border-bottom:0}
td.ok{color:var(--ok);font-family:var(--m);font-size:0.84rem}
td.bad{color:var(--bad);font-family:var(--m);font-size:0.84rem}
footer{border-top:1px solid var(--rule);padding-top:20px;color:var(--faint);
 font-size:0.78rem;font-family:var(--m);overflow-wrap:anywhere}
.panel{background:var(--surface);border:1px solid var(--rule);border-radius:6px;
 padding:18px;display:flex;flex-direction:column;gap:14px}
.fields{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px}
label{display:flex;flex-direction:column;gap:6px;font-size:0.82rem;color:var(--muted)}
input,select{font-family:var(--m);font-size:0.86rem;background:var(--raised);
 color:var(--ink);border:1px solid var(--rule);border-radius:5px;padding:9px 11px}
button{font-family:var(--f);font-size:0.9rem;font-weight:600;border-radius:6px;
 padding:10px 18px;cursor:pointer;border:1px solid var(--gold);
 background:var(--gold);color:var(--bg);align-self:flex-start}
button.ghost{background:var(--raised);color:var(--ink);border-color:var(--rule);
 font-weight:500;width:100%;text-align:left}
button.ghost:hover{border-color:var(--gold)}
.attacks{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:10px}
.attack{display:flex;flex-direction:column;gap:6px;margin:0}
.adesc{font-size:0.8rem;color:var(--faint)}
.livelog{display:flex;flex-direction:column;gap:6px;margin-top:6px}
.livelog h3{margin:6px 0 2px;font-size:0.78rem;font-family:var(--m);
 letter-spacing:0.12em;text-transform:uppercase;color:var(--faint);font-weight:500}
.liverow{display:grid;grid-template-columns:auto 1fr auto auto;gap:12px;
 align-items:center;padding:9px 14px;background:var(--surface);
 border:1px solid var(--rule);border-radius:6px;text-decoration:none;
 font-family:var(--m);font-size:0.8rem}
.liverow:hover{border-color:var(--gold)}
.lamt,.lrisk{color:var(--muted)}
.remedies{display:flex;flex-direction:column;gap:8px}
.remedy{background:var(--surface);border:1px solid var(--rule);border-radius:6px;
 padding:13px 16px;display:flex;flex-direction:column;gap:5px}
.remedy.ok{border-left:3px solid var(--ok)}
.remedy.dim{border-left:3px solid var(--faint)}
.r-top{display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;
 font-family:var(--m);font-size:0.8rem;color:var(--muted)}
.rverdict b{color:var(--ink)}
.raction{font-size:0.92rem}
.overrides{display:flex;flex-direction:column;gap:8px}
.ov{display:flex;gap:12px;align-items:center;font-size:0.9rem}
.ovnote{font-size:0.88rem;color:var(--muted);padding-left:4px}
a:focus-visible,.item:focus-visible,button:focus-visible,input:focus-visible,
select:focus-visible{outline:2px solid var(--gold);outline-offset:2px}
@media(max-width:620px){.wrap{padding:32px 16px 60px;gap:30px}h1{font-size:1.45rem}
 .ev{grid-template-columns:1fr}}
@media(prefers-reduced-motion:reduce){*{transition:none!important}}
</style>"""
