## 4. Drift

### 4.1 Provenance is committed KB content

| artifact | committed? | written by |
|---|---|---|
| `provenance/<type>.yaml` | **yes** | `kb freeze`, run by a human |
| `generated/**` | **no** — `kb init` gitignores it | `kb build` |
| `kb.local.yaml` | **no** — gitignored | the user, by hand |

This is load-bearing, not housekeeping. If provenance were local, `stale` would mean "nobody on *this
machine* has frozen this" rather than "the code changed since somebody verified it", and every
statement in §4.4 would be false for every new clone. `kb init` must not place `provenance/` in
`.gitignore`; §9 tests this directly.

### 4.2 Provenance row identity and format

One row per **code reference**, not per entity. An entity may carry several: the top-level `code:`,
plus refs nested inside `steps`, `panels`, and similar.

```
key   = "<entity_id>"                      # the entity's own top-level code: ref
      | "<entity_id>#<json-pointer>"       # a nested ref, e.g. flow.checkout#/steps/2/code
row   = { file, repository, hash, hash_kind, commit,
          anchor_hash, anchor_line, anchor_span, anchor_preview,
          captured_at, verified_by }
```

| field | meaning |
|---|---|
| `hash` | hash of the whole file at freeze time |
| `hash_kind` | **`git-blob`** when the checkout is a git repo (this also catches uncommitted edits), **`sha256`** of raw bytes when it is not. A repo mapped to a plain directory is legal (§1.2) and gets `sha256`; the only thing it loses is `commit`. |
| `commit` | `HEAD` of the checkout at freeze time, or `null` for a non-git directory. Recorded for provenance and for reproducing the state a human verified; it does **not** participate in status computation, which compares the `hash` and `anchor_hash` fields only (§4.3). |
| `anchor_hash` | whitespace-normalised hash of the documented line range (each line `.strip()`ed). Normalisation must not change: any change here invalidates every existing anchor and forces the mass re-freeze §4.4 forbids. |
| `anchor_line`, `anchor_span` | start line and length of the documented range; `anchor_span = (endLine or line) - line + 1` |
| `anchor_preview` | the **first non-blank line** of the documented range, truncated to 100 Unicode code points (not bytes — a truncation that can split a UTF-8 sequence is a bug, and this field is only ever read by humans). "First line" would render a preview of `""` for every range that opens on a blank line, which is common and useless. If the whole range is blank, the preview is the empty string. Human reading only; never compared by any check |
| `captured_at` | freeze timestamp |
| `verified_by` | who attested it — see below |

**`file` and `repository` in the row are a copy of the ref as it stood at freeze time**, in the *same*
spelling the corpus uses: `repository` is the logical slug (not the `repository.<slug>` id), `file` is
repo-relative per §3.1. They exist so §4.3 step 4 can tell whether the row still describes the ref its
key names. They are the **only** row fields that a spelling migration may rewrite, and only under the
conditions in the next paragraph.

**Refs without `line`.** `code.line` is optional (`codeRef` requires only `repository` and `file`).
Such a ref is **file-granularity**: it has no anchor, so the four `anchor_*` fields are absent, and
§4.3 restricts which statuses it can take. Granularity is a property of the **ref**, derived from
whether `line` is present. It is never inferred from which fields a row happens to carry — a row may
also lack anchors because it predates them (§4.3 step 7), and conflating the two silently demotes a
line-scoped reference to coarse semantics instead of asking for a re-capture.

**The pointer half of a key is positional, and positions move.** Inserting a step at index 1 rebinds
every later row onto a different reference. Usually that surfaces as `stale`, which is safe — but
when two neighbouring refs name the same file and lines it surfaces as `fresh`: a false attestation
that somebody verified this reference, which is the exact failure class §0 exists to prevent. This is
why §4.3 step 4 refuses to believe a row that no longer resolves to the same file as the ref. A
content-addressed key would remove the problem and is out of scope at apiVersion 1.

**`verified_by`.** Source, in order: `--by <id>` on `kb freeze`, then `$KB_VERIFIED_BY`, then
`git config user.name`. It is committed content and may end up in a public repository, so: use a
handle or a name, **never an email address**, and setting `KB_VERIFIED_BY=anonymous` is an explicit
supported opt-out. Note the weakening this implies — a value taken from git config is metadata about
who ran a command, not an attestation that a human read the code. The attestation lives in the act of
running `kb freeze` deliberately (§4.4); `verified_by` only makes it addressable.

