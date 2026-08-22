# Changelog

All notable changes to `knowsys` are recorded here. Format loosely follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versioning follows
[SemVer](https://semver.org/) as pinned by `kb.yaml`'s `knowsys:` specifier (SPEC §1.1, §5.4).

## [Unreleased]

### Added
- `plugin/skills/kb-author/SKILL.md`: a third plugin skill for building or extending a KB
  on the `kb init` → author → `kb check` → `kb freeze` pipeline, replacing the pre-package
  `knowledge-base-build` prose that predates the `kb` CLI harness.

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

