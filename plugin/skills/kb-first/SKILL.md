---
name: kb-first
description: >-
  Query the project knowledge base instead of re-reading source, and check freshness before
  trusting it. Use in a workspace where `kb doctor` resolves a KB, to answer a question about
  the code, or before editing code / asserting a load-bearing fact about a service, flow, API,
  topic, table, storage, metric, alert, or runbook. Returns per-hit code-drift status, then
  makes you verify stale or load-bearing claims against live source. Triggers: "how does X
  work", "where is X", "check drift", "is the KB still correct".
---

# kb-first — query the KB first, but trust it only when fresh

The KB is a **semantic cache** over codebase understanding. It is cheap and source-cited,
but it can drift from the code. One loop: **query (+freshness, one call) → verify before
acting → re-document on demand.**

## Altitude rule (read FIRST — this is the #1 token sink)

**Answer at OVERVIEW altitude first; go deeper only when the user asks.** A "how does X
work" question wants a short paragraph, not a call-graph tour.

- Do NOT chain-read `handler → service → impl → dao` to answer an overview. One cheap
  locate (a single grep, or one file) is the budget.
- If the locate finds **multiple matches** (e.g. two classes with the same name), STOP and
  ask which one — with a one-line overview of each — instead of reading them all.
- Label the overview as "from KB" or "quick un-verified read"; that is enough for a first
  answer. Reading the full source chain is a SECOND step the user opts into.

## Round-trip rule (the other token sink)

**One bash call, not three.** Each sequential call re-sends the whole conversation, so a
wasted round-trip costs far more than any payload it saves. Query and freshness are **one**
command (§1). Never run `kb drift` as a separate step just to check hits you already
queried — `--drift` does it inline.

## 0. Locate the KB — ONLY if you don't already have the path

The UserPromptSubmit hook prints `A knowledge base is in scope at <path>` when one is.
**If you see that, you already have `$KB` — do not spend a call re-deriving it.** Otherwise:

```bash
KB="$(bash "${CLAUDE_PLUGIN_ROOT}/scripts/locate_kb.sh")"
```

> If the skill is symlinked rather than installed as a plugin, `CLAUDE_PLUGIN_ROOT` is unset and
> the script is not found (exit 127 ≠ "kb not installed"). Fallback: run `kb doctor` from the
> workspace dir — it walks up for `kb.yaml` / `.kb-root`; from a parent of the workspace it
> finds nothing.

`locate_kb.sh` asks `kb doctor --json`; it never guesses a directory layout. Its exit code
tells you which situation you are in, and the four are **not** interchangeable:

| exit | meaning | what to do |
|---|---|---|
| 0 | KB found, no findings | use it |
| 1 | KB found, but the corpus has findings | use it, and say entries are unverified; `kb doctor` prints what is wrong |
| 2 | no KB reachable, or the config is broken | answer from source **this once**; do NOT auto-build (§3) |
| 3 | several KBs reachable, none named | **`kb query` alone still works** — it fans out and tags each hit `kb:<name>` (§2.3), no `--kb` required. Every *other* command (`doctor`, `build`, `validate`, `freeze`, …) needs one: pick with `--kb <name>`; `kb doctor` lists the names |
| 127 | `kb` is not installed | say so; `pip install knowsys` |

Never fabricate a KB path when the locate misses.

## 1. Query + freshness — ONE call

```bash
kb query --kb "$KB" --json -n 6 --drift "the user's question"
```

Each hit carries `id`, `type`, `title`, `score` **and `drift`**. That is the whole retrieval
step — do not follow it with a separate drift call.

Useful flags, in the order they usually matter:

- `--type T` / `--tag T` — **scope the query.** In a corpus that covers more than one area,
  a common word can hit most of it; scoping turns a useless result set into the right one.
- `--expand` — add 1-hop graph neighbours (alert→runbook→flow chains, topic/consumer
  topology, metric→dashboard). Use for "how are X and Y related" / topology questions.