**Migration from the current format.** Today provenance is a single `provenance.json` keyed by entity
id with exactly one ref per entity — so every existing key is already a valid *top-level* key under
the scheme above, and **nested refs have never been frozen at all**. Existing rows also carry `file`
in the old **workspace-relative** spelling and carry no `repository` at all. Migration is: (1) split by
entity type into `provenance/<type>.yaml`, keys unchanged; (2) add `repository` and
`verified_by: unknown` to each row — do not invent a name; (3) rewrite each row's `file` from
workspace-relative to repo-relative, and derive its `repository`, **from the old `row.file` alone**;
(4) leave nested refs as `unknown` until somebody freezes them, which is honest and is exactly what
`unknown` means. **No re-freeze** (§4.4).

**Step (3) must not read the corpus ref, and this is the single most important sentence in the
paragraph.** The transform is purely local to the row: the old `file` is workspace-relative, so its
leading path segment is the checkout directory, which maps to a repo slug; the remainder is the
repo-relative path. That is exactly the transform WP-6 applies to `code.file`, so it is available and
it is cheap. Taking the slug and file from the ref the key names instead would **define** `row.file`
as `code.file`, and §4.3 step 4c — which compares those two resolved paths — could then never fire
again on any migrated row. The population that step 4 was added to protect is precisely the rows that
existed before WP-7: a key like `flow.checkout#/steps/2/code` that rebound to a different reference
when a step was inserted years ago is carrying a false attestation *right now*, and a migration that
copies the new ref's file into the row would rewrite the row to agree with the ref, let step 5 hash a
file nobody verified, and report `fresh`. That is not a migration; it is laundering. Derived from the
old `row.file`, the same row still resolves to the file somebody actually read, still disagrees with
the ref, and still reports `mismatched`.

Step (3) is the one exception to "a migration does not touch what a row asserts", and it is narrow by
construction: it changes only the two fields §3.1 calls spelling, and it changes them without
consulting anything outside the row. `captured_at`, `verified_by`, `hash`, `hash_kind`, `commit` and
every `anchor_*` field must be **byte-identical** before and after — that is what keeps the reformat
from masquerading as re-verification. It is also mandatory, not optional: a row left in the old
spelling with a `repository` bolted on would resolve to a path that does not exist, and §4.3 step 4
would then report `mismatched` for the entire corpus. WP-6 and WP-7 run in that order; between them,
rows carry no `repository` and step 4 declines to evaluate rather than firing corpus-wide (§4.3).

**The segment → slug table, stated because "the checkout directory" is not declared anywhere.** §1.2
and §1.3 declare `slug → absolute path`; no config field holds a directory *name*. It is **observed
from the corpus**, not derived from the map — the corpus is the artifact that was actually written in
the legacy spelling, and it is still in that spelling when this runs:

```
seg(S)  = { first path segment of code.file : every ref with code.repository == S }
table   = { the single element of seg(S) → S,  for each S where |seg(S)| == 1 }
```

This is the single definition of the legacy directory name in this spec; §3.3's gate 1 uses the same
`seg`. Deriving it instead as `basename(resolve_repo_path(S))` — the shape an implementer reaches for
first — asks the *current* map where the *historical* name is, and gets it wrong whenever the checkout
was renamed or reached through a symlink; the corpus simply records it.

Three cases cannot be transformed and are handled identically — reported by key, left in the old
spelling **without** a `repository`, so §4.3 step 4a declines to evaluate them and they join the
printed skip count:

- `|seg(S)| != 1` — the corpus spells one repository under two different directories, so there is no
  single legacy root to invert;
- the row's leading segment matches **no** entry in the table;
- the row's leading segment matches **more than one** slug — two repositories checked out under the
  same directory name. The mapping is genuinely ambiguous, and the migration must not guess which
  repo a row meant; that is exactly the false attestation the rest of this section exists to prevent.

None of them may drop the row. A row nobody can transform is still evidence that somebody once read
that file.

