## 10. Revision log

**2026-08-17 — file split, non-normative.** Revision 5 was split from a single 1471-line
`docs/SPEC-multiuser.md` into one file per top-level section under `docs/spec/`, with the old path
kept as a routing index. **No normative text changed**: the section files concatenated after the
preamble reproduce the revision-5 file byte for byte (108216 bytes in, 108216 out). Section numbers
did not move, so every `SPEC-multiuser.md §N` citation in code comments and CI remains correct.
This is not a revision bump — the contract is unchanged. Motivation: every builder and reviewer was
loading ~30k tokens of spec regardless of which section its work package cited.

**Revision 5 (2026-08-16)** — fourth design review:

- **B1** §4.3 step 4 now decides "different file" on the **resolved path** (sub-steps 4a–4c), not on
  the `file` string. Revision 4's string comparison would have reported the row untrustworthy for
  **every** frozen ref the instant WP-6 rewrote `code.file` from workspace-relative to repo-relative —
  a correct migration failing corpus-wide, which §3.3 would then report as a migration failure. The
  path comparison is invariant under a change of spelling, which is all WP-6 is. Two consequences:
  §4.2 now requires the WP-7 provenance migration to rewrite `row.file` into the same repo-relative
  spelling and add `repository` (spelling-only; `captured_at`, hashes and every `anchor_*` byte-
  identical), and step 4a defines the window before that as **not evaluable** — a legacy row without
  `repository` does not fire step 4, and the count of such refs is printed (new §8.6 exception (f),
  covered by rule §8.8).
- **B2** §3.3 splits the migration check into **`capture` (pre-rewrite) and `verify` (post-rewrite)**.
  The before side is captured by the pre-WP-6 code, where `workspace_root` still exists, and `verify`
  **never computes one** — closing the fail-open an implementation would otherwise reach for
  (`before := after`). The baseline records corpus commit and ref count; a missing, unparseable or
  mismatched baseline is exit **2**. A ref that is absent before but present after now means "this
  machine does not have the legacy layout" → exit 2, not a failure, which is what protected a correct
  migration on CI or on any machine mapping repos elsewhere. `realpath` is pinned to **non-strict**
  with existence as a separate boolean, so an orphaned ref is reported rather than raising.
- **B3** §5.4 replaces "keeps resolving the older base" — a mechanism that does not exist, since `kb`
  is one installation and `knowsys:` is a self-check — with what the pin actually buys: an un-bumped
  KB **refuses to run** against a newer base, exit 2 naming the pin, the running version and the fix,
  instead of validating the corpus against a schema it never declared. Fail loud, not fail open. Adds
  who sequences the upgrade when a machine has one installation, and names per-project virtualenvs as
  the only way two pins coexist.
- **S1** rule §8.8 extended from the two coverage cases to **all six** §8.6 exceptions; §6 defines the
  coverage block `kb drift`/`kb check` print, including `vocabulary: N/9 dimensions constrained`,
  `eval: skipped` and `spec drift: skipped`. §4.6 states that skipped is not silent.
- **S2** §4.3: `--remote` is explicitly **not** a branch of the procedure — it changes only where
  content comes from in steps 2/5/8, creates no status, and its results never enter a §3.3 tuple.
- **S3** §4.3 step 5 recomputes the whole-file hash in **`row.hash_kind`**. Comparing a fresh `sha256`
  against a frozen `git-blob` never matches, which reported `stale` for unchanged files whenever a
  repo was mapped to a plain directory (legal per §1.2). If the kind is unavailable, step 5 is skipped
  and said so, never silently substituted.
- **S4** new status **`mismatched`** for a ref whose row describes another file, replacing revision 4's
  overloaded `unknown`. The two demand opposite actions — freeze vs investigate a key collision — and
  §6.2 now counts them on separate lines. Aggregation order becomes
  `orphaned > stale > mismatched > moved > unknown > unmapped > fresh`.
- **S5** §6 tabulates the **two different `--strict` flags** (`kb doctor` promotes corpus warnings;
  `kb drift` promotes drift statuses) and states that neither implies the other. The "who `--strict`
  is for" paragraph moved from §6.2 to §6, next to `kb drift --strict`, which is what it was about.
