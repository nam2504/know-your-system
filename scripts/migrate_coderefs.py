#!/usr/bin/env python3
"""
scripts/migrate_coderefs.py — WP-6 one-off migration: rewrite every `code.file` from the
deleted workspace-relative form to the repo-relative form (SPEC-multiuser.md §3.1/§4.2),
with the two-command capture/verify safety net SPEC §3.3 requires. Deleted after WP-6
lands (same lifecycle rule §4.2 gives the WP-7 migration script).

  migrate_coderefs.py capture <baseline.json>   # run BEFORE rewrite, on pre-WP-6 code
  migrate_coderefs.py rewrite                   # strip the leading repo segment from code.file
  migrate_coderefs.py verify  <baseline.json>   # run AFTER rewrite, against the baseline

*** Disclosed deviation from SPEC §3.3 (report this in every WP-6 status; corrected after
review round 2 — the KB root IS a git repo, the earlier claim that it wasn't wasn't this
script's mistake but it shipped in this docstring and had to be fixed here too) ***

`<kb_root>` (the KB corpus directory) is itself a git repo. §3.3's `tree_clean`
scope is `entities/` + `provenance*`, and the two halves are NOT symmetric here:

  - `entities/` is gitignored by this KB's own `.gitignore` — a prior, unrelated decision
    (dated before WP-6) to keep authored YAML out of version control. Git cannot observe
    it at all, so the `git status --porcelain -uno` half of the gate is structurally blind
    to the one directory this script actually rewrites. Two VCS-free substitutes cover
    that half instead:
      1. Gate 1 (§3.3, unchanged in spirit) already refuses `capture` on an
         already-rewritten tree as a side effect: `seg(S)` is observed from the CURRENT
         corpus, so on a rewritten tree it no longer names a real checkout directory and
         `realpath(join(workspace_root, seg(S)))` stops matching
         `realpath(resolve_repo_path(S))` — capture exits 2.
      2. `verify` additionally requires, per ref, that the CURRENT `code.file` no longer
         starts with the legacy segment recorded for it in the baseline — the direct
         equivalent of "the baseline predates the commit under verification" for a
         directory git cannot see.
  - `provenance.json` IS tracked, so `tree_clean` is checked there for real via `git
    status --porcelain -uno`. It is implemented as a WARNING rather than a hard exit 2,
    for a reason specific to this script rather than a general relaxation of §3.3: this
    script never writes to `provenance.json` (§4.2, WP-7's job) — the invariant a
    tree_clean gate on `provenance.json` protects (`capture` reading a state a previous
    run of THIS script left dirty) cannot occur here. Dirt on `provenance.json` at
    capture time is therefore always pre-existing, unrelated concurrent work (confirmed:
    it was already dirty before this WP started), not evidence of a capture-after-rewrite
    race — hard-blocking it would refuse a correct migration for a risk this script does
    not carry. The finding is still surfaced, by name, so an operator can judge it.

Everything else in §3.3 is implemented as specified: enumeration (top-level `code:` +
every nested `code:` keyed `<entity_id>#<json-pointer>`, exactly as §4.2 keys a provenance
row), the mapped-repos precondition (exit 2), Gate 1/Gate 2, the Tier 1 / Tier 2 per-ref
tuple comparison, the exists() table, and `verified_refs / total_refs` coverage reporting
with Tier 1/Tier 2 counted separately plus the pre-existing-breakage exclusion count.

Never touches provenance.json (WP-7's job, SPEC §4.2) — Tier 1's hash/anchor_hash/
anchor_line are read from the SAME provenance.json on both sides of `verify`, so they are
equal by construction unless this script itself wrote to provenance.json as a side effect
(it never does); that is what makes them a regression detector on this script, not on the
rewrite's correctness (SPEC §3.3).
"""
import sys
import os
import re
import json
import glob
import subprocess
from datetime import datetime, timezone

import yaml


def resolve_kb():
    from knowsys.discover import resolve_kb as _resolve
    return _resolve()


def load_config(kb):
    from knowsys.config import load_config as _load
    return _load(kb)


# ---------------------------------------------------------------------------
# Enumeration (SPEC §3.3: "enumeration is normative, and is not the old tool's
# notion of a ref" — read straight from the authored corpus, keyed exactly as
# §4.2 keys a provenance row).
# ---------------------------------------------------------------------------

def _is_code_ref(v):
    return isinstance(v, dict) and "repository" in v and "file" in v