This follows the precedent of `capture_provenance.py --backfill-anchors`, which solved the same shape
of problem under the same constraint: it added new fields to existing rows *without* touching
`captured_at` and only for rows that were still fresh, precisely so that a format change would not
masquerade as re-verification. The migration must preserve `captured_at` for the same reason.

**Who runs it:** a one-off script under `scripts/`, deleted after WP-7 lands. It is deliberately not
a `kb` subcommand — §6 lists the permanent command surface, and a migration that has run once should
not stay in the CLI inviting a second run.

### 4.3 Statuses

| status | meaning | who must act |
|---|---|---|
| `fresh` | documented lines unchanged since a human verified them | nobody — use the entry |
| `moved` | documented lines intact but now at a different line number | fact holds; `code.line` is stale |
| `stale` | the documented lines themselves changed | **read the source before asserting anything** |
| `orphaned` | the file no longer exists in the repo | re-document or prune |
| `unmapped` | the repo is declared but not mapped on this machine | nobody — expected |
| `unknown` | no provenance row for this reference yet | `kb freeze` it after verifying |
| `mismatched` | a row exists under this key, but it describes a **different file** — the row cannot be believed | investigate the key collision (§4.2), then re-freeze the ref |

`mismatched` is a separate status and not a flavour of `unknown` on purpose. Both mean "nothing here
is verified", but they call for opposite actions: `unknown` says *nobody has looked yet — go look*,
while `mismatched` says *somebody looked at something else and the key stopped pointing where it
used to* — freezing on top of that hides a binding bug instead of fixing it. §6.2 also counts them
separately, so a corpus where refs quietly rebound does not read as a corpus that is merely young.

**The status set is closed and owned by the base.** These seven are the whole vocabulary; a KB cannot
add one, and no `vocabulary:` dimension governs it. Adding a status in a later release is an
**additive** change: it does not bump `apiVersion`, which §1.4 scopes to the config contract, and
`mismatched` itself arrived that way. Because additions are therefore expected, every consumer of a
status — `--json` clients, the plugin, a KB's CI, a WP's fixtures — **must treat an unrecognised
status as non-`fresh`**: report it, do not crash on it, and never let it fall into an `else` branch
that means "fine". A consumer that enumerates statuses positively (`if status in {stale, orphaned}`)
silently ignores every future one; a consumer that tests `status != "fresh"` keeps working. Fixtures
that assert an exact status set are the exception and must be updated with the base.

**How a status is computed.** Normative and ordered; the first branch that matches wins. The table
above gives the *meaning* of each status, which is not enough: a status is the tool's answer to "should
I trust this entry", and two conformant implementations — or the same implementation on two machines —
must give the same answer for the same corpus, or `kb drift` output cannot be compared, cited, or used
as a CI gate at all. (§3.3 does **not** compare statuses: `status` was removed from its tuple
precisely so the migration invariant would not depend on two implementations agreeing. The
determinism requirement stands on its own footing, and nothing here belongs in a §3.3 baseline.)

1. The ref's repository is declared but not mapped on this machine (§1.3) → `unmapped`.
2. No file exists at the resolved path → `orphaned`.
3. No provenance row for this ref key (§4.2) → `unknown`.
4. **The row describes a different file** → `mismatched`. The row would report `fresh` for a ref
   nobody verified; see §4.2 on positional keys. "Different file" is decided on the **resolved path**,
   never on the spelling of `file`, in these sub-steps:
   - 4a. The row carries no `repository` — a legacy row predating §4.2's format migration. Step 4
     **cannot be evaluated** and does not fire; fall through to step 5. This is a deliberate
     fail-open (§8.6 exception (f)) with the only defence available: the count of refs whose step 4
     was skipped is **printed** by `kb drift` and `kb check` (§6, rule §8.8). Failing closed here
     would report `mismatched` for every ref in every corpus that has not yet run WP-7, which is
     every corpus on the day WP-7 lands.
   - 4b. `row.repository != code.repository`'s slug → `mismatched`. Slugs are compared as strings; no
     path resolution is involved, so an unmapped or nonexistent slug in the row is still decidable.
     A row that carries `repository` but **no `file`** is malformed — §4.2 requires both — and is
     `mismatched` with detail `row has no file`. This is fail-closed on purpose, and the asymmetry
     with 4a is deliberate: legacy rows are a known population that provably lacks `repository`,
     whereas nothing has ever written a row without `file`, so tolerating one would only excuse a
     future writer's bug.
   - 4c. Slugs agree, so both sides share a checkout root. Compare
     `realpath(join(root, row.file))` against `realpath(join(root, code.file))` — non-strict, per
     §3.3, since neither path is required to exist at this point. Differ → `mismatched`.
   Comparing resolved paths rather than strings is what makes this step **invariant under a spelling
   migration**: WP-6 rewrites `code.file` from workspace-relative to repo-relative without changing
   which file it names, and once WP-7 has rewritten rows into the same spelling (§4.2), both sides
   resolve to the same path and step 4 stays silent. A string comparison would have fired on every
   frozen ref in the corpus the moment WP-6 ran, turning a correct migration into a corpus-wide
   failure — and a check that is red for everything gets deleted faster than one that was never
   written.
