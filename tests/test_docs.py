"""Documentation that cannot go stale.

A control catalogue maintained by hand is wrong the first time somebody changes
a threshold and forgets. These pages are rendered from the registry, the policy
dataclass and the SQL schema, and this suite fails the build when the committed
files no longer match.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from controlai.controls import REGISTRY  # noqa: E402
from controlai.docs import PAGES, check  # noqa: E402
from controlai.lab import ATTACKS  # noqa: E402
from controlai.policy import DEFAULT  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def test_generated_docs_are_current() -> None:
    stale = check(ROOT)
    assert not stale, ("stale: %s — run: python -m controlai.cli docs"
                       % ", ".join(stale))


def test_every_page_exists() -> None:
    for name in PAGES:
        assert (ROOT / "docs" / name).exists(), name
    for name in ("README.md", "decisions.md", "demo.md", "security.md",
                 "roadmap.md"):
        assert (ROOT / "docs" / name).exists(), name


def test_every_control_is_documented() -> None:
    page = (ROOT / "docs" / "controls.md").read_text(encoding="utf-8")
    for control in REGISTRY:
        assert control.control_id in page, control.control_id
        assert control.title in page, control.title


def test_every_policy_field_is_explained() -> None:
    """A threshold nobody documented is a threshold nobody can safely change."""
    page = (ROOT / "docs" / "policy.md").read_text(encoding="utf-8")
    for field in DEFAULT.to_json():
        assert "`%s`" % field in page, field


def test_every_attack_names_the_control_it_targets() -> None:
    known = {c.control_id for c in REGISTRY}
    for attack in ATTACKS:
        assert attack.expects in known, attack.key


def test_the_honest_caveat_survives() -> None:
    """The 100% must never appear anywhere without its qualification."""
    for page in (ROOT / "README.md", ROOT / "ARCHITECTURE.md",
                 ROOT / "docs" / "demo.md"):
        text = page.read_text(encoding="utf-8")
        if "100%" in text or "100.0%" in text:
            assert "same author wrote the attacks" in text, page.name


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