def _find_nested_code_refs(node, pointer):
    """Yield (json_pointer, code_dict) for every `code:` mapping found under `node` at
    any depth, `pointer` accumulating the JSON-pointer path from the entity root (S1
    fix: this used to be hard-coded to `type == flow` + `steps[]` only, which would
    silently miss — and silently shrink the §3.3 denominator for — any other nested
    shape, e.g. dashboard `panels[].code`)."""
    if isinstance(node, dict):
        for k, v in node.items():
            child = f"{pointer}/{k}"
            if k == "code" and _is_code_ref(v):
                yield child, v
            else:
                yield from _find_nested_code_refs(v, child)
    elif isinstance(node, list):
        for i, item in enumerate(node):
            yield from _find_nested_code_refs(item, f"{pointer}/{i}")


def enumerate_refs(kb):
    """{ref_key: {"entity_id", "code", "source_file"}} for every entity's top-level
    `code:`, keyed by entity id, plus every `code:` nested anywhere else in the entity's
    document (steps, panels, or anything a future schema adds), keyed
    `<entity_id>#<json-pointer>` exactly as SPEC §4.2 keys a provenance row."""
    refs = {}
    for path in sorted(glob.glob(os.path.join(kb, "entities", "**", "*.yaml"), recursive=True)):
        with open(path) as f:
            data = yaml.safe_load(f)
        if not data:
            continue
        eid = data.get("id")
        if not eid:
            continue
        top_code = data.get("code")
        if _is_code_ref(top_code):
            refs[eid] = {"entity_id": eid, "code": top_code, "source_file": path}
        for k, v in data.items():
            if k in ("id", "code"):
                continue  # top-level `code:` already handled above with no pointer suffix
            for pointer, code in _find_nested_code_refs(v, f"/{k}"):
                refs[f"{eid}#{pointer}"] = {"entity_id": eid, "code": code, "source_file": path}

        # S2 compatibility shim, not part of the ref's identity: knowsys.index (the base,
        # not this script) lifts each flow step into its own top-level entity
        # `step.<flowslug>.<stepid>` for graph/query purposes, and the pre-WP-6 freeze
        # tool captured provenance keyed under THAT id — one row per step, never under
        # the JSON-pointer key this enumeration uses. Both are real keys the corpus
        # carries for the same 216 refs today; without recording the alternate key here,
        # Tier classification (cmd_capture) can never find those 216 existing rows and
        # silently treats every one of them as "never frozen".
        steps = data.get("steps")
        if isinstance(steps, list) and "." in eid:
            flow_slug = eid.split(".", 1)[1]
            for i, step in enumerate(steps):
                if not isinstance(step, dict):
                    continue
                sid = step.get("id")
                pointer_key = f"{eid}#/steps/{i}/code"
                if sid and pointer_key in refs:
                    refs[pointer_key]["legacy_provenance_key"] = f"step.{flow_slug}.{sid}"
    return refs


def compute_seg_table(refs):
    """§4.2's segment->slug table, observed from the corpus (never from the repo map).
    Returns (table, ambiguous) where `table[slug]` is the single observed first path
    segment for that slug, and `ambiguous` lists slugs where the corpus disagrees with
    itself (|seg(S)| != 1) — those refs cannot be transformed (§4.2)."""
    seg_sets = {}
    for ref in refs.values():
        code = ref["code"]
        repo, file_ = code.get("repository"), code.get("file")
        if not repo or "." not in repo or not isinstance(file_, str) or "/" not in file_:
            continue
        slug = repo.split(".", 1)[1]
        seg_sets.setdefault(slug, set()).add(file_.split("/", 1)[0])
    table, ambiguous = {}, {}
    for slug, segs in seg_sets.items():
        if len(segs) == 1:
            table[slug] = next(iter(segs))
        else:
            ambiguous[slug] = sorted(segs)
    # a segment claimed by more than one slug is also unprocessable (§4.2, third case)
    seg_to_slugs = {}
    for slug, seg in table.items():
        seg_to_slugs.setdefault(seg, []).append(slug)
    for seg, slugs in seg_to_slugs.items():
        if len(slugs) > 1:
            for slug in slugs:
                ambiguous[slug] = [seg]
                del table[slug]
    return table, ambiguous


def referenced_slugs(refs):
    out = set()
    for ref in refs.values():
        repo = ref["code"].get("repository")
        if repo and "." in repo:
            out.add(repo.split(".", 1)[1])
    return out


