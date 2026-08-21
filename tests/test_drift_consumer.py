"""
tests/test_drift_consumer.py — SPEC §9 row "4.3 | an unknown status is treated as
non-`fresh`" (review round 1, B2). That row requires the test to assert the number of
consumers exercised is > 0, "failing if the list is empty" — a loop over nothing must not
read as green. `.github/scripts/drift_consumer.py` is WP-9's named consumer (the other,
`locate_kb.sh`, belongs to WP-5).

New file — does not touch `tests/test_drift_status.py` or `tests/test_provenance_freeze.py`
(WP-7's).
"""
import importlib.util
import pathlib

import yaml

_REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
_CONSUMER_PATH = _REPO_ROOT / ".github" / "scripts" / "drift_consumer.py"
_WORKFLOW_PATH = _REPO_ROOT / ".github" / "workflows" / "kb-pr.yml"

_spec = importlib.util.spec_from_file_location("drift_consumer", _CONSUMER_PATH)
drift_consumer = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(drift_consumer)

# The consumer list this row requires be non-empty. A test that iterated an empty list
# here would still show green — assert the count itself, per the SPEC row's own wording,
# so an accidentally-emptied list fails loudly instead of passing vacuously.
CONSUMERS = [drift_consumer.classify]


def test_at_least_one_consumer_is_exercised():
    assert len(CONSUMERS) > 0


def test_invented_status_is_treated_as_not_fresh():
    # "fed an invented status, surfaces the ref as not-fresh, does not crash" — the exact
    # wording of the SPEC row. `quantum-drift` is not one of §4.3's seven statuses.
    results = [
        {"id": "service.a", "status": "fresh", "file": "a.py"},
        {"id": "service.b", "status": "moved", "file": "b.py"},
        {"id": "service.c", "status": "unmapped", "file": "c.py"},
        {"id": "service.d", "status": "quantum-drift", "file": "d.py"},
    ]
    for classify in CONSUMERS:
        not_fresh = classify(results)  # must not raise
        ids = {r["id"] for r in not_fresh}
        assert ids == {"service.d"}, ids


def test_known_statuses_round_trip():
    # Pins the allow-list against silent drift: fresh/moved/unmapped stay out; the other
    # four of §4.3's closed set of seven (stale, orphaned, unknown, mismatched) are always
    # surfaced, even on a corpus that has not produced all of them yet.
    all_seven = ["fresh", "moved", "stale", "orphaned", "unmapped", "unknown", "mismatched"]
    results = [{"id": s, "status": s, "file": "x"} for s in all_seven]
    for classify in CONSUMERS:
        not_fresh = {r["id"] for r in classify(results)}
        assert not_fresh == {"stale", "orphaned", "unknown", "mismatched"}


def test_kb_pr_workflow_still_calls_the_consumer():
    # S7 (review round 2): the classifier being correct proves nothing about `kb-pr.yml`
    # if the step calling it can be deleted without any test noticing. Someone removing
    # the `drift-status consumer` step (script untouched) must fail CI, not just leave
    # §9 row 4.3 unwired in production while every other test stays green.
    with open(_WORKFLOW_PATH) as f:
        doc = yaml.safe_load(f)

    steps = doc["jobs"]["kb-check"]["steps"]
    calls = [
        s for s in steps
        if "drift_consumer.py" in (s.get("run") or "")
    ]
    assert len(calls) > 0, (
        "no step in kb-pr.yml's kb-check job runs drift_consumer.py — "
        "SPEC §9 row 4.3 is unwired even though the classifier itself still passes"
    )
