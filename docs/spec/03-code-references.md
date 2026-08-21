## 3. Code references

### 3.1 The contract — all five fields

```yaml
code:
  repository: repository.api-monorepo   # required; canonical id, slug must be a key of kb.yaml repos
  file: src/order/OrderService.kt       # required; REPO-RELATIVE
  line: 142                             # optional; 1-based start of the documented range
  endLine: 168                          # optional; inclusive end. Absent ⇒ the range is `line` alone
  commit: "dc3e55d"                     # optional; documentation only — see below
```

`file` is relative to the **root of that repository's checkout**. It must not begin with the
repository slug, and must not be absolute.

This replaces the previous *workspace-relative* form, in which `file` began with the repository's
directory name (`work/api/...`) and was resolved as `join(workspace_root, file)` with
`workspace_root = dirname(dirname(kb_root))`. That form hard-coded three things at once: the
directory *name* of every checkout, the fact that all checkouts are siblings, and the fact that the
KB sits exactly two levels below them. All three are properties of one laptop.

Resolution is now `join(resolve_repo_path(code.repository), code.file)`.

**`endLine` is what makes drift line-scoped.** The documented range is `line … (endLine or line)`,
and `anchor_span` in the provenance row is derived from it. An implementation that ignores `endLine`
produces one-line anchors for every entity, which silently reduces drift detection to "did this one
line change" — the failure is invisible because everything still validates.

**`code.commit` is documentation only.** It records which commit the author was reading. The
authoritative commit for drift is the one in the **provenance row** (§4.2), written at freeze time.
Two places recording the same fact need a stated winner — the same problem §3.2 resolves for
repositories, and the same answer: the machine-checked artifact wins, the authored one is prose.

### 3.2 Repository identity — `kb.yaml` is authoritative

A repository appears in two places. They are not equal:

- **`kb.yaml → repos.<slug>`** is authoritative for **resolution**: checkout path, remote, rev.
- **entity `repository.<slug>`** carries **documentation only**: title, description, owner, tags,
  `vcs`. It never carries a URL or a path.

The slug rule, stated normatively because it has until now been implicit string surgery: for a
canonical id `repository.<slug>`, the repo slug is exactly the substring after the first `.`, and it
must match `[a-z0-9-]+`.

| situation | verdict |
|---|---|
| `code.repository` names an entity that does not exist | **error** |
| `code.repository`'s slug is not a key of `kb.yaml → repos` | **error** |
| `repos:` declares a slug with no `repository.*` entity | **warning** (corpus) — legal, e.g. declared ahead of authoring |
| `code.file` is absolute, or starts with `../`, or starts with `<slug>/` | **error** |

The last row is what stops a silent relapse into the workspace-relative form during migration.

### 3.3 Migration invariant (WP-6)

Rewriting the corpus must not change what the KB knows, only how it spells it.

**Precondition (normative).** Every repository referenced by the corpus must be **mapped** on the
machine running `verify`, and on the machine running `capture` — `capture` resolves files too, to
record `exists`. Otherwise those refs report `unmapped`, the comparison passes while verifying
nothing, and the command exits **2**: `cannot verify migration: repos X, Y unmapped`. Naming the
command matters here: the before side resolves through `workspace_root` and the after side through
the repo map, so "the check" was ambiguous once the check became two commands.

**Which refs are compared — enumeration is normative, and is not the old tool's notion of a ref.**

Both commands enumerate refs by the **same rule**, stated here rather than inherited from whatever
code is installed at the time:

> every entity's top-level `code:`, **plus** every `code:` nested under a JSON pointer, keyed exactly
> as §4.2 keys a provenance row (`<entity_id>` and `<entity_id>#<json-pointer>`).