def check_repos_mapped(config, slugs):
    missing = sorted(s for s in slugs if config.resolve_repo_path(s) is None)
    return missing


def _tree_clean_findings(kb):
    """§3.3 `tree_clean`, for the half of its scope git can actually see (`provenance*`
    — see module docstring). [] if the KB root isn't a git repo at all (not required by
    §1), or if `git` isn't on PATH, or if nothing under `provenance*` is dirty."""
    try:
        out = subprocess.run(["git", "-C", kb, "status", "--porcelain", "-uno"],
                              capture_output=True, text=True, check=False)
    except FileNotFoundError:
        return []
    if out.returncode != 0:
        return []  # not a git repo — nothing this half of the gate can check
    return [line[3:].strip() for line in out.stdout.splitlines()
            if line[3:].strip().startswith("provenance")]


# ---------------------------------------------------------------------------
# capture
# ---------------------------------------------------------------------------

def cmd_capture(baseline_path):
    kb = resolve_kb()
    workspace_root = os.path.dirname(os.path.dirname(kb))  # §3.1's pre-WP-6 definition,
    # legal only inside `capture` (§3.3: "workspace_root therefore appears only inside capture")
    config = load_config(kb)

    # §3.3 tree_clean, tracked half only (see module docstring for why this is a WARNING
    # here rather than the hard exit-2 §3.3 specifies for a script that DOES write the
    # scope it's checking).
    dirty = _tree_clean_findings(kb)
    if dirty:
        print(f"capture: WARNING — tracked provenance file(s) are not clean: {dirty}. "
              f"§3.3's tree_clean gate would refuse this outright; not blocking here "
              f"because this script never writes provenance.json, so this cannot be "
              f"evidence of a capture-after-rewrite race — see module docstring. "
              f"Proceeding; the baseline freezes these files' current on-disk state, "
              f"uncommitted changes included.", file=sys.stderr)

    refs = enumerate_refs(kb)
    if not refs:
        print("capture: corpus has no code refs to migrate", file=sys.stderr)
        return 2

    slugs = referenced_slugs(refs)
    missing = check_repos_mapped(config, slugs)
    if missing:
        print(f"cannot verify migration: repos {', '.join(missing)} unmapped", file=sys.stderr)
        return 2

    seg_table, ambiguous = compute_seg_table(refs)
    # S5 fix: a slug none of whose `code.file` values contain "/" (every ref is a bare
    # filename) never gets a seg_table entry at all — distinct from `ambiguous` (which
    # requires >=1 observed segment). Both are "cannot determine a single legacy
    # directory", and both must be a clean exit 2 (§6.1: setup error), never a KeyError.
    unresolvable = sorted(s for s in slugs if s not in seg_table)
    if unresolvable:
        print(f"capture: cannot determine a single legacy directory for {unresolvable} "
              f"({ {s: ambiguous.get(s, 'no segment observed — every code.file is a bare '
                    'filename with no directory') for s in unresolvable} }) — corpus spells "
              f"these ambiguously or without a leading directory", file=sys.stderr)
        return 2

    # Gate 1 — both roots must be the same directory. This also catches a `capture` run
    # on an already-rewritten tree (see module docstring, deviation note #1).
    for slug in sorted(slugs):
        seg = seg_table[slug]
        ws_path = os.path.realpath(os.path.join(workspace_root, seg))
        mapped_path = os.path.realpath(config.resolve_repo_path(slug))
        if ws_path != mapped_path:
            print(f"capture: gate 1 failed for repo '{slug}': "
                  f"workspace-relative root {ws_path} != mapped root {mapped_path} "
                  f"(observed legacy segment '{seg}/'). Refusing — either the checkout was "
                  f"renamed/duplicated, or this tree is already rewritten.", file=sys.stderr)
            return 2

    prov_path = os.path.join(kb, "provenance.json")
    prov = {}
    if os.path.exists(prov_path):
        with open(prov_path) as f:
            prov = json.load(f)

    entries = {}
    tier1 = tier2 = 0
    demoted_pre_wp7_rows = 0  # S2: see the trust check below
    for ref_key, ref in sorted(refs.items()):
        code = ref["code"]
        # S5: enumerate_refs() already filters on _is_code_ref() (both keys present), so
        # this should be unreachable — but a malformed ref must be a clean exit 2, never
        # a KeyError/traceback (§6.1: setup error).
        repo, raw_file = code.get("repository"), code.get("file")
        if not repo or "." not in repo or not raw_file:
            print(f"capture: ref {ref_key!r} has a malformed code: {code!r} "
                  f"(missing/invalid repository or file)", file=sys.stderr)
            return 2
        slug = repo.split(".", 1)[1]
        resolved_path = os.path.realpath(os.path.join(workspace_root, raw_file))
        exists = os.path.exists(resolved_path)
        entry = {
            "entity_id": ref["entity_id"],
            "repository": slug,
            "raw_file": raw_file,
            "resolved_path": resolved_path,
            "exists": exists,
        }
        # Tier 1: a trusted provenance row. SPEC §3.3 Tier 1 is scoped to rows §4.3 step
        # 4 would NOT reject as `mismatched`. Between WP-6 and WP-7 every row lacks
        # `repository` (§4.2's migration hasn't run), and step 4a declines to evaluate a
        # row like that rather than rejecting it — trusted by construction, but that is a
        # fact about *this corpus state*, not a fact this script may assume forever (S2).
        # A row that already carries `repository` IS step-4-evaluatable and this script
        # does not run the drift algorithm to clear it, so it is demoted to Tier 2 rather
        # than trusted on faith.
        #
        # Row lookup (S2 fix): a top-level ref is keyed by entity id directly. A nested
        # ref tries the JSON-pointer form first (the only form WP-7 will ever write, and
        # what §4.2 calls "nested refs have never been frozen" for shapes other than the
        # lift_steps() special case), then falls back to `legacy_provenance_key` — see
        # enumerate_refs() — because 216 of this corpus's "nested" refs WERE frozen, just
        # under the base's lifted-step id, not under a pointer key.
        if "#" not in ref_key:
            row = prov.get(ref["entity_id"])
        else:
            row = prov.get(ref_key)
            if row is None and ref.get("legacy_provenance_key"):
                row = prov.get(ref["legacy_provenance_key"])
        if row is not None and row.get("repository") is None:
            entry["hash"] = row.get("hash")
            entry["anchor_hash"] = row.get("anchor_hash")
            entry["anchor_line"] = row.get("anchor_line")
            tier1 += 1
        else:
            if row is not None and row.get("repository") is not None:
                demoted_pre_wp7_rows += 1
            tier2 += 1
        entries[ref_key] = entry

    if demoted_pre_wp7_rows:
        print(f"capture: {demoted_pre_wp7_rows} row(s) already carry `repository` "
              f"(expected zero before WP-7) — demoted to Tier 2 rather than trusted",
              file=sys.stderr)

    baseline = {
        "schema": "kb-migrate-coderefs-baseline/1",
        "captured_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "kb_root": os.path.realpath(kb),
        "workspace_root": os.path.realpath(workspace_root),
        "repo_map": {s: os.path.realpath(config.resolve_repo_path(s)) for s in sorted(slugs)},
        "total_refs": len(refs),
        "tier1_count": tier1,
        "tier2_count": tier2,
        "refs": entries,
    }
    with open(baseline_path, "w") as f:
        json.dump(baseline, f, indent=2, sort_keys=True)
        f.write("\n")

    print(f"capture: wrote baseline for {len(refs)} refs "
          f"({tier1} tier1/trusted, {tier2} tier2/unfrozen) -> {baseline_path}")
    print(f"  workspace_root: {workspace_root}")
    print(f"  repo_map: {baseline['repo_map']}")
    return 0


