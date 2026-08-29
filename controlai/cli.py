"""Command line entry point.

    python -m controlai.cli demo         run a month of events and score it
    python -m controlai.cli exceptions   the queue a human still has to work
    python -m controlai.cli explain ID   one decision, with its evidence
    python -m controlai.cli verify       check the decision chain
    python -m controlai.cli policy       show the thresholds in force
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .decide import Verdict
from .engine import ControlFabric
from .events import rupees
from .measure import measure, render
from .policy import DEFAULT, Policy
from .scenarios import build
from .store import EventStore

BAR = "=" * 66


def _fabric(args: argparse.Namespace) -> ControlFabric:
    policy = Policy.load(args.policy) if args.policy else DEFAULT
    fabric = ControlFabric("org_demo", EventStore(args.db), policy)
    fabric.rebuild()
    return fabric


def cmd_demo(args: argparse.Namespace) -> int:
    scenario = build(seed=args.seed)
    fabric = _fabric(args)
    processed = fabric.process_many(scenario.events)

    s = fabric.summary()
    print(BAR)
    print("CONTROL FABRIC")
    print(BAR)
    print()
    print("  events ingested        %d" % s["events"])
    print("  decisions recorded     %d" % s["decisions"])
    for verdict in ("allow", "review", "block", "escalate"):
        if s["verdicts"].get(verdict):
            print("    %-18s %d" % (verdict, s["verdicts"][verdict]))
    print("  with open unknowns     %d" % s["with_unknowns"])
    print("  dead letters           %d" % s["dead_letters"])
    print("  policy                 %s" % s["policy_version"])
    print("  decision chain         %s" % s["chain"])
    print(BAR)
    print()
    print(render(measure(processed, scenario)))

    held = [p for p in processed if p.intercepted]
    if held:
        print()
        print("-- would have been held before execution " + "-" * 25)
        for p in held:
            print("  %-22s %-12s %s"
                  % (p.event.entity_id, rupees(p.event.amount_minor),
                     p.decision.verdict.value))
    return 0


def cmd_exceptions(args: argparse.Namespace) -> int:
    fabric = _fabric(args)
    if fabric.store.count("org_demo") == 0:
        fabric.process_many(build(seed=args.seed).events)

    rows = fabric.exceptions()
    print(BAR)
    print("WAITING ON A DECISION  (%d)" % len(rows))
    print(BAR)
    for row in rows:
        body = row["body"]
        print()
        print("  %s   risk %d/100   confidence %.0f%%   %s"
              % (row["event_id"][:12], row["risk"], row["confidence"] * 100,
                 row["verdict"].upper()))
        print("    %s" % body["reason"])
        for unknown in body.get("unknowns", []):
            print("    not checked: %s" % unknown)
    print()
    print(BAR)
    return 0


def cmd_explain(args: argparse.Namespace) -> int:
    fabric = _fabric(args)
    if fabric.store.count("org_demo") == 0:
        fabric.process_many(build(seed=args.seed).events)

    match = [d for d in fabric.store.decisions()
             if d["event_id"].startswith(args.event_id)]
    if not match:
        print("no decision recorded for %s" % args.event_id)
        return 1

    row = match[0]
    body = row["body"]
    print(BAR)
    print("DECISION  %s" % row["event_id"])
    print(BAR)
    print()
    print("  verdict      %s" % body["verdict"].upper())
    print("  risk         %d of 100" % body["risk"])
    print("  confidence   %.0f%%" % (body["confidence"] * 100))
    print("  policy       %s" % body["policy_version"])
    print("  because      %s" % body["reason"])
    print()
    print("-- controls executed " + "-" * 45)
    for c in body["controls"]:
        mark = {"pass": "ok  ", "fail": "FAIL", "warn": "warn",
                "insufficient_data": "????"}[c["outcome"]]
        print("  %s %-9s %s" % (mark, c["control_id"], c["explanation"]))
        for e in c["evidence"]:
            print("           %-16s %-22s %s"
                  % (e["kind"], e["reference"], e["detail"]))
    print()
    print("  chain  prev %s" % (row["prev_hash"][:16] or "-"))
    print("         this %s" % row["hash"][:16])
    print(BAR)
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    fabric = _fabric(args)
    ok, message = fabric.store.verify_decisions()
    print(("OK   " if ok else "FAIL ") + message)
    return 0 if ok else 1


def cmd_serve(args: argparse.Namespace) -> int:
    from .web import serve
    policy = Policy.load(args.policy) if args.policy else DEFAULT
    serve(port=args.port, seed=args.seed, policy=policy,
          open_browser=not args.no_open)
    return 0


def cmd_policy(args: argparse.Namespace) -> int:
    policy = Policy.load(args.policy) if args.policy else DEFAULT
    if args.write:
        print("wrote %s" % policy.save(args.write))
        return 0
    print(json.dumps(policy.to_json(), indent=2, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    p = argparse.ArgumentParser(prog="controlai")
    p.add_argument("--db", default=":memory:", help="event log location")
    p.add_argument("--policy", default="", help="path to a policy JSON file")
    p.add_argument("--seed", type=int, default=7)
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("demo", help="run a month of events and score it"
                   ).set_defaults(func=cmd_demo)
    sub.add_parser("exceptions", help="what a human still has to look at"
                   ).set_defaults(func=cmd_exceptions)
    sub.add_parser("verify", help="check the decision chain"
                   ).set_defaults(func=cmd_verify)

    x = sub.add_parser("explain", help="one decision, with its evidence")
    x.add_argument("event_id")
    x.set_defaults(func=cmd_explain)

    sv = sub.add_parser("serve", help="open the control cockpit in a browser")
    sv.add_argument("--port", type=int, default=8770)
    sv.add_argument("--no-open", action="store_true")
    sv.set_defaults(func=cmd_serve)

    pol = sub.add_parser("policy", help="show or write the thresholds")
    pol.add_argument("--write", default="", help="save the defaults to a file")
    pol.set_defaults(func=cmd_policy)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
