---
name: kb-author
description: >-
  Create a new knowsys knowledge base, or extend an existing one, by authoring
  entities/**/*.yaml on top of the `kb` CLI's own scaffold/build/validate/eval harness.
  Use to build or extend the KB itself, not to query it — see `kb-first`/`query-kb` for
  that. Encodes the token-efficient pipeline: a manifest is authoritative and authors
  transcribe from it rather than re-reading source, and mechanical work runs in-process
  rather than through subagents. Triggers: "build/create a knowledge base", "document
  this service as a knowledge graph", "populate the KB for X", "add an entity for X",
  "document this into the KB", "extend the KB to cover Y".
---

# kb-author — build or extend a KB on the `kb` CLI

You are authoring `entities/**/*.yaml` (structured truth) for a knowsys KB. The base
already ships the scaffold, schema, and build/validate/eval harness via the `kb` CLI —
this skill is the pipeline for using it, not for reinventing it. Everything the harness
already does for you is listed in "What the CLI already does" below; don't hand-write
any of it.

---

## Token economy — read FIRST

1. **The manifest is authoritative — authors never re-read source to "double-check."**
   Whoever explores the codebase (you, or one scoped subagent) extracts exact values
   (topic/table names, HTTP paths, `file:line`) into a manifest once. Authoring
   transcribes from that manifest; it does not reopen the code to verify.
2. **Parallel subagents buy wall-clock, not tokens.** Each one re-pays cold-start
   (re-reading the contract, re-orienting). Default to authoring **in-process**, or with
   one sequential agent. Only fan out to several authoring agents when the entity count
   is large and wall-clock matters more than spend.
3. **Mechanical work from an artifact you already hold → do it in-process.** Filling YAML
   from a complete manifest needs no new exploration; spawning an agent for it just
   reloads context you already have. Use `kb init`, `kb check`, `Write`/`Edit` yourself.
4. **Spawn a subagent only for the one thing that doesn't fit in one context:** broad
   read-only exploration of an unfamiliar codebase to build the manifest.

If you catch yourself about to spawn an agent to "author files" or "set up the harness,"
stop — both are in-process work; the harness already exists.

---

## What the CLI already does — don't hand-roll it

| you might be tempted to write | the CLI already does it |
|---|---|
| a layout / schema for the new KB | `kb init <dir>` scaffolds `kb.yaml`, entity dirs, `.gitignore`, `kb.local.yaml` |
| entity JSON Schemas | shipped in the `knowsys` package; loaded automatically |
| a script that walks `entities/**` and checks refs | `kb validate` (structural + semantic: dangling refs, duplicate ids, cycles, vocabulary) |
| a build/index step | `kb build` → `generated/` (gitignored) |
| a retrieval smoke test | `kb eval` against `eval/questions.yaml`, gated by `kb.yaml`'s `eval:` block |
| all of the above, wired together | `kb check` = build + validate + eval, and it prints the drift summary |
| a health/config check | `kb doctor` |
| a "did this drift from source" report | `kb drift` |

## Pipeline

### Phase 0 — Scaffold (in-process)

```bash
kb init <dir>           # new KB: kb.yaml, entities/, docs/, provenance/ (with .gitkeep),
                        # .gitignore, kb.local.yaml
cd <dir>
```

Extending an existing KB skips this — `cd` into it instead. Either way, edit `kb.yaml`:

- `repos:` — every repository an entity's `code:` ref will point into (required once any
  entity carries one).
- `vocabulary:` — your organisation's closed enums for the fields that are free strings
  at the schema layer. The `kb.yaml` key is **not** the field path it constrains (SPEC
  §5.2 — the mapping is explicit, not uniform): the real config keys are `service_kind`,
  `storage_kind`, `storage_cluster`, `topic_kind`, `alert_severity`, and
  `deployment_cluster` / `deployment_env` / `deployment_site` / `deployment_variant`.
  `examples/demo-kb/kb.yaml` has all nine filled in — copy its `vocabulary:` block rather
  than retyping the keys. A dimension you leave out stays unconstrained; one you list
  becomes closed, so a typo outside it is an error, not a silent miss.
- `model.storage_clustered_kinds` (only if you have clustered storage) — a **separate**
  top-level key, not part of `vocabulary:` (SPEC §5.4). Absent means `cluster:` is
  **forbidden on every storage entity**, fail-closed; it does not mean "unconstrained".
  List the `storage_kind` values that are clustered here and `cluster:` becomes required
  for those kinds, forbidden for the rest.
- `eval:` (optional) — `recall_at_k` / `recall_1hop` / `k`, so `kb check` has a retrieval
  gate instead of skipping it.

Do **not** hand-write entity schemas, an indexing script, or a shell wrapper to drive it —
none of that is scaffolded by `kb init` because none of it needs to exist; the installed
`knowsys` package is the harness.

### Phase 1 — Map the target (one subagent, read-only, only if unfamiliar code)

