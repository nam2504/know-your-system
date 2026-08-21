## 9. Conformance checklist

One row per normative claim a WP could plausibly get wrong.

| § | claim | test |
|---|---|---|
| 1.1 | unknown key at any level rejected | fixture: `vocabluary:` (top) **and** `vocabulary.service_kinds:` (nested) both fail |
| 1.1 | `repos:` requirement is semantic, not schema | fixture: entity with a code ref, no `repos:` → semantic error |
| 1.3 | slug→env injective | fixture: slug with `_` rejected at config load |
| 1.3 | unrecognised `KB_*` warns | fixture: `KB_TYPO=1` → warning, exit 0 |
| 1.4 | future `apiVersion` exits 2 | fixture: `apiVersion: 99` → exit 2, not a parse attempt |
| 1.4 | released older `apiVersion` still loads | fixture once apiVersion 2 exists |
| 2.1 | no module reads KB root from `__file__` | grep gate in CI over `src/knowsys/**` |
| 2.1 | `$PWD` inside a KB short-circuits discovery | fixture: multi-KB workspace, run inside one → no fan-out |
| 2.2 | `--kb <name>` resolves via discovery | fixture: two-KB workspace, select by name from a third directory |
| 2.2 | path-like arg without `kb.yaml` errors correctly | fixture: `--kb ./empty` → "contains no kb.yaml", not "no KB named" |
| 2.3 | duplicate `name` is an error | fixture: two KBs, same `name` → exit 2 |
| 2.3 | `.kb-root` entry without `kb.yaml` errors | fixture: dangling entry → exit 2, not skipped |
| 2.3 | symlink loop terminates | fixture: self-referential symlink → exit 2 |
| 3.1 | `endLine` honoured | fixture: `line: 142`, `endLine: 168` → `anchor_span == 27` exactly. `> 1` would pass with an off-by-one |
| 3.2 | `file` starting with the repo slug is rejected | fixture in the semantic negative set |
| 3.3 | **`verify`** refuses to run with an unmapped repo | fixture → exit 2, never "pass". Assert on `verify`; `capture` is covered by the same fixture since it resolves files to record `exists` |
| 3.3 | invariant refuses to run blind on unfrozen refs | fixture: unfrozen ref rewritten to a nonexistent path → fail (Tier 2) |
| 3.3 | invariant catches a permutation | fixture: swap two entities' refs → comparison fails |
| 3.3 | invariant catches a rewrite onto an identical-content file | fixture: two files with byte-identical documented ranges, rewrite A→B → fails on `resolved_path`. The documented ranges are byte-identical, so nothing derived from content can catch this one |
| 3.3 | coverage is printed | assert the Tier 1 / Tier 2 counts appear in the output, `--json` included |
| 4.1 | `kb init` does not gitignore `provenance/` | assert on generated `.gitignore` |
| 4.2 | nested refs get their own rows | fixture: flow with a step-level `code:` → two rows |
| 4.2 | non-git checkout yields `sha256` | fixture: repo mapped to a plain directory |
| 4.2 | anchor normalisation unchanged | golden test: known input → known `anchor_hash` |
| 4.2 | migration preserves `captured_at` | golden test: rows before/after the format migration have identical `captured_at`. The single easiest thing WP-7 can get wrong, and it turns a reformat into a fake re-verification |
| 4.2 | `verified_by` is never an email | fixture: `git config user.email` set, `user.name` unset → the row carries a handle or `unknown`, never an address |
| 4.2 | `KB_VERIFIED_BY=anonymous` is honoured | direct test |
| 4.3 | status procedure, golden | one fixture per branch 1–10, asserting the exact status **and** that branch 5 short-circuits before any anchor is read |
| 4.3 | a row whose file disagrees is not believed | fixture: row pointing at another file → `mismatched`, never `fresh` |
| 4.3 | anchorless row ≠ file-granularity | fixture: line-scoped ref + legacy row without `anchor_hash` → `stale` with the re-capture detail, not a coarse `fresh` |
| 4.3 | worst-wins aggregation | fixture: entity with one `fresh` + one `stale` ref reports `stale` |
| 4.3 | file-granularity ref never reports `moved` | fixture: ref without `line`, file edited |
| 4.4 | `kb freeze` with no argument errors | direct test → **exit 2**, not 1 |
| 4.5 | no network without `--remote` | test asserts zero network calls during `kb check` |
| 5.2 | declared vocabulary is as strict as the old enum | the structural negative fixtures, **ported to neutral vocabulary**, still fail |
| 5.2 | `deployment_*` maps to `deploymentRef.*` | fixture: bad `deploymentRef.cluster` → error |
| 5.4 | absent `storage_clustered_kinds` fails closed | fixture: storage with `cluster`, no `model:` → rejected |
| 5.4 | element outside `storage_kind` errors | fixture → error |
| 5.3 | conditional not flattened | the existing `not`-validator fixture keeps firing |
| 6.1 | exit 2 beats "no findings" | fixture: `kb query` on a broken `kb.yaml` → exit 2 |
| 6.2 | `--strict` does not promote `unmapped` | fixture: unmapped repo + `--strict` → exit 0 |
| 6.2 | `default_rev` heuristic stays offline | test asserts zero network calls during `kb doctor`, and that `v2.3.0` does not warn while `main` does |
| 1.4 | `apiVersion: 0` is an error | fixture → exit 2, not treated as "old" |
| 2.3 | nested `.kb-root`: nearest wins | fixture: workspace inside a workspace → outer entries not merged |
| 8.7 | atomic writes | test: kill mid-build, `generated/` still parses or is absent |
| 8.8 | drift prints coverage | fixture: no repo mapped → `kb drift` exit 0 **and** prints `0/N refs mapped` |
| 1.1 | unknown key under `vocabulary:` names the pin | fixture: `vocabulary.queue_kind: [x]` → error whose message contains both the known-dimension list **and** the `knowsys:` pin; a bare "unknown key" fails the test |
| 2.3 | fan-out `--json` is a flat array with `kb` | fixture: two-KB workspace → array, every hit has `kb`; **and** a single-KB run still carries the field |
| 3.3 | `verify` refuses to invent a before side | fixture: run `verify` with no baseline file, and again with a baseline whose recorded corpus commit is not the migration's parent → exit **2** both times, never 0. Without this row the cheapest wrong implementation (`before := after`) passes every other row in this section |
| 3.3 | legacy layout absent ⇒ exit 2, not fail | fixture: baseline says a ref did not exist before, corpus says it exists after → exit 2 naming the ref, distinct from the both-absent case which is excluded from the verdict |
| 3.3 | `realpath` is non-strict | fixture: ref pointing at a deleted file → reported by id, **no exception raised** |
| 3.3 | a `mismatched` ref is tiered as Tier 2 | fixture: ref whose row names another file → its tuple carries no `hash`/`anchor_*`, and the Tier 1 count excludes it. The fixture is **synthetic** — during the WP-6 window step 4a declines for every legacy row, so this state does not occur in the real corpus and WP-6 must not go looking for it there |
| 3.3 | `capture` refuses a dirty worktree | fixture: uncommitted modification to a tracked file under `entities/` → `capture` exits **2** and writes **no** baseline file. Without this, capturing after a trial rewrite records the after values as the before side and `verify` compares them with themselves |
| 3.3 | `verify` rejects a baseline without `tree_clean` | fixture: hand-edited baseline with the flag removed → exit 2 |
| 3.3 | enumeration includes nested refs | fixture: entity with a top-level `code:`, a `code:` under `/steps/1` **and** one under `/panels/0` — two different pointer parents, matching the rule's scope rather than one hard-coded container → the baseline contains all three keys; a baseline missing any → `verify` exits **2**, never "skip". Assert the denominator too: coverage must count nested refs, or a shrunken denominator prints green |
| 3.3 | legacy root and mapped root must agree | **three** fixtures, and the passing one is the point: (a) `<workspace_root>/api` is a **symlink** to `/opt/src/api-monorepo`, which is where the slug is mapped → `capture` **succeeds**, since both sides `realpath` to one directory; (b) `<workspace_root>/api` is a **different** checkout that also exists → exit **2** naming the slug and both paths; (c) the corpus spells one slug under two leading segments (`|seg(S)| != 1`) → exit **2**. Without (b) and (c) the migration verdicts **fail on every ref** on a laptop that cloned a repo twice; without (a) the gate refuses a provably correct setup and someone adds a flag that reopens the hole |
| 3.3 | `capture` tolerates untracked files | fixture: clean tracked tree with an untracked scratch file (and the baseline itself) inside the KB → `capture` **succeeds**. Paired with the dirty-worktree row below, this pins the gate's scope so nobody adds `--allow-dirty` |
| 3.3 | a moved repo map is exit 2, not fail | fixture: capture with the repo at path P, verify with `KB_REPO_*` pointing at an identical copy at Q → exit **2** naming the slug, **not** a failing verdict |
| 3.3 | `status` is absent from the comparison | assert the baseline schema carries no `status`, so the before side never depends on the pre-WP-6 status implementation |
| 4.2 | `anchor_preview` skips blank lines | fixture: range opening on a blank line → preview is the first non-blank line, not `""`; and a 300-char line truncates to 100 code points without splitting a multi-byte character |
| 4.2 | the row `file` rewrite is spelling-only | golden test: rows before/after WP-7 have identical `captured_at`, `hash`, `hash_kind`, `commit` and every `anchor_*`, while `file` became repo-relative and `repository` appeared |
| 4.2 | the rewrite does **not** launder a stale binding | fixture: row under key `<id>#/steps/2/code` describing file A, corpus ref at that key describing file B; run the WP-7 migration → the row still describes A, and the ref's status is **`mismatched`**, never `fresh`. This is the row that proves step (3) derived the new spelling from the old `row.file` and not from the ref — the version that reads the ref passes every other §4.2 row |
| 4.2 | an untransformable row is kept, not guessed | **three** fixtures, one per untransformable case: (a) old `file` whose leading segment matches no entry of the `seg → slug` table; (b) a segment matching **two** slugs checked out under the same directory name; (c) a slug the corpus spells under two segments. All → reported by key, left without `repository`, counted in the step-4 skip line, **not** dropped and **not** assigned to any candidate |
| 4.2 | `seg` is read from the corpus, not the map | fixture: slug mapped to a path whose basename differs from the corpus's leading segment (a renamed or symlinked checkout) → the transform still produces the right repo-relative `file`. An implementation using `basename(resolve_repo_path(S))` fails this row and passes every other one in this section |
| 4.3 | step 4 does **not** fire after the WP-6 rewrite | end-to-end fixture: corpus rewritten workspace-relative → repo-relative, rows migrated per §4.2, every ref's status **unchanged** and zero `mismatched`. This is the row that makes the B1 defect visible in CI instead of on migration day |
| 4.3 | step 4 declines on a legacy row | fixture: row without `repository` → status computed from step 5 onward, **not** `mismatched`, and the skipped count appears in the output |
| 4.3 | step 4 compares paths, not strings | fixture: row and ref spelling the same file differently (`./a/b.kt` vs `a/b.kt`) → not `mismatched`; row naming a genuinely different file → `mismatched` |
| 4.3 | `mismatched` ≠ `unknown` | fixture: one ref with no row, one ref with a wrong row → two distinct statuses, counted on separate lines by `kb doctor` |
| 4.3 | step 5 honours `row.hash_kind` without git | fixture: row frozen `git-blob`, repo mapped to a plain **non-git** directory, file unchanged → step 5 **matches** and the ref is `fresh`. Neither `stale` nor a skip is acceptable: `git-blob` is a function of the bytes |
| 4.3 | a row without `file` is `mismatched` | fixture: row carrying `repository` but no `file` → `mismatched` with the `row has no file` detail, not silently skipped like 4a |
| 4.3 | an unknown status is treated as non-`fresh` | test the **consumers**, not the base. The consumer list is explicit — the plugin's `locate_kb.sh` (WP-5) and the `kb drift --json` reader in a KB's CI (WP-9) — and the test **asserts the number of consumers exercised is > 0**, failing if the list is empty. Without that assertion the row goes green by looping over nothing on any day those WPs have not landed, which is every day WP-3 runs first. Each consumer: fed an invented status, it surfaces the ref as not-fresh, does not crash, and never lets it fall into an `else` meaning "fine". This row may be deferred to WP-5 by moving it, never by letting it pass vacuously |
| 5.4 | an un-bumped pin is exit 2, not corpus errors | fixture: KB pinning `<0.2` run by a 0.2.0 base → exit **2**, message names the pin and the running version; assert **zero** corpus findings are printed, since reporting the entities as invalid is the failure this ordering exists to prevent |
| 6 | the two `--strict` flags differ | fixture: corpus with a `stale` ref and a `repos:` entry lacking an entity → `kb doctor --strict` exits 1 on the latter only, `kb drift --strict` on the former only |
| 6 | coverage block lists every skip | fixture: KB with no `vocabulary:`, no `eval:`, no `spec_baseline` → `kb check` exit 0 **and** prints `0/9 dimensions constrained` plus both `skipped` lines |
| 6 | `kb freeze` on an unmapped repo exits 2 | fixture → exit **2**, and assert no provenance row was written |

Three questions to ask of any check added later. The first catches checks that never fire; the second
catches checks that fire against nothing; the third catches checks that fire against everything:

> **1. Which test proves this check still bites when its input is wrong?**
> **2. In which state does this check pass without verifying anything?**
> **3. In which state does this check fail while nothing is wrong?**

Question 3 earns its place here in revision 5. A check that is always green and a check that is always
red end in the same place — deleted — and the second gets there faster, because someone has to delete
it to ship. §4.3 step 4 was the case: comparing `file` as a string would have reported `mismatched` for
every frozen ref the moment WP-6 ran, and the natural repair under deadline is to weaken the check,
not to fix the comparison.

---

