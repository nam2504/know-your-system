# SPEC — multi-user contract for `knowsys`

> Status: **normative**. WP-1…WP-11 implement this document; where an implementation disagrees with
> this file, the implementation is wrong.
>
> Project: repo `know-your-system` · package `knowsys` · CLI `kb` · Apache-2.0.
> **Never abbreviate the project name to its initials in docs, slugs, or filenames.**
>
> Revision 5 (2026-08-16) — fourth design-review pass. Changes logged in §10.
> Split into `docs/spec/` on 2026-08-17 — **mechanical only**, byte-for-byte identical content.

This file is the **index**. The normative text lives in `docs/spec/`, one file per top-level
section. A citation of the form `SPEC-multiuser.md §4.2` resolves through the table below: §4 is
`docs/spec/04-drift.md`, and §4.2 is a subsection inside it. Existing citations in code comments
and CI stay valid — the section numbers did not move.

## Read only the section you need

Reading this whole spec costs ~30k tokens. Almost no task needs that. Open the index, take the one
or two sections your work package cites, and stop. The `~tok` column is the cost of each file.

| §  | File                                | ~tok | What it settles |
|----|-------------------------------------|-----:|-----------------|
| 0  | [`spec/00-overview.md`](spec/00-overview.md)             |  0.3k | What changes and why — read once, for orientation |
| 1  | [`spec/01-configuration.md`](spec/01-configuration.md)   |  2.0k | `kb.yaml`, `kb.local.yaml`, repo-path precedence, `KB_` namespace, `apiVersion` |
| 2  | [`spec/02-locating-the-kb.md`](spec/02-locating-the-kb.md) | 1.2k | Resolution order, `--kb` path-or-name, `.kb-root`, stage overrides |
| 3  | [`spec/03-code-references.md`](spec/03-code-references.md) | 5.1k | The five-field code-ref contract, repository identity, migration invariant (WP-6) |
| 4  | [`spec/04-drift.md`](spec/04-drift.md)                   |  6.8k | Provenance row identity/format, the 10 status branches, freezing, remote + spec drift |
| 5  | [`spec/05-vocabulary.md`](spec/05-vocabulary.md)         |  1.9k | What stays in base schemas vs moves to the KB; `model:` is not `vocabulary:` |
| 6  | [`spec/06-cli-surface.md`](spec/06-cli-surface.md)       |  2.1k | Every `kb` verb, exit codes, `kb doctor` findings |
| 7  | [`spec/07-fixed-paths.md`](spec/07-fixed-paths.md)       |  0.2k | Paths other work packages key on — check before you move a file |
| 8  | [`spec/08-rules.md`](spec/08-rules.md)                   |  0.8k | Rules that outlive this refactor |
| 9  | [`spec/09-conformance.md`](spec/09-conformance.md)       |  4.1k | The conformance checklist — what a reviewer verifies |
| 10 | [`spec/10-revision-log.md`](spec/10-revision-log.md)     |  6.1k | History. **Not normative.** Read only to answer "why was this decided" |

### Routing hints

- **Implementing a WP** — your contract in `workstreams/kb-multiuser-refactor.md` names the sections
  to read. Read those, plus §7 if you are moving files. Do not read §10.
- **Reviewing a WP** — read the diff, plus the section the WP cites, plus the matching rows of §9.
  §9 is the checklist you review against; the rest of the spec is not your reading list.
- **Editing the spec** — the section file is the source of truth. Update §9 and §10 in the same
  revision, per the rule in §8.

## Invariant for this split

`docs/spec/*.md` concatenated in section order, after the preamble above, reproduces the original
revision-5 file byte for byte. Any future edit belongs in exactly one section file; nothing is
duplicated back into this index except the routing table, which is navigation and not normative.
