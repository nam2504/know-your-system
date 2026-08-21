## 8. Rules that outlive this refactor

1. **The base never contains real corpus content.** Not entities, not eval questions, not
   provenance, not a real cluster name. The synthetic `examples/demo-kb/` is the single deliberate
   exception, and it must describe an invented system. The old `sync-from-kb.sh` copied *from* the
   private KB into the harness and is deleted at WP-11; the flow is one-way, base → KB.
2. **No absolute path outside `kb.local.yaml`.**
3. **No module resolves the KB from `__file__`.**
4. **A build never writes provenance, and never rewrites entity content.**
5. **Loosening a check requires a fixture proving the check still bites.** Every validator that was
   an enum and became a vocabulary lookup keeps a negative fixture; otherwise "generalised" and
   "disabled" are indistinguishable from outside.
6. **Every check states its missing-input behaviour, and it is fail-closed unless the spec argues
   otherwise in prose.** This list is exhaustive and normative; a check that fails open without
   appearing here is a bug. The deliberate exceptions are **lettered**, each argued where it is
   defined, and referred to by letter elsewhere — §4.6 contributes two, so ordinal counting was
   ambiguous:
   - **(a)** §5.2 — a vocabulary dimension absent from `kb.yaml` is unconstrained.
   - **(b)** §4.6 — `spec_baseline` absent ⇒ the spec-drift check is skipped.
   - **(c)** §4.6 — `eval:` absent ⇒ `kb eval` is skipped.
   - **(d)** §4.3 — `unmapped` never fails a build.
   - **(e)** §4.5 — an unreachable remote falls back to `unmapped` rather than erroring.
   - **(f)** §4.3 step 4a — a provenance row without `repository` cannot be checked against its ref,
     so step 4 declines to fire rather than reporting `mismatched` corpus-wide.
7. **Writes are atomic**: `kb build` and `kb freeze` write to a temp file and rename. A crash
   mid-write must not leave a half-parsed `generated/` or a truncated provenance shard behind.
8. **A check that can silently cover nothing must print its coverage.** §3.3 does this for the
   migration; §6 requires the same of `kb drift` and `kb check`. This applies to **every** exception
   in rule 6 without exception, because all six hinge on an input the operator may not know is
   missing, and the only defence that survives contact with a real machine is a visible number: (a)
   prints `N/9 dimensions constrained`, (b) and (c) print `skipped` and why, (d) and (f) print counts,
   (e) prints the rev it reached or that it could not. Coverage is a number, not a silence — a check
   that skipped everything and a check that passed everything are indistinguishable from the outside
   otherwise, and the operator will read the second.

---

