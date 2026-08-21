"""
Session-level guard, paired with test_drift_anchor.py's `_RAN` list.

Why this lives here instead of an unconditional assert inside test_drift_anchor.py:
"did every drift case that ran actually complete" is only a meaningful question when
ALL FOUR cases were selected to run in this session. A selective run — a single
nodeid, `-k`, or pytest-xdist splitting the 4 parametrize ids across workers — sees
only a subset of `_RAN` in its own process and would otherwise go red for no reason
(SPEC-multiuser.md §9 question 3: a check that fires against a state where nothing is
wrong gets disabled before it ever catches a real regression). This hook only judges
`_RAN` against the full expected set when the full set was actually selected.
"""
import os
import sys


def pytest_sessionfinish(session, exitstatus):
    numprocesses = getattr(session.config.option, "numprocesses", None)
    if numprocesses:
        # SPEC §8.8: a check that can be silently skipped must print its own coverage,
        # not just go quiet. Under xdist, `_RAN` lives in worker subprocesses and never
        # reaches this controller-side hook — the case-level asserts (fresh/moved/stale)
        # still run in full under `-n`, only this second-order "did it actually report
        # back" guard is inactive.
        print(f"[conftest] drift _RAN guard inactive under xdist (-n {numprocesses})")
        return

    mod = sys.modules.get("test_drift_anchor")
    if mod is None:
        return  # test_drift_anchor.py was not collected at all this session

    selected_ids = {
        item.callspec.id
        for item in session.items
        if hasattr(item, "callspec")
        and os.path.basename(item.nodeid.split("::")[0]) == "test_drift_anchor.py"
        and item.nodeid.split("::")[1].startswith("test_drift_case")
    }
    expected_ids = {c.id for c in mod.CASES}
    if selected_ids != expected_ids:
        return  # not every drift case was selected this session — nothing to judge

    ran = set(mod._RAN)
    missing = expected_ids - ran
    if missing:
        print(
            f"\n[conftest] {len(missing)}/{len(expected_ids)} selected drift cases never "
            f"reported back to _RAN (crashed before the append, or were silently "
            f"skipped): {sorted(missing)}"
        )
        session.exitstatus = 1