Scope it tightly to the target directories. Deliverable is a manifest, not prose: every
`<type>.<slug>` id, a **title** (short, required by schema), **the fields that type
requires** (see Phase 2 — `serviceName` + `owner` for a service, `promql` for a metric,
and so on), optionally a one-line description, its exact `file:line`, and its forward
edges as `rel → target-id`. Demand
literal strings (topic names, table names), not approximations. Resolve every
edge-direction ambiguity yourself before authoring starts — `owner:` is authored as a
plain field on the entity, not as an edge; `kb build` derives the `owns` edge from it, so
never author `owns` yourself. An `api`→`service` edge is authored on the `api` side; a
`metric`→`flow` edge on the `metric` side; externals are leaves with no outgoing edges.

### Phase 2 — Author entities (in-process)

One YAML per id, written into its type directory, transcribing from the manifest —
`entities/services/checkout-web.yaml` style, `entities/flows/checkout.yaml` style (see
`examples/demo-kb/entities/` for a real, complete corpus across every type). Rules that
don't show up as a schema error until `kb check` catches them:

- `id: <type>.<slug>` — the schema pattern is `^[a-z]+\.[a-z0-9-]+(\.[a-z0-9-]+)?$`.
- **`title:` is required on every entity; `description:` is optional.** Every type schema
  also sets `unevaluatedProperties: false` — an extra field the schema doesn't know (a
  typo, or a field name kept from another type) is rejected, not silently dropped.
- **Each type adds its own required fields on top of `title`** — `owner` and `runbook` are
  the only two types where `title` alone validates, so a manifest that carries just id +
  title will fail on every other type. A `service` needs `kind`, `serviceName` and `owner`; a `flow` needs
  `service` and `steps`; an `alert` needs `metric`, `runbook` and `severity`; an `api`
  needs `method`, `path`, `service` and `external`. Rather than trusting this list, open
  the matching file in `examples/demo-kb/entities/<type>/` before authoring the first
  entity of a type you haven't used yet — and gather these fields in the manifest at
  Phase 1, because going back for them per entity is exactly the re-reading step 1 of
  Token economy exists to prevent. `kb check` names the missing field when you miss one.
- **Forward edges only.** A file declares what it points *to* (`dependsOn`, `uses`,
  `reads`, `writes`, `emits`, ...). Never author a reverse edge or a literal `edges:` key
  — those are generated by `kb build`.
- A `flow`'s `steps:` are inline and lifted into `step.<flow>.sN` ids by the build; link
  them with `next:`, and only set `loop: true` on a step whose `next` deliberately closes
  a cycle — an unmarked cycle is a validation warning.
- Every `alert` needs a `runbook:` reference.
- Where a value isn't in the manifest and isn't in the code: `status: draft` + a `todo:`
  field — never a guess.
- Structured facts (thresholds, PromQL, topic/table names, uids) live in the YAML field
  meant for them, never folded into a `description:` string.

### Phase 3 — Validate (in-process)

```bash
kb check                # build + validate + eval; run this before every commit
```

Iterate until `kb check` is clean. It prints the drift summary too — on a brand-new KB
every ref is `unknown` (nobody has frozen it yet), which is expected and does not fail
the command; see Phase 4. If something in `kb check`'s output doesn't parse, `kb doctor`
gives the same health check in a more diagnostic shape.

`kb check <dir>` also takes the KB directory as a positional path — that's how the base's
own CI runs it against `examples/demo-kb`.

### Phase 4 — Provenance (human-triggered, after Phase 3 is clean)

A fresh `code:` ref is `unknown` until a human freezes it — `kb freeze` writes no
provenance from a build, only from a person who read the source:

```bash
kb freeze <id>           # only after YOU have read the code at that ref and agree with it
```

- One `kb freeze` per id you actually verified. **Never `kb freeze` bare across the whole
  corpus** — freezing everything erases exactly the "has anyone looked at this" signal
  the mechanism exists to produce, and `kb freeze` with no id is refused for that reason.
- Re-verifying an entity after code moved on? Refreeze just that id, the same way.
- A `mismatched` status (a provenance row exists but describes a different file) is not
  something to freeze over — it means the reference's binding is broken; investigate
  before touching it.

---

## Deliverable levels

- **Entities only** — YAML + narrative docs, no gate. Fine for a one-off note, not
  testable on its own.
- **Entities + `kb check` green (recommended default)** — the point of this pipeline:
  structural, semantic, and retrieval are all machine-checked.
- **Entities + `kb check` + CI** — add the reusable `kb-pr.yml` workflow so every PR to
  the KB repo runs `kb check`. Reach for this once the KB has more than one contributor.

## Resume discipline

For anything larger than a handful of entities, keep a short progress note in the KB
(authored-vs-target inventory, which manifest ids are still `status: draft`, spec
baseline if you're tracking `spec_baseline` in `kb.yaml`). A subagent does not survive a
session kill; a new session re-launching an unfinished slice needs that note to know what
is already authored versus still on the manifest.
