"""
Structural validation self-test (base-owned, ships in `pytest`, needs no corpus).

Ports section "3./4a" of the old run.sh into pytest. Two fixtures matter here, not one:
  - tests/examples/minimal        MUST pass  (proves the validator can still say "ok")
  - tests/examples/broken/structural  MUST fail, and each expected jsonschema validator
    keyword must actually fire (proves rejection isn't accidental / doesn't come from a
    validator that rejects everything)
"""
import glob
import json
import os

from knowsys.validate_structural import load_store, collect

HERE = os.path.dirname(os.path.abspath(__file__))
EXAMPLES = os.path.join(HERE, "examples")

# Pinned independently of the glob below — a count that shrinks or grows with the
# directory it is checking can never catch a fixture silently deleted or defanged
# (SPEC §9's "before := after" trap). Adding/removing a fixture must edit this number;
# that is the point, not friction.
EXPECTED_MINIMAL_FIXTURES = 2
EXPECTED_STRUCTURAL_FIXTURES = 5
EXPECTED_STRUCTURAL_MODEL_FIXTURES = 2


def shipped_storage_schema():
    """The storage schema AS SHIPPED, read from the package data — never from a store that
    load_store() has already parameterised. S1 fix: the previous version asserted on the
    post-injection store, so exporting KB_ROOT=<a KB declaring clustered kinds> turned this
    self-test red while nothing was wrong (SPEC §9 question 3)."""
    from importlib import resources
    return json.loads((resources.files("knowsys") / "schema" / "storage.schema.json").read_text())


def test_minimal_fixture_is_accepted():
    """Positive case: proves the validator knows how to say 'ok', not just 'no'."""
    store = load_store(clustered_kinds=[])
    target = os.path.join(EXAMPLES, "minimal")
    n_on_disk = len(glob.glob(os.path.join(target, "*.yaml")))
    assert n_on_disk == EXPECTED_MINIMAL_FIXTURES, (
        f"expected {EXPECTED_MINIMAL_FIXTURES} fixtures on disk, found {n_on_disk} — "
        "a fixture was added/removed without updating this constant"
    )

    records, all_ok = collect(target, store)
    assert all_ok, f"tests/examples/minimal should validate cleanly, got: {records}"
    oks = [r for r in records if r["validator"] == "ok"]
    assert len(oks) == EXPECTED_MINIMAL_FIXTURES, (
        f"expected all {EXPECTED_MINIMAL_FIXTURES} minimal entities accepted, got {len(oks)}: {records}"
    )


def test_broken_structural_is_rejected_with_expected_validators():
    """Negative case: EVERY fixture file must be individually rejected (not just the
    directory as a whole — a dir-wide `not all_ok` check goes green as long as ONE file
    still fails, so a fixture quietly repaired back to valid would not be caught), and
    each expected jsonschema validator keyword must fire at least once — `not` in
    particular only fires while the storage cluster if/then/else conditional branch is
    preserved, not flattened."""
    store = load_store(clustered_kinds=[])
    target = os.path.join(EXAMPLES, "broken", "structural")
    on_disk = sorted(os.path.basename(p) for p in glob.glob(os.path.join(target, "*.yaml")))
    assert len(on_disk) == EXPECTED_STRUCTURAL_FIXTURES, (
        f"expected {EXPECTED_STRUCTURAL_FIXTURES} fixtures on disk, found {len(on_disk)}: {on_disk} — "
        "a fixture was added/removed without updating this constant"
    )

    records, all_ok = collect(target, store)
    assert not all_ok, "broken/structural fixtures must be rejected"

    by_file = {}
    for r in records:
        by_file.setdefault(r["file"], []).append(r)

    assert set(by_file) == set(on_disk), (
        f"collect() did not process every fixture on disk: on_disk={on_disk} seen={sorted(by_file)}"
    )
    unrejected = [
        fname for fname, recs in by_file.items()
        if all(r["validator"] == "ok" for r in recs)
    ]
    assert not unrejected, f"these fixtures should each fail but didn't: {unrejected}"

    fired = {r["validator"] for r in records}
    expected = {"pattern", "schema", "required", "additionalProperties", "not"}
    missing = expected - fired
    assert not missing, f"expected validators {expected} to fire, missing {missing} (fired={fired})"


def test_storage_conditional_is_parameterised_by_model():
    """SPEC §5.4: `model.storage_clustered_kinds` selects WHICH kinds must carry a
    `cluster`; the rule itself stays in the base.

    Three assertions, because two of them alone prove nothing:
      - a clustered kind WITH its cluster is accepted (the rule is not "reject every
        storage" — SPEC §9 question 3, the false-red trap);
      - a clustered kind WITHOUT a cluster fires `required` (the `then` branch);
      - an unlisted kind carrying a cluster fires `not` (the `else` branch).
    The paired absent-parameter case lives in broken/structural/ and is checked above.
    """
    store = load_store(clustered_kinds=["relational"])

    ok_records, all_ok = collect(os.path.join(EXAMPLES, "model-clustered"), store)
    assert all_ok, f"a clustered kind naming its cluster must be accepted, got: {ok_records}"

    target = os.path.join(EXAMPLES, "broken", "structural-model")
    on_disk = sorted(os.path.basename(p) for p in glob.glob(os.path.join(target, "*.yaml")))
    assert len(on_disk) == EXPECTED_STRUCTURAL_MODEL_FIXTURES, (
        f"expected {EXPECTED_STRUCTURAL_MODEL_FIXTURES} fixtures on disk, found {on_disk}"
    )

    records, all_ok = collect(target, store)
    assert not all_ok, "broken/structural-model fixtures must be rejected"
    by_file = {}
    for r in records:
        by_file.setdefault(r["file"], []).append(r)
    assert set(by_file) == set(on_disk)
    unrejected = [f for f, recs in by_file.items() if all(r["validator"] == "ok" for r in recs)]
    assert not unrejected, f"these fixtures should each fail but didn't: {unrejected}"
    assert {"required", "not"} <= {r["validator"] for r in records}, (
        f"both branches of the parameterised conditional must fire, got "
        f"{sorted({r['validator'] for r in records})}"
    )


def test_absent_model_forbids_cluster_on_every_storage():
    """SPEC §5.4, fail CLOSED: with no `model.storage_clustered_kinds`, the shipped enum
    is empty, so a storage carrying a `cluster` is rejected — the parameter's absence must
    not be read as "skip the conditional", which would accept every document."""
    assert shipped_storage_schema()["definitions"]["clusteredKinds"]["enum"] == [], (
        "storage.schema.json must ship with an EMPTY clusteredKinds enum"
    )
    store = load_store(clustered_kinds=[])
    records, all_ok = collect(
        os.path.join(EXAMPLES, "broken", "structural"), store
    )
    assert not all_ok
    hit = [r for r in records
           if r["file"] == "storage-cluster-not-declared.yaml" and r["validator"] == "not"]
    assert hit, f"expected a `not` rejection for the undeclared cluster, got: {records}"