- `--full` — dump the full entity for each hit. It is several times the payload and titles
  are usually enough at overview altitude; pair it with `--fields` and a smaller `-n`.
- `--json` — machine-readable, for chaining.

**Zero hits is a valid answer, not an error** — `kb query` exits 0 for it. A non-zero exit
from `kb query` means the *config* is broken (exit 2), never "nothing matched".

**In a multi-KB workspace** run from outside any KB, `kb query` fans out and every hit
carries a `"kb": "<name>"` field. That field is present even when exactly one KB was
searched, so read it rather than branching on how many KBs happened to be reachable.
Each KB is its own id space (§2.3), so the same `id` can legitimately appear twice with
different `kb` values — treat `(kb, id)` as the identity, not `id` alone.
`--kb` is a per-command flag: `kb query --kb <name> "…"`, never `kb --kb <name> query`.

An entity with `status: draft` or a `todo:` is **unconfirmed** — say so, don't present it as
fact. Nothing relevant in the KB → say so, then read source; don't invent.

### Reading the `drift` status

*Safe — use the entity, no source read needed:*

- **fresh** → use it; keep its `code:` citation.
- **moved** → ✅ **not drift.** The documented lines still exist verbatim, just at a new
  line number. Content is intact — use the entity, cite the new line.
- **unmapped** → the repo is declared but not cloned on this machine. Expected, and not a
  defect in the KB; you simply cannot verify against source here. Say so.

*Unsafe — verify the specific claim against source first:*

- **stale** → ⚠ the documented lines changed or were removed. Tell the user `<id>` drifted,
  then OPEN `code.file` and confirm the specific claim (the ref says exactly where to look).
- **orphaned** → ⚠ the file is gone → verify against current code; propose re-doc or prune.
- **unknown** → no baseline row yet → verify against source; suggest `kb freeze <id>`.
- **mismatched** → ⚠ a provenance row exists but describes a **different file**. This is not
  a young ref, it is a broken binding: do **not** `kb freeze` on top of it — that would
  record an attestation nobody made. Report it and investigate.

**The status set is open to additions.** Treat any status you do not recognise as
**not fresh**: report it and verify against source. Never let an unfamiliar status fall into
a branch that means "fine".

## 2. Verify before acting — for ACTIONS, not the first overview

Before you **edit code** or **assert a load-bearing fact** the user will rely on, spot-check
that specific claim against live source **even when the entity is `fresh`**. The KB is the
map; the source is the territory.

Verify only the specific claim, not the whole neighbourhood — and not to produce a first
overview (Altitude rule).

**Writer/reader inventories: a helm/config flag is not a writer.** A service that sets a
dataset/table flag may never read it (dead flag). Before listing a service as writer/reader,
grep the Java/Kotlin that injects the flag AND the actual write call (CREATE/INSERT/MERGE/
DELETE/insertAll/StreamWriter). Sweep by API call, not by flag (PNE sweep 20/10: 3 dead-flag
"writers" listed, 2 real writers missed).

**Checkout is not the default branch → verify against it.** A local checkout on a feature branch
can differ from what is deployed. Read the file with `git show origin/<default>:<path>` and cite
that commit.

## 3. Gap (no KB entity covers the question)

**A query miss is not a gap.** Before saying "the KB doesn't cover this", `ls entities/<type>/` and
grep the handler/route name. An entity that exists but has a thin description or no tags → enrich
its description/tags in place; never mint a second id for the same thing.

**Log the gap when the entity exists but lacked the fact.** If the final answer needed a
load-bearing fact about the behaviour, config or latency of something that already has an entity,
and that fact came from reading code, add one line to the KB's `BACKLOG.md` under
`## Retrieval gaps`: date · question · missing fact · entity that should hold it. Merge into an
existing line for the same entity. An entity found WRONG is fixed or removed (Guardrails), not
logged as a gap.

