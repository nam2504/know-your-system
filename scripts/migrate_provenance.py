#!/usr/bin/env python3
"""
scripts/migrate_provenance.py — WP-7 one-off migration: split the legacy single
`provenance.json` into `provenance/<type>.yaml` shards (SPEC-multiuser.md §4.2). Deleted
after WP-7 lands — same lifecycle rule §4.2 gives this migration: "a migration that has
run once should not stay in the CLI inviting a second run."

  scripts/migrate_provenance.py <kb_root> [--legacy-refs <json>] [--dry-run]

What it does, in order (§4.2 — read it before touching this file):
  1. Split `provenance.json` by entity type into `provenance/<type>.yaml`, keys unchanged.
  2. Add `verified_by: unknown` to every row. Never invents a name.
  3. Derive `repository` and rewrite `file` from workspace-relative to repo-relative, for
     every row whose leading path segment maps to exactly one repo slug — the seg(S)
     table, built by aggregating over the WHOLE corpus's refs, never by looking up the
     specific ref the row's own key names (§4.2: doing the latter would "define
     `row.file` as `code.file`" and make step 4 of §4.3 unable to ever catch a rebound
     key again — the exact population this migration exists to protect).
  4. Rows whose segment doesn't resolve to exactly one slug are NOT dropped: they stay in
     the old spelling, without `repository`, and SPEC §4.3 step 4a (a deliberate
     fail-open, §8.6 exc. (f)) declines to evaluate them rather than reporting
     `mismatched` corpus-wide.
  5. `captured_at`, `hash`, `hash_kind`, `commit`, and every `anchor_*` field are left
     byte-identical. No re-freeze (§4.4) — a format change must never masquerade as a
     human re-verifying the reference.

seg(S) is normally observed from the LIVE corpus's `code.repository` / `code.file`
(§4.2's own words: "observed from the corpus, not derived from the map"). That is the
default behaviour below (no `--legacy-refs`): every entity's current `code:` ref is
scanned to build the table.

That default does NOT apply to this repo's own migration, and won't apply to any KB
where a prior migration (like WP-6 in this repo's own sequencing) already rewrote
`code.file` to repo-relative before this script runs — at that point the live corpus can
no longer supply the legacy segment at all. For that case, pass `--legacy-refs <path>`
pointing at a JSON file shaped `{key: {"repository": <slug>, "raw_file":
<old-workspace-relative-path>, ...}}` — WP-6's own SPEC §3.3 baseline capture is exactly
this shape under its top-level `refs` key — to supply seg(S) from that pre-rewrite
snapshot instead.
"""
import argparse
import json
import os
import sys

import yaml


def type_of(key):
    """Entity type a provenance key belongs to (SPEC §4.2: the pointer half of a nested
    key never participates)."""
    entity_id = key.split("#", 1)[0]
    return entity_id.split(".", 1)[0] if "." in entity_id else entity_id


def build_seg_table(refs):
    """seg(S) -> the single repo slug it names, for segments that name exactly one
    (§4.2). `refs` is an iterable of (repository_slug, workspace_relative_file)."""
    seg_to_slugs = {}
    for slug, file_ in refs:
        if not file_ or "/" not in file_:
            continue
        seg = file_.split("/", 1)[0]
        seg_to_slugs.setdefault(seg, set()).add(slug)
    return {seg: next(iter(slugs)) for seg, slugs in seg_to_slugs.items() if len(slugs) == 1}


def refs_from_legacy_json(path):
    """Accepts either a bare `{key: {repository, raw_file}}` mapping or a WP-6-shaped
    baseline (`{"refs": {key: {...}}, ...}`).

    N5 (WP-7 review round 2): this used to fall back to `row.get("file")` when
    `raw_file` was absent — a baseline captured AFTER a rewrite already ran (i.e. the
    wrong snapshot) would then silently build seg(S) from already-repo-relative paths
    and produce a wrong table with no error. Only `raw_file` is trusted now; a baseline
    that has no row with `raw_file` at all is refused outright."""
    with open(path) as f:
        data = json.load(f)
    refs = data.get("refs", data) if isinstance(data, dict) else {}
    out = []
    for row in refs.values():
        slug = row.get("repository")
        file_ = row.get("raw_file")
        if slug and file_:
            out.append((slug, file_))
    if refs and not out:
        raise ValueError(
            f"--legacy-refs {path}: no row has both `repository` and `raw_file` — "
            f"wrong file, or a baseline captured AFTER a prior rewrite already ran")
    return out


def refs_from_live_corpus(kb):
    entities_path = os.path.join(kb, "generated", "entities.json")
    if not os.path.exists(entities_path):
        return []
    with open(entities_path) as f:
        data = json.load(f)
    items = data.values() if isinstance(data, dict) else data
    out = []
    for e in items:
        code = e.get("code")
        if not isinstance(code, dict):
            continue
        repo = code.get("repository") or ""
        slug = repo.split(".", 1)[1] if "." in repo else repo
        if slug and code.get("file"):
            out.append((slug, code["file"]))
    return out


def migrate(prov, seg_table):
    """Pure transform: legacy flat `{key: row}` -> `{type: {key: row}}`. Never mutates
    an input row in place."""
    shards = {}
    transformed = untransformed = 0
    for key, row in prov.items():
        row = dict(row)
        row.setdefault("verified_by", "unknown")
        file_ = row.get("file", "")
        seg = file_.split("/", 1)[0] if "/" in file_ else None
        slug = seg_table.get(seg) if seg else None
        if slug:
            row["repository"] = slug
            row["file"] = file_[len(seg) + 1:]
            transformed += 1
        else:
            untransformed += 1
        shards.setdefault(type_of(key), {})[key] = row
    return shards, {"transformed": transformed, "untransformed": untransformed,
                     "total": len(prov)}


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("kb_root")
    ap.add_argument("--legacy-refs", default=None,
                     help="pre-rewrite ref snapshot for seg(S); see module docstring")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    kb = args.kb_root
    prov_path = os.path.join(kb, "provenance.json")
    if not os.path.exists(prov_path):
        print(f"migrate_provenance: {prov_path} not found — nothing to migrate",
              file=sys.stderr)
        return 1
    with open(prov_path) as f:
        prov = json.load(f)

    refs = refs_from_legacy_json(args.legacy_refs) if args.legacy_refs else refs_from_live_corpus(kb)
    seg_table = build_seg_table(refs)

    shards, stats = migrate(prov, seg_table)

    print(f"migrate_provenance: {stats['total']} rows; "
          f"{stats['transformed']} transformed (repository derived); "
          f"{stats['untransformed']} left as-is (ambiguous/unresolvable segment, no "
          f"repository added — SPEC §4.2, evaluated at §4.3 step 4a).")
    print(f"seg(S) table ({len(seg_table)} entries): {seg_table}")

    if args.dry_run:
        print("--dry-run: no files written")
        return 0

    prov_dir = os.path.join(kb, "provenance")
    os.makedirs(prov_dir, exist_ok=True)
    for type_, rows in sorted(shards.items()):
        path = os.path.join(prov_dir, f"{type_}.yaml")
        with open(path, "w") as f:
            yaml.safe_dump(rows, f, sort_keys=True, default_flow_style=False,
                            allow_unicode=True)
        print(f"  wrote {path} ({len(rows)} rows)")

    os.remove(prov_path)
    print(f"  removed {prov_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
