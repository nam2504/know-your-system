#!/usr/bin/env python3
"""
drift_consumer.py — WP-9's reader of `kb drift --json` for a downstream KB's CI.

Closes SPEC-multiuser.md §9 row "4.3 | an unknown status is treated as non-`fresh`":
this module is one of the two consumers that row names (the other is the plugin's
`locate_kb.sh`, WP-5). Split out of `kb-pr.yml`'s inline step (review round 1, B2) so
`tests/test_drift_consumer.py` can import and exercise it directly instead of the row
passing vacuously by never being called.

`classify()` is ALLOW-LIST, not deny-list — the point of the SPEC row. A ref counts as
"fresh" only when its status is one of NOT_DRIFT (§4.3: `fresh` itself, plus `moved` and
`unmapped`, the two statuses §4.3/§6 say are explicitly not drift). Any other string —
including one this module predates — is reported, never silently folded into an `else`
meaning "fine".
"""
from __future__ import annotations

NOT_DRIFT = {"fresh", "moved", "unmapped"}


def zero_evaluated(results):
    """True when `results` is non-empty and every ref in it is `unmapped` — the state
    `kb-pr.yml`'s runner is ALWAYS in (only the KB repo is checked out, `kb.local.yaml`
    is gitignored per §4.1). `unmapped ∈ NOT_DRIFT` is correct per §4.3 (a reader who
    hasn't cloned a repo must not fail somebody's build), but it means `classify()` folds
    every one of those refs into "not drift", and `report()` reads as "N refs, 0 not
    fresh" — a silent all-clear for a run that evaluated exactly zero refs (wave D review
    S2). This function names that degenerate case so a caller can say so out loud instead
    of reporting a clean sweep."""
    return bool(results) and all(r.get("status") == "unmapped" for r in results)


def classify(results):
    """`results`: the list `kb drift --json` prints. Returns the subset not treated as
    fresh. Must never raise on an unrecognised `status` value — that is the case under
    test."""
    return [r for r in results if r.get("status") not in NOT_DRIFT]


def report(results):
    """Human-readable lines for CI output. Pure function (no I/O) so a test can call it
    without a subprocess."""
    not_fresh = classify(results)
    lines = [
        f"drift-status consumer: {len(results)} refs read, "
        f"{len(not_fresh)} not treated as fresh"
    ]
    for r in not_fresh:
        lines.append(
            f"  NOT-FRESH  {r.get('id')}  status={r.get('status')!r}  <- {r.get('file')}"
        )
    return lines


def main(argv=None):
    """CLI entry: runs `kb drift --json` (SPEC §6 CLI surface — the dispatcher verb, not
    the internal `drift.py scan` argv), prints the report. Never exits non-zero on an
    actual drift *finding* — drift never gates `kb check` (§6); a KB's CI that wants that
    to block merge wraps the call in its own gate (`strict-drift` in kb-pr.yml).

    The only non-zero `kb drift --json` can return here (no `--strict` passed) is 2 —
    a setup error such as a missing `generated/entities.json` (§6.1). There is nothing to
    classify in that case, so this reports it and fails the step.

    S2 (wave D review): `zero_evaluated()` true (every ref came back `unmapped`, none
    actually checked — the state `kb-pr.yml`'s runner is ALWAYS in, since it never
    checks out the code repos a KB's refs point at, §4.1) does NOT fail the step. Doing
    so would make this step permanently red for every downstream caller using the
    workflow as documented, which is worse than the silence it would replace. Instead it
    prints a loud GitHub Actions `::warning::` annotation so "N refs, 0 not fresh" is
    never mistaken for a clean sweep — visible in the PR's checks UI, still exit 0,
    consistent with "drift never gates `kb check`" (§6)."""
    import json
    import subprocess
    import sys

    out = subprocess.run(["kb", "drift", "--json"], capture_output=True, text=True)
    if out.returncode != 0:
        sys.stdout.write(out.stdout)
        sys.stderr.write(out.stderr)
        print(
            f"drift-status consumer: `kb drift --json` exited {out.returncode} — "
            f"treating as unreadable, not silently ok",
            file=sys.stderr,
        )
        return 1

    results = json.loads(out.stdout)
    for line in report(results):
        print(line)

    if zero_evaluated(results):
        print(
            f"::warning::drift-status consumer: 0/{len(results)} refs were actually "
            f"evaluated — every ref is `unmapped` (no repo checked out on this runner, "
            f"§4.1). This is NOT a clean sweep; it means no code-drift check ran at all.",
            file=sys.stderr,
        )

    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