- **S6** §1.1: an unknown key directly under `vocabulary:` stays an error but its message must name
  the `knowsys:` pin — since dimensions are additive, "you typo'd" is usually the wrong diagnosis and
  "your base is older than this KB" is the right one.
- **S7** §3.3 tiers by whether a row can be **trusted**, not by whether it exists: a `mismatched` ref
  is Tier 2, so its tuple carries no fields from the row step 4 just refused to believe.
- **S8** §9 gains rows for all three: how the before side is produced (B2), that step 4 does **not**
  fire after the WP-6 rewrite (B1), and that an un-bumped pin yields exit 2 with **zero** corpus
  findings (B3).
- **N1** §8.6's exceptions are lettered (a)–(f) and referenced by letter. **N2** §4.3 step 9's
  tie-break is "lowest matching line number", deterministic because it is stable as a file grows at
  the end — no longer called arbitrary. **N3** §3.3 says "the only *invariant*", not "the only test".
  **N4** `anchor_preview` = first **non-blank** line, 100 **code points**. **N5** §6: `kb freeze` on an
  unmapped repo exits 2 rather than fabricating a row. **N6** §2.3 fixes the fan-out `--json` shape as
  a flat array with a `kb` field present even for a single KB.
- §9 gains a **third question** — *in which state does this check fail while nothing is wrong?* — the
  question B1 was found by.

*Amended within revision 5, after review of the above. No new revision number: the amendments repair
holes the revision-5 fixes opened, and shipping them as rev 5 keeps one story per change. Bullets B1,
B2, S1, S3 and S4 above are amended as follows; the rest stand as written.*

- **B1 amended** — §4.2 step (3) said the WP-7 migration takes the new slug and `file` "from the corpus
  ref the key names". That **defines** `row.file` as `code.file`, so step 4c compares a value with
  itself and `mismatched` becomes unreachable for every row that existed before WP-7 — the entire
  population step 4 was added to protect. A key that rebound years ago (a step inserted into a flow)
  would have had its row rewritten to agree with the new ref, hashed at step 5, and reported `fresh`:
  the migration laundering a false attestation. Step (3) now derives both slug and `file` **from the
  old `row.file` alone** — the same workspace-relative → repo-relative transform WP-6 applies to
  `code.file` — and an untransformable row is kept, reported, and left for step 4a rather than guessed
  at. §9 gains the fixture the previous rows could not fail: row on file A, ref on file B, migrate →
  still `mismatched`.
- **B2 amended** (three separate holes in the capture/verify split):
  - *Dirty worktree.* A `capture` run after a trial rewrite records the **after** values as the before
    side; commit and ref count are unchanged, so `verify` compared the after side with itself and
    printed 100% coverage. `capture` now exits 2 on a non-empty `git status --porcelain` and records
    `tree_clean: true`; `verify` exits 2 without that flag.
  - *Enumeration.* §3.3 said "every ref, frozen or not" while `capture` runs beside pre-WP-6 tooling
    that keys one ref per entity and knows nothing of nested refs. Reusing that sweep would have
    dropped every nested ref from the baseline, the comparison **and the denominator** at once —
    coverage green because it shrank on both sides. §3.3 now states the enumeration rule normatively
    (top-level `code:` plus every pointer-nested `code:`, keyed as §4.2 keys a row) and requires both
    commands to use it; a baseline missing an enumerated ref is exit 2.
  - *Workflow.* `verify` requires the rewrite to be **committed** — a consequence of the parent-commit
    freshness rule that was previously left for someone to hit as a bug. Now stated.
- **S1 amended** — `status` is **removed from the §3.3 tuple** and from the baseline. It was never
  load-bearing (the spec already called it a proxy for `resolved_path`), and under the two-command
  split its two sides would have been produced by two different implementations — the pre-WP-6 status
  code and §4.3's ten branches, first written *at* WP-6 by the same agent. The invariant now compares
  paths and frozen bytes only: facts, not verdicts.
