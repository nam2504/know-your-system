---
name: query-kb
description: >-
  Query a local knowsys knowledge base (an entity graph of services, flows, apis, topics,
  tables, storage, metrics, alerts, runbooks) to answer questions grounded in SOURCE-CITED
  facts instead of re-reading code. Use whenever `kb doctor` resolves a KB for the area being
  asked about, before falling back to reading source. Triggers: "query the knowledge base",
  "what does the KB say about X", "which alert/runbook/metric/dashboard for X", "is there an
  entity for X", "search the KB".
---

# query-kb — answer from the knowledge base, grounded in source

A knowsys KB is an entity graph where every fact carries a `code:` ref. Querying it is
faster and more reliable than grepping the codebase, and it lets you cite `file:line`.
Use this skill to **retrieve**; use the `kb-first` skill for the surrounding policy
(when to read source anyway, what to do about drift, what to do when the KB has a gap).

## Which KB

There is no registry to maintain here. The base discovers the KB from the working
directory (`--kb` → `$KB_ROOT` → `kb.yaml` walking up → `.kb-root` walking up), so:

```bash
kb doctor            # which KB is in scope, and is it healthy
```

- Several KBs reachable → `kb doctor` (and every command except `query`) exits 2 and lists
  their names; pass `--kb <name>`. **`kb query` is the one exception (SPEC §2.3):** it does
  not need naming one — with no `--kb` it fans out and ranks hits from every reachable KB
  together, so you can search the whole workspace in one call.
- Running from *inside* a KB always means that KB, even in a multi-KB workspace. To search
  across a workspace, run from outside any KB — then `kb query` fans out and each hit
  carries a `"kb": "<name>"` field (present even when only one KB was searched).
- **Two KBs are separate id spaces (§2.3): the same entity id can legally exist in both.**
  Under fan-out you may see `service.foo` twice in one result set — that is two *different*
  entities, not a duplicate. Always key on the `(kb, id)` pair, never on `id` alone, and
  say which KB an answer came from when more than one hit shares an id.
- No KB → `kb doctor` exits 2 and names every location it tried. Say so and read source;
  do not invent a path.
- `--kb` is a **per-command** flag: `kb query --kb <name> "…"`, not `kb --kb <name> query
  "…"` (SPEC §6 — every command parses its own `--kb`; there is no global position for it).

## How to use it

1. **Retrieve.** Turn the user's question into keywords:

   ```bash
   kb query --json -n 6 --drift "<keywords>"
   ```

   → ranked entity ids + titles + `code:` refs + per-hit freshness.

   - `--type T` / `--tag T` (repeatable) — **scope the query; this matters most.** When one
     corpus covers several areas, a word common to both drags in the wrong half.
   - `--expand` — add 1-hop graph neighbours (alert→runbook→flow chains, topic/consumer
     topology, metric→dashboard). Use for "how are X and Y related" questions.
   - `--full` — dump the full entity for each hit (queries, thresholds, topic/table names,
     uids, edges). Use when you need the exact structured value; pair with `--fields` to
     keep the payload small.
   - `--drift` — annotate each hit with its code-drift status in the same call, instead of
     a second `kb drift` round-trip.
   - `--json` — machine-readable, for chaining.

2. **Confirm before asserting.** For anything load-bearing, open the cited `code: file:line`
   and verify. The KB is authored, not infallible.

## Exit codes mean different things

| exit | meaning |
|---|---|
| 0 | ran fine — **including zero hits**, which is a valid answer |
| 2 | setup error: no KB, unparseable `kb.yaml`, version mismatch, ambiguous `--kb` |

`kb query` never exits non-zero for a corpus finding. So "no results" and "your config is
broken" are distinguishable — do not report the second as the first.

## Answer style

- Ground the answer in retrieved entities; cite entity **ids** and **`file:line`**.
- **Structured truth** (queries, topic/table names, thresholds, dashboard uids) lives in the
  entity itself — read it from there, never paraphrase it from prose.
- Respect drafts: an entity with `status: draft` or a `todo:` is **unconfirmed** — surface
  that caveat rather than presenting it as fact.
- If the KB returns nothing relevant, say so and fall back to reading source — don't invent.

## Freshness

Per-entity freshness comes from `--drift` (or `kb drift`), measured on the **documented line
range**, not the whole file. `fresh`, `moved` and `unmapped` are safe to use as-is; `stale`,
`orphaned`, `unknown` and `mismatched` mean *open the source before asserting*. Treat any
status you do not recognise as not-fresh — the set is allowed to grow. The `kb-first` skill
has the full table and the rules for each.

Rebuilding does NOT clear drift, and it must not: the baseline records when a human last
verified an entity against source. Refreeze one row only after actually re-verifying it —
`kb freeze <id>` — and never in bulk.
