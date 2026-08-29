"""Throughput, latency, and effectiveness at scale.

A month of traffic proves the controls work. It does not prove the platform
survives a year of one, and the numbers that matter operationally -- how long a
decision takes, how many per second -- only appear under volume.

Latency is measured per event, end to end: append, fold, run every applicable
control, decide, and write the chained record. That is the number a payment
workflow would actually wait on, so no part of the path is excluded to make it
look better. Percentiles rather than an average, because a mean hides the slow
tail and the slow tail is what times out.
"""

from __future__ import annotations

import statistics
import time
from dataclasses import dataclass, field
from typing import Any

from .engine import ControlFabric
from .measure import Measurement, measure
from .policy import Policy
from .scenarios import build
from .store import EventStore


@dataclass
class Benchmark:
    events: int = 0
    control_points: int = 0
    seconds: float = 0.0
    latencies_ms: list[float] = field(default_factory=list)
    effectiveness: Measurement | None = None
    chain_ok: bool = False

    @property
    def throughput(self) -> float:
        return self.events / self.seconds if self.seconds else 0.0

    def pct(self, p: float) -> float:
        if not self.latencies_ms:
            return 0.0
        ordered = sorted(self.latencies_ms)
        idx = min(len(ordered) - 1, int(p / 100 * len(ordered)))
        return ordered[idx]

    @property
    def median_ms(self) -> float:
        return statistics.median(self.latencies_ms) if self.latencies_ms else 0.0

    def to_json(self) -> dict[str, Any]:
        return {
            "events": self.events,
            "control_points": self.control_points,
            "seconds": round(self.seconds, 3),
            "throughput_per_sec": round(self.throughput, 1),
            "latency_ms": {
                "median": round(self.median_ms, 3),
                "p95": round(self.pct(95), 3),
                "p99": round(self.pct(99), 3),
                "max": round(max(self.latencies_ms), 3) if self.latencies_ms else 0,
            },
            "chain_ok": self.chain_ok,
            "effectiveness": self.effectiveness.to_json() if self.effectiveness else {},
        }


def run(weeks: int = 150, seed: int = 7, policy: Policy | None = None,
        db: str = ":memory:") -> Benchmark:
    """Generate a long run of traffic and push all of it through the fabric."""
    scenario = build(seed=seed, quiet_weeks=weeks)
    fabric = ControlFabric("org_demo", EventStore(db), policy)

    bench = Benchmark(events=len(scenario.events))
    processed = []

    started = time.perf_counter()
    for event in scenario.events:
        t0 = time.perf_counter()
        processed.append(fabric.process(event))
        bench.latencies_ms.append((time.perf_counter() - t0) * 1000)
    bench.seconds = time.perf_counter() - started

    bench.effectiveness = measure(processed, scenario)
    bench.control_points = bench.effectiveness.control_points
    bench.chain_ok = fabric.store.verify_decisions()[0]
    return bench


def render(b: Benchmark) -> str:
    m = b.effectiveness
    L: list[str] = []
    w = 66
    L.append("=" * w)
    L.append("BENCHMARK")
    L.append("=" * w)
    L.append("")
    L.append("  events processed       %d" % b.events)
    L.append("  control points         %d" % b.control_points)
    L.append("  wall clock             %.2f s" % b.seconds)
    L.append("  throughput             %.0f events/sec" % b.throughput)
    L.append("")
    L.append("  latency per event, end to end (append, fold, control, decide, record)")
    L.append("    median               %.2f ms" % b.median_ms)
    L.append("    p95                  %.2f ms" % b.pct(95))
    L.append("    p99                  %.2f ms" % b.pct(99))
    L.append("    slowest              %.2f ms"
             % (max(b.latencies_ms) if b.latencies_ms else 0))
    L.append("")
    L.append("  decision chain         %s" % ("intact" if b.chain_ok else "BROKEN"))

    if m:
        L.append("")
        L.append("-- effectiveness at this volume " + "-" * (w - 33))
        L.append("  precision              %.1f%%" % (m.precision * 100))
        L.append("  recall                 %.1f%%" % (m.recall * 100))
        L.append("  false positives        %d  (%.2f%% of ordinary traffic)"
                 % (len(m.false_positive), m.false_positive_rate * 100))
        L.append("  MISSED ATTACKS         %d" % len(m.false_negative))
    L.append("=" * w)
    return "\n".join(L)