- **S3 amended** — revision 5's "hash kind unavailable" branch rested on a false premise. `git-blob`
  is `sha1("blob <len>\0" + bytes)`, computable from bytes alone in any plain directory; only `commit`
  needs a repository. The branch was not merely dead, it was harmful: §9 pinned it with a fixture, so
  implementations would have skipped step 5 for every ref frozen in git and read from a plain
  directory, leaving file-granularity refs permanently `stale` for files nobody touched. The only
  genuine skip is a file whose bytes cannot be **read**, and the §9 row now asserts the opposite of
  what it did: same bytes, `git-blob` row, non-git directory → `fresh`.
- **S4 amended** — §4.3 now gives the status set a consumer contract: it is closed and owned by the
  base, additions are additive (no `apiVersion` bump — §1.4 scopes that to the config contract, and
  `mismatched` arrived exactly this way), and every consumer must treat an unrecognised status as
  **non-`fresh`** rather than letting it fall into an `else` that means "fine". Without this, adding a
  seventh status silently breaks WP-3's fixtures, WP-5's plugin and any CI grepping statuses.
- **N1** §3.3's precondition names `verify` (and `capture`, which resolves files to record `exists`)
  instead of "the check", and §9's row names the command. **N2** step 4b covers a row carrying
  `repository` but no `file`: `mismatched`, fail-closed, with the asymmetry against 4a argued.
  **N3** the §9 row for a `mismatched` Tier-2 ref is marked **synthetic**, since 4a declines for every
  legacy row during the WP-6 window and WP-6 should not hunt for the state in the real corpus.

*Amended a second time, still within revision 5. Three of the seven items below were introduced by the
amendments above — a gate added to close one hole opened a smaller one — which is the expected shape
of this kind of repair and is recorded rather than smoothed over. Bullets B2, S2 and S4 of the first
amendment are amended again; §4.2's step (3) and §9's consumer row are tightened.*

- **S2 amended again** (this is the third pass at "which machine may run this", and the previous two
  each closed a different half). The repo-map gate compares the map between `capture` and `verify`,
  which catches two *machines* but not one. The before side never resolves through the map at all — it
  resolves through `workspace_root` — so on a single machine the map is trivially identical while the
  two roots may still be different directories: repo mapped to `/opt/src/api`, `<workspace_root>/api`
  also present as an old clone or a stray symlink. Both sides exist, the exists-table reads "compared
  normally", and **every ref fails a correct migration**. §3.3 now states two gates instead of one
  paragraph: **gate 1** (`capture`) requires
  `realpath(join(workspace_root, checkout_dir(slug))) == realpath(resolve_repo_path(slug))` for every
  slug and exits 2 otherwise; **gate 2** (`verify`) is the existing map-comparison. The old sentence
  "this is enforced, not assumed" is now true.
- **S1 (introduced by the first amendment)** — step (3)'s transform leaned on "the checkout
  directory", which nothing declares: §1.2/§1.3 declare `slug → absolute path` only. §4.2 now derives
  the table normatively as `basename(realpath(resolve_repo_path(slug))) → slug`, and §3.3's gate 1
  uses the same `checkout_dir`. A segment matching **two** slugs (`~/work/api`, `~/archive/api`) is
  ambiguous and joins the untransformable case — reported, kept, never guessed — because guessing the
  repo is the same false attestation the section exists to prevent.
- **S3 (introduced by the first amendment)** — the clean-tree gate was written as a bare
  `git status --porcelain`, which is non-empty for any untracked file: the baseline the operator just
  wrote into the KB, a scratch file, debug output. It would fire when nothing is wrong, and the
  documented escape from such a gate is an `--allow-dirty` flag that reopens B2 entirely. Scope pinned
  to **tracked modifications under `entities/` and `provenance*`**, with a §9 row asserting an
  untracked file does **not** trip it.
- **S4 (introduced by the first amendment)** — removing `status` from the §3.3 tuple left three sites
  in §4.3 still arguing "§3.3 compares statuses" / "§3.3 would report that disagreement as a migration
  failure". All three were false, and worse, they would lead an agent reading §4.3 first to put
  `status` back into the baseline. The determinism requirement is unchanged but now rests on its own
  reason: `kb drift` output must be comparable across implementations and machines, or it cannot be
  cited or gated on. §3.3's non-dependence is stated explicitly at the head of the procedure.
