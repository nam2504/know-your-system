# know-your-system (`knowsys`)

The build/validate/query harness for a KAS-style AI-native knowledge base: authored YAML entities
in, a validated entity graph plus a search index out, with independent drift checks on top.

This repository holds **only the harness** (package `knowsys`, CLI `kb`) — the tooling, the JSON
Schemas, the base self-tests and the retrieval evaluator. It is generic across organisations:
domain vocabulary (service kinds, storage clusters, deployment variants…) is not baked into the
base schemas, it is declared per knowledge base in that KB's own `kb.yaml` under `vocabulary:`. The
base never contains anyone's private corpus. `examples/demo-kb/` is a small, entirely fictional
corpus checked into this repo so the quickstart below runs on a clean checkout with no other input.

## Quickstart

```bash
git clone <this-repo-url>
cd know-your-system
pip install -e .
kb check examples/demo-kb
```

`kb check` builds the index, runs structural + semantic validation, runs the retrieval eval against
the thresholds in `examples/demo-kb/kb.yaml`, and reports code-drift — all against the demo corpus,
with no private input required. It exits 0 when the corpus is valid and the retrieval gate passes.

## What is in the box

| path | what it does |
|---|---|
| `src/knowsys/validate_structural.py` | jsonschema pass over every authored entity, one schema per type |
| `src/knowsys/index.py` | normalizes entities, lifts inline flow steps into their own nodes, computes forward edges + reverse `backlinks`, writes the IDF search index |
| `src/knowsys/validate_semantic.py` | cross-entity rules: dangling refs, duplicate ids, duplicate dashboard uids, edge-field ownership, dependency cycles |
| `src/knowsys/manifest.py` | `sourceHash` / `artifactHash` so stale generated artifacts are detectable |
| `src/knowsys/query.py` | ranked retrieval over the graph — IDF-weighted token overlap, question-coverage scoring, length damping, `--type` / `--tag` filters, `--expand` for 1-hop neighbours |
| `src/knowsys/spec_drift.py` | drift dimension 1: authoring spec vs its baseline |
| `src/knowsys/provenance.py` + `src/knowsys/drift.py` | drift dimension 2: has the **source code** an entity cites changed since a human last verified it? File hash first, then the documented line range, so one edit to a many-entity file does not mark all of them stale |
| `src/knowsys/schema/` | one JSON Schema per entity type, shipped in the wheel |
| `src/knowsys/templates/` | what `kb init` copies to scaffold a new KB |
| `examples/demo-kb/` | the fictional corpus this README's quickstart and the base's own CI run against |
| `tests/` | base self-test, including negative fixtures (`tests/examples/broken`) the validators **must** reject |

## The idea worth stealing

A knowledge base that cites code goes stale silently. `kb freeze` records, per entity, the hash of
the source file it points at **and** a whitespace-normalized hash of the documented lines. `kb
drift` then reports per entity:

- **fresh** — the file is unchanged, or it changed but the documented lines did not
- **moved** — those lines are intact but now live elsewhere; the fact holds, the line number does not
- **stale** — the documented lines themselves changed → re-read the source before trusting the entry
- **orphaned** — the file is gone

Because a row is only (re)written when a human runs `kb freeze <id>`, `stale` means "code changed
since somebody last verified this", not "a build ran". Never run a bare `kb freeze` over everything
to clear drift — it refreezes everything and erases the signal.

## Start your own KB

```bash
kb init my-kb      # scaffold entities/, kb.yaml from src/knowsys/templates/
cd my-kb
kb doctor          # config + corpus health
kb check           # build + validate + eval, against the KB in the current directory
```

`kb.yaml` pins the base version your KB was written against (`knowsys: ">=0.1,<0.2"`) and declares
your organisation's `vocabulary:` — service kinds, storage clusters, deployment shape, etc.

## Base self-test

```bash
pip install -e .[dev]
pytest tests/
```

This proves the validators reject bad input and still accept a valid fixture. It needs no corpus —
it is the base's own test suite, not a KB's.

## Layout a KB is expected to have

```
<kb-root>/
  kb.yaml                          # vocabulary + eval thresholds + knowsys: version pin
  entities/<type-plural>/*.yaml    # authored corpus
  eval/questions.yaml              # retrieval eval set
  provenance/                      # sharded code-drift baseline, written by `kb freeze`
  generated/                       # build output, gitignored
```