5. The whole-file hash equals `row.hash` → `fresh`, and nothing finer is examined. If the file is
   byte-identical, the documented lines are too. This branch applies to file-granularity refs as
   well, and it is the reason a line-scoped ref can be `fresh` without its anchor ever being read.
6. The ref has no `line` (file-granularity) → `stale`. The file changed and there is no narrower
   question available.
7. The row has no `anchor_hash` → `stale`, detail `no anchor in baseline — re-capture`. This is a
   legacy row predating anchors, **not** a file-granularity ref (§4.2): the reference is line-scoped,
   the baseline is merely too old to answer.
8. The documented range still hashes to `anchor_hash` at `anchor_line` → `fresh`.
9. The anchor hash is found elsewhere in the file → `moved`, reporting the **lowest matching line
   number**. A short or boilerplate range can match in several places; first-match-wins is chosen
   because it is the tie-break that stays stable as a file grows at the end, which is where files
   grow. It is deterministic, not arbitrary, and stating it is the whole point — an unstated tie-break
   makes two conformant implementations report different line numbers for the same unchanged file,
   which turns `kb drift` output into something that cannot be compared across machines or across
   releases.
10. Otherwise → `stale`.

Hash comparison in steps 5 and 8 uses the kinds defined in §4.2: `hash` is whole-file
(`git-blob` or `sha256`), `anchor_hash` is the whitespace-normalised hash of the documented range.

**Step 5 recomputes in `row.hash_kind`, and that is always possible.** A repo may be a git checkout on
one machine and a plain directory on another — both legal (§1.2) — and the two kinds never produce
equal values for the same bytes. Comparing a fresh `sha256` against a frozen `git-blob` would therefore
fail for every unchanged file, pushing every ref onto the anchor branch and reporting `stale` for code
nobody touched. So: recompute the whole-file hash **using `row.hash_kind`**, never using whichever kind
this checkout would produce today.

There is no "kind unavailable" branch, because there is no such state. `git-blob` is
`sha1("blob " + len + "\0" + bytes)` — a pure function of the file's contents, computable from the
bytes alone, in a plain directory, with no repository anywhere (this is what `git hash-object` does).
Only `commit` needs a repo, and §4.2 already says `commit` takes no part in status computation.
Revision 5 specified a skip branch here on the false premise that `git-blob` needs git; that branch
would have made step 5 unreachable for every ref frozen in a git checkout and later read from a plain
directory, sending each one to step 6 and reporting **permanent `stale`** for file-granularity refs
whose bytes never changed — a check red while nothing is wrong.

The only genuine skip is a file whose **bytes cannot be read** (permissions, an unreadable device
node); a file that does not exist is already `orphaned` at step 2. Such a ref is reported as
`file unreadable — file-level check skipped` and evaluation continues at step 6. Never substitute the
other kind, and never downgrade silently.

**`--remote` (§4.5) does not enter this procedure as a branch.** It changes only *where file content
comes from* in steps 2, 5 and 8 — a bare clone or `git cat-file` at the evaluated rev instead of a
working tree — for refs that step 1 would otherwise call `unmapped`. It creates no status, removes
none, and does not reorder anything. Statuses so derived are **advisory** (§4.5): they are labelled
with the rev they came from, they never gate, and they never enter a §3.3 tuple — the migration
invariant is a statement about this machine's filesystem, and mixing in a network-derived answer would
make it non-reproducible.