- **S5** — §9's "unknown status is non-`fresh`" row named no consumer and would have looped over an
  empty set on any day WP-5 and WP-9 had not landed — green, verifying nothing. It now names
  `locate_kb.sh` and the CI `--json` reader and **asserts the consumer count is > 0**.
- **N2** the identical-content §9 row drops its "not on `status`" contrast, meaningless now, and says
  why content cannot catch that case. **N3** the nested-enumeration fixture uses two different pointer
  parents (`/steps/1` and `/panels/0`), matching the rule's scope instead of pinning one container.

*Amended a third and final time, still within revision 5 — one item, closing the gap the second
amendment left behind.*

- **S6** — gate 1 and §4.2's table both derived the legacy directory name as
  `basename(realpath(resolve_repo_path(S)))`, which asks the *current* repo map where the *historical*
  directory name was. Three states reach that gate: a checkout renamed since the refs were written, a
  repo cloned twice, and a legacy location that is a **symlink** to a checkout under a different name.
  The first two must refuse — the before side genuinely cannot be reconstructed — but the third
  verifies perfectly (`realpath` collapses both sides onto one directory) and was being refused on a
  name mismatch alone. That case is not exotic: §3.3 requires the machine to hold both the legacy
  layout and the repo map at once, and a symlink at the old spot is the ordinary way to arrange that
  after moving a disk around. A gate that refuses a provably correct setup is precisely what produces
  the escape flag this section keeps designing out. Both sites now use one definition, **observed from
  the corpus** rather than derived from the map: `seg(S)` is the set of first path segments of
  `code.file` across the refs naming `S`, gate 1 requires `|seg(S)| == 1` and
  `realpath(join(workspace_root, seg(S))) == realpath(resolve_repo_path(S))`, and `basename`
  disappears from the spec. This also removes a two-source-for-one-fact split: the table and the rows
  it transforms now both come from the corpus. `|seg(S)| != 1` joins the untransformable cases.
  §9's gate-1 row becomes three fixtures, including a **symlinked legacy root that passes**, and §4.2
  gains a row that only an implementation reading `seg` from the corpus can satisfy.
- **N2** an error-message string in §3.3 was split across a line break mid-sentence; rejoined.

**Revision 4 (2026-08-15)** — third design review:

- **B1** §3.3 puts the **resolved realpath** in the tuple, for both tiers. The previous tuple's
  hashes were equal by construction (§4.2 forbids touching provenance) and its `status` was only a
  content proxy — a rewrite onto a different file with identical documented lines passed. The spec
  now says which element checks identity and which are regression detectors, instead of implying
  three layers of protection where there was one. Tier 2 is no longer weaker in identity.
- **B2** §4.3 specifies the **status decision procedure** as an ordered list of ten branches,
  including the whole-file short-circuit, first-match-wins for a repeated anchor, and the legacy
  anchorless row. Only the *meaning* of each status was normative before, while §3.3 compares
  statuses across two runs and therefore needs the procedure itself to be deterministic.
- **B3** §5.4 drops "in the same change" — the schema and the declaration live in different
  repositories, so no such change exists — and specifies release ordering through the `knowsys:` pin
  instead. §1.4 now states that `apiVersion` scopes the config contract only.
- **S1** rule §8.6's exception list gains `unmapped` (§4.3) and unreachable-remote (§4.5) and is
  declared exhaustive; new rule §8.8 generalises coverage reporting, and §6 requires
  `mapped/total refs` from `kb drift` and `kb check`, not just from the migration.
- **S2** §4.3 step 4: a row whose `file`/`repository` disagrees with the ref is `unknown`, not
  `fresh`. §4.2 states why — the JSON-pointer half of a key is positional, and an insert rebinds
  later rows.
- **S3** granularity is derived from the **ref**, never from which fields a row carries; an
  anchorless legacy row is a separate branch demanding re-capture.
- **S4** §9 gains rows for `captured_at` preservation, coverage output, `verified_by` never an
  email, `KB_VERIFIED_BY=anonymous`, `apiVersion: 0`, nested `.kb-root`, the status golden set, and
  the identical-content rewrite.
- **S5** §6.2 states who `--strict` is for, that it is corpus-wide red immediately after WP-7 by
  design, and that it must not be "fixed" by the bulk freeze §4.4 forbids.