This is spelled out because the pre-WP-6 tooling `capture` runs beside does **not** work this way: it
keys by entity id with exactly one ref per entity and has no notion of a nested ref. Reusing its sweep
as the baseline is the cheap path, and it is wrong in the way that hides itself — every nested ref
would be missing from the baseline, missing from the comparison, **and missing from the denominator**,
so coverage would print a confident `509/509` while the population Tier 2 exists for was never checked
at all. Enumeration is corpus reading, not path resolution, so the rule is implementable on the old
code; there is no excuse for inheriting the old shape.

Consequently `verify` exits **2** when the baseline is missing any ref the current corpus enumerates,
naming them. A ref present in the baseline and absent from the corpus is a **failure**, not an exit 2:
the rewrite deleted a reference.

**Two commands, not one — and the `before` side is captured, never recomputed.**

The before side cannot be derived after the fact. Computing `status` for the old spelling requires the
old resolver, and `workspace_root` is deleted by this very work package (§2.4 removes
`KB_WORKSPACE_ROOT` at WP-6). An implementation that tries to reconstruct the before side from the
migrated corpus has exactly one cheap way out — assume `before == after` — which is a check that
passes without verifying anything. So the migration script (§4.2, under `scripts/`) is **two
commands**:

1. `capture` — run **before** the rewrite, on the pre-WP-6 code, where the old resolver still exists.
   It writes a baseline file (path given on the command line; it is a build artifact, not KB content,
   and is never committed).
2. `verify` — run **after** the rewrite, on the post-WP-6 code, **against a committed rewrite**. It
   computes only the after side and compares it against the baseline. **It never computes a before
   side.**

`verify` requiring the rewrite to be *committed* is a real workflow constraint and is stated so nobody
discovers it as a bug: the freshness rule below compares the baseline's commit against the parent of
the commit under verification, so a rewrite still sitting in the worktree leaves `HEAD` **equal to**
the baseline commit rather than a child of it, and `verify` exits 2. Commit the rewrite, then verify;
if it fails, amend and verify again.

`workspace_root` therefore appears **only inside `capture`**, and keeps its pre-WP-6 meaning there
(`dirname(dirname(kb_root))`, §3.1). It is not a concept the post-WP-6 base carries, and nothing in
`verify` may reintroduce it — including via `KB_WORKSPACE_ROOT`, which no longer exists.

The baseline records, per ref: `entity_id`, `ref_key`, `resolved_path`, `exists`, and — when a trusted
provenance row exists — `hash`, `anchor_hash`, `anchor_line`. It also records:

- **corpus identity** — the VCS commit of the KB at capture time and the total ref count under the
  enumeration rule above;
- **`tree_clean: true`** — see below;
- **the repo map it used**: `slug → realpath(resolved repo root)` for every slug the corpus
  references. `capture` reads that map from the ordinary sources (§1.3), which exist independently of
  which resolver the surrounding code uses.

`capture` exits **2**, and writes no baseline at all, when the KB worktree is **not clean**. "Clean"
is scoped deliberately: **no modifications to tracked files under `entities/` and `provenance*`**
(`git status --porcelain -uno` restricted to those paths). It is *not* a bare
`git status --porcelain`, which is non-empty for any untracked file — the baseline the operator just
wrote into the KB directory, a scratch file, debug output — none of which can affect the before side.
A gate that fires when nothing is wrong gets an `--allow-dirty` flag bolted onto it within a day, and
that flag reopens the hole this gate exists to close, so the scope is pinned here rather than left to
the implementer. Without the gate the split is decorative: the natural WP-6 loop is
*run the rewrite → notice a problem → capture → re-run → verify*, and a `capture` taken on an
already-rewritten worktree records `resolved_path` values that are **already** the after values. The
commit is unchanged, the ref count is unchanged, so every freshness check below passes and `verify`
goes green at 100% coverage having compared the after side against itself. Refusing to capture from a
dirty tree is what makes "the before side is captured, never recomputed" true rather than aspirational.

`verify` exits **2**, never 0 or 1, when:

- no baseline path was given, or the file is absent or unparseable;
- the baseline does not carry `tree_clean: true` — an older or hand-edited baseline cannot be trusted
  to predate the rewrite;
- the baseline's recorded corpus commit is not the parent of the migration commit under verification,
  or its ref count differs from the corpus's — a baseline taken from a different corpus state proves
  nothing, and reusing a stale one is another cheap way to a blind pass;
- the baseline is missing a ref the corpus enumerates (above);
- the baseline's repo map differs from the map in effect now — see "which machine may run this".

**The thing that must be preserved is the resolved path.** For every ref, frozen or not:

```
before: baseline[ref].resolved_path        # captured pre-rewrite by `capture`
after:  realpath(join(resolve_repo_path(code.repository), new_file))
```

and require `before == after`. This is the *definition* of what WP-6 changes — the spelling of a
path, not the file it names — checked directly, without routing through hashes or statuses.

**`realpath` is non-strict.** It resolves `.`, `..` and symlinks lexically-plus-symlink and **does not
require the path to exist**; existence is a separate boolean, recorded as `exists` by `capture` and
recomputed by `verify`. Strict resolution would raise on an orphaned ref instead of letting it be
reported by id, and a check that throws where the spec says "report and exclude" is a different check.

**Which machine may run this.** The two commands must run on the same machine, and that machine must
have every repo both mapped (precondition above) **and** present at the legacy layout, because
otherwise the before side describes a filesystem that is not there. This is enforced, not assumed:

| ref | `exists` before | `exists` after | verdict |
|---|---|---|---|
| resolves both sides | yes | yes | compared normally |
| pre-existing breakage | no | no | reported by id, **excluded from the verdict** — never counted as equal |
| legacy layout absent | no | yes | **exit 2** — this machine cannot verify the migration; not a pass, not a failure |
| rewrite lost the file | yes | no | **fail** (this is Tier 2's "must resolve to a file that exists") |

Row 3 is the case the precondition alone did not cover: on CI, or on any machine that maps repos
somewhere other than the sibling layout, `before != after` for a migration that is perfectly correct.
Refusing to run is the only honest answer — the check has no way to distinguish that machine from a
broken rewrite.

Two further gates are needed, because the table catches only the case where one side does not exist.
Both sides existing while naming *different* files produces a **failing verdict on every ref for a
correct migration**, which is question 3's shape and gets the invariant loosened rather than debugged.

**Gate 1 — the two roots must be the same directory (`capture`).** The before side resolves through
`workspace_root`; the after side resolves through the repo map (§1.3). Nothing makes those agree. A
machine that maps `api-monorepo` to `/opt/src/api` while `<workspace_root>/api` is a *different*
checkout — an old clone, a second working copy — satisfies the precondition, satisfies the table, and
fails every ref. So `capture`, which is the only place both values are known at once, requires for
every slug `S` the corpus references:

```
|seg(S)| == 1  and  realpath(join(workspace_root, seg(S))) == realpath(resolve_repo_path(S))
```

where `seg(S)` is the **observed** legacy directory name (§4.2): the set of first path segments of
`code.file` over every ref with `code.repository == S`. `capture` exits **2** otherwise, naming the
slug and both paths.

Reading the segment out of the corpus rather than deriving it from the map is what keeps this gate
from refusing in a state it could prove safe. `capture` runs *before* the rewrite, so the corpus still
spells the legacy layout — the directory name is observable and never has to be guessed. Both sides go
through `realpath`, so a legacy location that is a **symlink** to a checkout under another name passes,
which matters because §3.3 requires the machine to hold both the legacy layout and the repo map at
once, and a symlink at the old spot is the cheapest way to have both after reorganising a disk. What
still refuses is what genuinely cannot be reconstructed: a checkout renamed since the refs were
written, and a repo cloned twice with the two copies diverging. Refusing there is correct; refusing on
the symlink is what would have produced an `--allow-mismatched-roots` flag within a week.

Note the single-machine emphasis: this is not an exotic CI configuration, it is the ordinary state of a
laptop that has ever cloned a repo twice.

**Gate 2 — the map must not move between the two runs (`verify`).** Gate 1 holds at capture time;
nothing stops the map changing before `verify`. So the baseline records the `slug → repo root` map it
used, and `verify` exits **2** on any difference, naming the slugs that moved. Exit 2, not fail:
nothing is known to be wrong, the two sides were simply not measured against the same filesystem.

**Tier 1 — refs with a *trusted* provenance row.** Tiering is by whether the row can be believed, not
by whether one exists. A row rejected by §4.3 step 4 (status `mismatched`) is **not** trusted: its
`hash`/`anchor_hash`/`anchor_line` describe some other reference, and putting them in the tuple would
assert exactly what step 4 refused to assert. Such refs are Tier 2. For every ref with a trusted row,
compare a **per-ref tuple set**:

```
{ (entity_id, ref_key, resolved_path, hash, anchor_hash, anchor_line) }   before == after
```

Counting only totals is invariant under permutation: a rewrite that swaps entity A's reference onto
entity B's code and vice versa leaves every count identical while destroying exactly the property the
check protects. Comparing per-ref tuples catches it.

Be precise about which element does the work, because the obvious reading is wrong. `hash`,
`anchor_hash` and `anchor_line` are read from the **provenance row**, and the WP-6 corpus rewrite may
not touch provenance at all (§4.2's own format migration is WP-7, runs later, and holds those three
fields byte-identical as well) — so they are equal on both sides *by construction*. They are a regression
detector on the migration script itself (it must not rewrite provenance as a side effect), not
evidence that the rewrite landed on the right file. `resolved_path` is the element that checks
identity. That is why it is required in both tiers.

**`status` is deliberately not in the tuple.** Revision 5 had it there and it was never load-bearing:
the spec already said it is only a proxy — a rewrite onto a different file whose documented lines
happen to be identical (boilerplate copied between modules, generated files, small configs, the same
file moved elsewhere) leaves `status` at `fresh` and the tuple unchanged, so `resolved_path` was doing
all the work. It was also actively dangerous under the two-command split: the before side would be
computed by the **pre-WP-6** status code and the after side by §4.3's ten branches, which are first
implemented *at* WP-6. Comparing the outputs of two implementations makes any tidy-up of the old code
— by the same agent, in the same work package — silently move the baseline. The invariant compares
paths and frozen bytes, both of which are facts rather than verdicts, and needs no status on either
side. `capture` therefore does not record one.

**Tier 2 — refs with no trusted row.** Such a ref contributes no hashes to either side. Since §4.2
states that nested refs have **never** been frozen, this is not a theoretical gap —
at the moment WP-6 runs it covers every nested ref in the corpus. For those refs the tuple reduces to
`(entity_id, ref_key, resolved_path)`, and additionally:

> after rewriting, the path **must resolve to a file that exists**. Any ref that becomes `orphaned`
> fails the migration.

A ref whose file did not exist *before* the rewrite either is pre-existing breakage: it is reported
by id and excluded from the verdict, never silently counted as equal.

With `resolved_path` in the tuple, Tier 2 is no longer weaker in **identity** — both tiers prove the
ref names the same file it named before. Tier 1 adds only the guarantee that provenance was left
alone.

**Coverage is always reported**, never implicit: `verified_refs / total_refs`, with the Tier 1 and
Tier 2 counts given separately, plus the count excluded as pre-existing breakage. The share of the
corpus checked without frozen corroboration must be a number the operator sees, not an assumption
they make.

This is the only *invariant* protecting WP-6 — the property that says the rewrite changed spelling and
nothing else — because both the before and after states validate cleanly. It is not the only test:
§9 carries several rows for this section, and more are welcome. An invariant that can pass in a blind
state is worse than none, because it manufactures confidence.

---