# ---------------------------------------------------------------------------
# rewrite
# ---------------------------------------------------------------------------

# Block style:  "repository: repository.<slug>\n<indent>file: <value>"
_BLOCK_RE = re.compile(
    r'(repository:[ \t]*repository\.(?P<slug>[a-z0-9-]+)[ \t]*\r?\n[ \t]*file:[ \t]*)'
    r'(?P<file>\S+)'
)
# Inline flow style: "repository: repository.<slug>, file: <value>"
_INLINE_RE = re.compile(
    r'(repository:[ \t]*repository\.(?P<slug>[a-z0-9-]+)[ \t]*,[ \t]*file:[ \t]*)'
    r'(?P<file>[^,}\s]+)'
)


def _make_repl(seg_table, counters):
    def repl(m):
        slug = m.group("slug")
        file_ = m.group("file")
        seg = seg_table.get(slug)
        prefix = f"{seg}/"
        if seg is None or not file_.startswith(prefix):
            counters["skipped"] += 1
            return m.group(0)
        counters["rewritten"] += 1
        return m.group(1) + file_[len(prefix):]
    return repl


def cmd_rewrite():
    kb = resolve_kb()
    refs = enumerate_refs(kb)
    seg_table, ambiguous = compute_seg_table(refs)
    if ambiguous:
        print(f"rewrite: leaving these repos in the old spelling (ambiguous seg): {ambiguous}",
              file=sys.stderr)

    counters = {"rewritten": 0, "skipped": 0}
    files_changed = 0
    files = sorted({ref["source_file"] for ref in refs.values()})
    for path in files:
        with open(path) as f:
            text = f.read()
        new_text = _BLOCK_RE.sub(_make_repl(seg_table, counters), text)
        new_text = _INLINE_RE.sub(_make_repl(seg_table, counters), new_text)
        if new_text != text:
            with open(path, "w") as f:
                f.write(new_text)
            files_changed += 1

    print(f"rewrite: {counters['rewritten']} code.file refs rewritten, "
          f"{counters['skipped']} left unchanged (unprocessable slug), "
          f"across {files_changed}/{len(files)} entity files.")
    return 0 if counters["skipped"] == 0 else 1