- **S6** drift never gates `kb check`; the old `scan --strict` behaviour survives as
  `kb drift --strict` as an opt-in CI step.
- **S7** §1.1: `vocabulary:` is a closed key set — the KB owns the values, the base owns the
  dimensions.
- **S8** §6.2: the `default_rev` branch check is an explicit **offline heuristic** with a stated
  blind spot, not a remote lookup.
- **N1** §9 asserts `anchor_span == 27` exactly. **N2** name uniqueness scoped to one `.kb-root`
  everywhere. **N3** `anchor_preview` = first line of the range, 100 chars. **N4** §1.1 permits
  `../` in `spec_baseline.path` and says why `code.file` differs. **N5** `kb freeze` with no
  argument exits **2**. **N6** §7 names WP-7 as the owner of `kb freeze`.

**Revision 3 (2026-08-15)** — second design review:

- **B1** §3.3 gains Tier 2: unfrozen (`unknown`) refs must still resolve to an existing file after
  rewrite, and coverage is always reported. Revision 2 closed the `unmapped` blind spot and left an
  identical `unknown` one — which covered every nested ref at exactly the moment WP-6 runs.
- **B2** §3.1 now states all five `codeRef` fields; `endLine` documented as the source of
  `anchor_span`; `code.commit` declared documentation-only against the provenance row.
- **B3** §4.2/§4.3 define file-granularity refs (no `line`): no anchor fields, and `moved` excluded.
- **B4** §6.2 splits corpus warnings from machine-state warnings; `--strict` promotes only the
  former, so it can no longer contradict §4.3's "`unmapped` never fails a build".
- **S1** §5.4 records the fail-closed default as a deliberate breaking change and assigns the
  corpus-side migration to WP-10, in the same change.
- **S2** `hash_kind` enumerated (`git-blob` / `sha256`); `commit` given a definition.
- **S3** §9 says the structural fixtures are **ported to neutral vocabulary**, not kept as-is.
- **S4** §5.2 gains the explicit config-key → field-path table.
- **S5** §4.6 argues its skip-silently exception; §8.6 lists both exceptions by reference.
- **S6** §6.2 gains an explicit exit-code column.
- **S7** §2.2 handles a path-like argument without `kb.yaml` with its own error.
- **S8** §4.2 cites the `--backfill-anchors` precedent and fixes the migration mechanism as a
  one-off script under `scripts/`, not a CLI subcommand.
- **S9** `verified_by` source order defined; handle-not-email; `KB_VERIFIED_BY=anonymous` opt-out;
  the attestation weakening stated plainly.
- **N1** §2 intro numbered §2.1, fixing the dangling §9 cross-reference.
- **N2** "See §4.5" → §4.4.
- **N3** self-referential sentence in §4.4 removed; points at rule §8.4.
- **N4** §1.4 states the backward-compatibility commitment and its deprecation path.
- **N5** `anchor_line` added to the §3.3 tuple.
- **N6** §1.1 states the `repos:` requirement is semantic-layer, not schema.
- **N7** §9 rows added for §4.1, §4.4, §1.3, §2.3, §5.4, §6.2 and others.
- **N8** §2.1 states that `$PWD` inside a KB short-circuits multi-KB discovery.
- §9 gains the second question ("in which state does this check pass without verifying anything?").

**Revision 2 (2026-08-15)** — first design review: `model:` split from `vocabulary:` with a
fail-closed default; migration invariant changed from count to per-ref tuple set with an unmapped
precondition; provenance lifecycle, row format, per-ref keys and worst-wins aggregation defined;
`--kb` ordering and `.kb-root` edge cases; unknown-key rejection at every level; repo slug charset
and `KB_` namespace; `kb.yaml` authoritative for repo resolution; `kb doctor` classification; exit-2
universality; remote drift opt-in and advisory; `KB_WORKSPACE_ROOT` deprecated; no `drift --fix`;
`apiVersion` bump policy; `.yml` eliminated; `alert.severity` moved to KB vocabulary; demo-KB
exception; nested `kb init` forbidden; cross-KB refs excluded; atomic writes; §9 checklist added.
