# Changelog

All notable changes to `knowsys` are recorded here. Format loosely follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versioning follows
[SemVer](https://semver.org/) as pinned by `kb.yaml`'s `knowsys:` specifier (SPEC §1.1, §5.4).

## [Unreleased]

### Fixed
- Two repo slugs that map to the same `KB_REPO_<SLUG>` env name are now a config error.
- A `code.file` that is a directory is `orphaned` with and without a pinned rev (a ref must be a file).
- `kb edges` uses `git grep --no-index` only outside a git work tree.
- A malformed `path_map` in `edges-lint.yaml` is reported with file and entry, not a traceback.
- Vietnamese stopwords apply only to text with Vietnamese diacritics (tokenizer v4: run `kb build`).
- `kb drift`/`doctor` count a flow step's `code:` once when its lifted `step.*` entity exists;
  provenance rows keyed `<flow>#/steps/N/code` are then ignored.
- Repo slug/rev resolution helpers consolidated in `knowsys.config`.
- `edges-lint.yaml` with a non-mapping `repos:` is a clean config error.
- `kb freeze` of a `<flow>#/steps/N/code` key whose lifted `step.*` entity exists prints a NOTE
  pointing at the lifted id (drift reads that one).

### Added
- `plugin/skills/kb-author/SKILL.md`: a third plugin skill for building or extending a KB
  on the `kb init` → author → `kb check` → `kb freeze` pipeline, replacing the pre-package
  `knowledge-base-build` prose that predates the `kb` CLI harness.
- Rev mode: a repo in `kb.local.yaml` may be `{path, rev}` (or env `KB_REPO_<SLUG>_REV`);
  `kb drift`, `kb freeze` and `kb edges` then read code from that git commit instead of the
  working tree, and `kb drift` prints one `baseline:` line per pinned repo.
- `kb edges`: lint consumes/emits edges of every topic entity against literal references in the
  mapped repos (extra patterns and service-root rules in optional `<kb>/edges-lint.yaml`);
  `kb check` prints its summary without affecting the exit code.
- `kb query`: Vietnamese input (diacritic folding, Vietnamese stopwords, optional query-side
  synonyms in `<kb>/query-synonyms.yaml`) and a `LOW CONFIDENCE` line (JSON key
  `low_confidence`) when the top hit matches under half of the question or does not clearly beat
  the next hits. `TOKENIZER_VERSION` bumped.

## [0.1.0] - 2026-08-21

Initial public release of the `knowsys` base: the build/validate/query harness for a KAS-style
AI-native knowledge base, generic across organisations (SPEC §5.2 — domain vocabulary lives in each
KB's `kb.yaml`, not in the base schemas).

### Added
- `kb` CLI: `init`, `doctor`, `build`, `check`, `query`, `drift` verbs over an authored entity corpus.
- JSON Schema validation per entity type, cross-entity semantic checks (dangling refs, duplicate
  ids, dependency cycles), and an IDF search index with 1-hop expansion.
- Code-drift tracking (`fresh` / `moved` / `stale` / `orphaned`) between an entity and the source
  lines it cites.
- Repo-relative code refs and sharded provenance for multi-KB, multi-machine use.
- `examples/demo-kb`: a small fictional corpus used as the base's own CI target and the README
  quickstart.
- Reusable `kb-pr.yml` workflow for downstream KBs to gate PRs on `kb check`.
- Apache-2.0 license.