Give a **short overview from ONE cheap locate** (a single grep, or one file at most;
Altitude rule). Say plainly "the KB doesn't cover this yet." **Do not auto-build mid-task.**
Then offer two opt-ins and wait: *"want me to go deeper into the source?"* and *"document it
into the KB? (pays off if you'll work here repeatedly)."* On the doc opt-in → author the
bounded area, then:

```bash
kb check                 # build + validate + eval; must pass
kb freeze <new-id> …     # only after a human has read the source
```

## 4. Re-document on drift (on demand)

When you (re)author or re-verify an entity against current source, refreeze ONLY it:

```bash
kb freeze <id>           # deliberate verify-checkpoint
kb check                 # confirm the corpus still passes
```

Never bulk-refreeze, and never let a build refreeze anything — that erases the drift signal
and marks as verified references nobody has read.

### Folder rename → a wave of `orphaned`
- Back up first: `entities/` may be kept out of git (.gitignore) → `tar czf` it to a scratch dir
  before rewriting anything.
- Find each new path by basename (`git ls-files`) and derive the prefix rule; when basenames
  collide, choose by the rule, not by the basename.
- Re-map lines with difflib, comparing `git show <last-commit>^:<old>` against the new file. Don't
  use the blob hash: a move rewrites `package`/`import`, so the blob always differs.
- `kb freeze` only refs whose baseline and new file are identical once package/import lines are
  dropped. The rest stay `mismatched` and must be verified by hand.
- If `kb check` then fails eval: rebuild the old-path version in a scratch copy and run
  `--kb <copy>` to tell a pre-existing failure from one you caused.
- Many refs to verify → fan out by code area. Each agent only reads source and edits its own
  entities; it must NOT run `kb freeze`/`check` (provenance/ and eval/ are shared) — the
  orchestrator checks and freezes once.
- In the agent brief, resolve the repo path from `code.repository` → `kb.local.yaml`; never
  assume a single repo, since one KB's refs can span several checkouts.

## Guardrails

- Never trust `stale` / `orphaned` / `unknown` / `mismatched` / an unrecognised status for an
  edit or a load-bearing claim without verifying against source. Conversely, `moved` and
  `unmapped` are NOT reasons to spend a source read.
- **An entity you verified to be WRONG gets deleted, not kept.** Once you have read the
  source and found the entry does not describe it, correcting or removing it is the only
  outcome — a known-wrong entity left in the corpus is worse than a gap, because a gap
  makes the next reader go look while a wrong entry makes them stop looking.
- Never write to the KB without `kb check` passing.
- Provenance is a frozen baseline; only `kb freeze` — a deliberate author/verify action —
  updates it.
- `kb drift` is a **report, not a verdict**: it does not fail `kb check`. A KB's CI that
  wants it to fail must run `kb drift --strict` as its own step.
- The `code.commit` field records "authored as of commit X" (optional context); the
  per-file hash — not the commit — decides drift.
- Locate miss → answer from source; never fabricate a KB path.

## Re-pinning MOVED refs: don't trust `now_at_line` blindly
- `locate_anchor` returns the FIRST hash match. For a span=1, short-preview or empty-preview
  anchor, count how many times it matches in the file.
- More than one match → compare the delta with the other MOVED refs in the same file and pick
  the position whose delta agrees, not the first match.
- An empty preview means the anchor sits on a blank line: re-point it by hand at the real symbol.
- If the function/class the entity describes is no longer in that file, the content is STALE,
  not MOVED — re-author it, don't freeze it.
- Snapshot `entities/` (tar) before a bulk edit when the KB keeps it out of git.
- BEFORE `kb freeze`: the checkout in `kb.local.yaml` may be on a feature branch. Intersect
  `git -C <checkout> diff --name-only origin/master...HEAD` with the files of the refs you are
  about to freeze; skip any that overlap, or you pin the KB to unmerged code.