**File-granularity refs** (no `line`, §4.2) can only be `fresh`, `stale`, `orphaned`, `unmapped`,
`unknown` or `mismatched` — never `moved`, since there is no range to shift. At that granularity `stale` means *the
file changed anywhere*, which is a much coarser signal than the line-scoped `stale` above; tools
displaying it should say so. Without this rule two implementations produce different statuses for the
same corpus, and a status that depends on who computed it is not a signal anybody can act on.

**`unmapped` exists so that a missing checkout does not masquerade as a deleted file.** A KB may span
several repositories and a given reader may have cloned one of them. Under the old code every entity
in an uncloned repo reported `orphaned` — indistinguishable from real deletion, which demands real
work. Separating them is what lets a reader use 80% of a KB without cloning the other 20%.
`unmapped` never fails a build, is reported as a count rather than a list, and is never promoted to
an error by `--strict` (§6.2).

**Entity-level aggregation is worst-wins**, in this order:

```
orphaned > stale > mismatched > moved > unknown > unmapped > fresh
```

`mismatched` outranks `moved` and `unknown`: it is the only status that says an artifact in the KB is
actively wrong, rather than merely out of date or missing.

Without a stated rule, `kb drift` output and the §3.3 invariant would differ between implementations
and the tuples would not be comparable. Note §3.3 compares at **ref** granularity, which is finer;
aggregation is for human-facing output.

### 4.4 Freezing stays human-triggered

A provenance row is written **only** when a person runs `kb freeze <id>` after verifying that
reference against source. A build never writes provenance. Consequently `stale` means "the code
changed since somebody last looked", not "a build ran".

**There is no bulk re-freeze to clear drift.** Freezing everything erases precisely the signal the
mechanism produces. `kb freeze` with no argument is an error, not a shortcut. (The current
`capture_provenance.py` with no arguments does exactly this mass refreeze; that behaviour does not
survive into `kb freeze`.)

**`code.line` is never auto-corrected.** There is no `kb drift --fix` at apiVersion 1. A `moved`
status is repaired by a human editing the entity and re-freezing. This is not an oversight: an
auto-fixer would rewrite entity content between the two halves of the §3.3 comparison and quietly
invalidate the only test guarding WP-6. Rule §8.4 covers both halves — provenance and entity content.

### 4.5 Remote drift is opt-in and advisory

When a repo is unmapped but declares `remote:`, `kb drift --remote` may resolve file content through
a bare clone or `git cat-file` instead of a working tree.

- **Opt-in only.** `kb check` and a bare `kb drift` never touch the network. Silent egress from a
  build is unacceptable in CI and in a sandbox.
- **Advisory only.** A remote-derived status never gates anything.
- **The evaluated rev appears in the output**, always, including `--json`. A `default_rev` naming a
  moving branch (`main`) makes drift non-reproducible: the same KB yields different answers on
  different days, the hardest class of CI flake to diagnose. `default_rev` SHOULD name an immutable
  rev; `kb doctor` warns when it names a branch.
- Remote unreachable → fall back to `unmapped`. Correct behaviour, not an error.

### 4.6 Spec drift is optional and KB-owned

Configured by `spec_baseline` in `kb.yaml`. Absent → the check is **skipped**, which is a
deliberate §8.6 exception (b): the check compares a KB's authoring spec against a hash that only that KB
can know, so there is no safe default to fail closed *to*. Failing closed would mean every KB without
an external spec document is permanently invalid — a check that cannot pass is not a check. The base
ships no baseline hash and no default path.

The same reasoning covers `eval:` (§1.1, exception (c)): a KB with no eval questions has no gate to
fail, and demanding one before the first entity is written would make the tool unusable for its first
hour.

**Skipped is not the same as silent.** Both checks announce that they did not run, in the coverage
block §6 defines. Skipping without saying so is how a KB that misspelled `eval/questions.yaml` reads
its own green `kb check` as a passing gate — the failure mode rule §8.8 exists to close.

---