# ---------------------------------------------------------------------------
# verify
# ---------------------------------------------------------------------------

def cmd_verify(baseline_path):
    if not baseline_path or not os.path.isfile(baseline_path):
        print(f"verify: no baseline at {baseline_path!r}", file=sys.stderr)
        return 2
    try:
        with open(baseline_path) as f:
            baseline = json.load(f)
    except Exception as e:
        print(f"verify: baseline unparseable: {e}", file=sys.stderr)
        return 2
    if baseline.get("schema") != "kb-migrate-coderefs-baseline/1":
        print("verify: baseline has an unrecognised/missing schema tag", file=sys.stderr)
        return 2

    kb = resolve_kb()
    config = load_config(kb)
    refs_after = enumerate_refs(kb)

    base_refs = baseline["refs"]
    after_keys = set(refs_after)
    base_keys = set(base_refs)

    missing_in_baseline = sorted(after_keys - base_keys)
    if missing_in_baseline:
        print(f"verify: baseline is missing {len(missing_in_baseline)} ref(s) the corpus "
              f"enumerates now: {missing_in_baseline[:20]}"
              + (" ..." if len(missing_in_baseline) > 20 else ""), file=sys.stderr)
        return 2

    missing_in_corpus = sorted(base_keys - after_keys)  # rewrite deleted a reference: failure, not exit 2

    slugs = referenced_slugs(refs_after)
    unmapped = check_repos_mapped(config, slugs)
    if unmapped:
        print(f"cannot verify migration: repos {', '.join(unmapped)} unmapped", file=sys.stderr)
        return 2

    # Gate 2 — the repo map must not have moved between capture and verify.
    current_map = {s: os.path.realpath(config.resolve_repo_path(s)) for s in slugs}
    base_map = baseline.get("repo_map", {})
    moved = sorted(s for s in slugs if base_map.get(s) != current_map.get(s))
    if moved:
        print(f"verify: repo map moved since capture for {moved}: "
              f"baseline={ {s: base_map.get(s) for s in moved} } "
              f"now={ {s: current_map.get(s) for s in moved} }", file=sys.stderr)
        return 2

    # Deviation-note substitute #2 (module docstring): this KB carries no git, so instead
    # of "baseline commit is the parent of the commit under verification" we require,
    # directly, that the rewrite actually happened: the CURRENT code.file must no longer
    # start with the legacy segment recorded in the baseline for that exact ref.
    not_rewritten = []
    for key in sorted(after_keys & base_keys):
        legacy_prefix = base_refs[key]["raw_file"].split("/", 1)[0] + "/"
        cur_file = refs_after[key]["code"].get("file") or ""
        if cur_file.startswith(legacy_prefix):
            not_rewritten.append(key)
    if not_rewritten:
        print(f"verify: {len(not_rewritten)} ref(s) still spelled workspace-relative — "
              f"was `rewrite` run before this `verify`? e.g. {not_rewritten[:10]}", file=sys.stderr)
        return 2

    prov_path = os.path.join(kb, "provenance.json")
    prov = {}
    if os.path.exists(prov_path):
        with open(prov_path) as f:
            prov = json.load(f)

    tier1_ok = tier2_ok = 0
    excluded = []      # pre-existing breakage: not exists before AND after
    failed = []         # tuple mismatch, or rewrite lost the file
    legacy_absent = []  # exists after but not before: this machine cannot verify

    for key in sorted(after_keys & base_keys):
        base = base_refs[key]
        code = refs_after[key]["code"]
        entity_id = refs_after[key]["entity_id"]
        repo = code.get("repository") or ""
        slug = repo.split(".", 1)[1] if "." in repo else repo
        root = config.resolve_repo_path(slug)
        after_resolved = os.path.realpath(os.path.join(root, code["file"]))
        after_exists = os.path.exists(after_resolved)
        before_exists = base["exists"]

        if not before_exists and not after_exists:
            excluded.append(key)
            continue
        if not before_exists and after_exists:
            legacy_absent.append(key)
            continue
        if before_exists and not after_exists:
            failed.append((key, "rewrite lost the file (existed before, missing after)"))
            continue

        # both exist: compare the tuple
        path_ok = base["resolved_path"] == after_resolved
        if "hash" in base:  # Tier 1
            # S2 fix: same lookup order as cmd_capture — try the ref's own key first,
            # then the lift_steps() legacy id (see enumerate_refs()).
            if "#" not in key:
                row = prov.get(entity_id)
            else:
                row = prov.get(key)
                if row is None:
                    legacy_key = refs_after[key].get("legacy_provenance_key")
                    if legacy_key:
                        row = prov.get(legacy_key)
            cur_hash = row.get("hash") if row else None
            cur_anchor_hash = row.get("anchor_hash") if row else None
            cur_anchor_line = row.get("anchor_line") if row else None
            ok = (
                path_ok
                and base.get("hash") == cur_hash
                and base.get("anchor_hash") == cur_anchor_hash
                and base.get("anchor_line") == cur_anchor_line
            )
            if ok:
                tier1_ok += 1
            else:
                failed.append((key, f"tier1 tuple mismatch (path_ok={path_ok}, "
                                     f"hash {base.get('hash')!r}->{cur_hash!r})"))
        else:  # Tier 2
            if path_ok:
                tier2_ok += 1
            else:
                failed.append((key, f"tier2 resolved_path changed: "
                                     f"{base['resolved_path']!r} -> {after_resolved!r}"))

    if legacy_absent:
        print(f"verify: {len(legacy_absent)} ref(s) exist after the rewrite but did not "
              f"exist at capture time on this machine — this machine cannot verify the "
              f"migration (legacy layout absent for at least one ref): {legacy_absent[:10]}",
              file=sys.stderr)
        return 2

    verified = tier1_ok + tier2_ok
    # N4 fix: total_refs (§3.3) is the enumerated population, not however many of it
    # happened to intersect this run — `base_keys & after_keys` undercounts by exactly
    # `len(missing_in_corpus)` (already excluded above at that point, but the same
    # confusion would recur here) whenever the rewrite deleted a reference.
    total = baseline.get("total_refs", len(base_keys))
    print(f"verify: {verified}/{total} refs verified "
          f"(tier1={tier1_ok}, tier2={tier2_ok}); "
          f"{len(excluded)} excluded as pre-existing breakage; "
          f"{len(missing_in_corpus)} ref(s) present in baseline but absent from the corpus "
          f"(rewrite deleted them); {len(failed)} failed.")
    if excluded:
        print(f"  excluded (pre-existing breakage): {excluded[:10]}"
              + (" ..." if len(excluded) > 10 else ""))
    if missing_in_corpus:
        print(f"  DELETED: {missing_in_corpus[:10]}" + (" ..." if len(missing_in_corpus) > 10 else ""),
              file=sys.stderr)
    if failed:
        print("  FAILED:", file=sys.stderr)
        for key, why in failed[:20]:
            print(f"    {key}: {why}", file=sys.stderr)
        if len(failed) > 20:
            print(f"    ... and {len(failed) - 20} more", file=sys.stderr)

    return 1 if (failed or missing_in_corpus) else 0


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    cmd, rest = argv[0], argv[1:]
    if cmd == "capture":
        if not rest:
            print("usage: migrate_coderefs.py capture <baseline.json>", file=sys.stderr)
            return 2
        return cmd_capture(rest[0])
    if cmd == "rewrite":
        return cmd_rewrite()
    if cmd == "verify":
        if not rest:
            print("usage: migrate_coderefs.py verify <baseline.json>", file=sys.stderr)
            return 2
        return cmd_verify(rest[0])
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
