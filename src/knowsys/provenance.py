#!/usr/bin/env python3
"""
provenance.py — WP-7: sharded provenance (SPEC-multiuser.md §4.2). One row per code
reference, keyed `<entity_id>` or `<entity_id>#<json-pointer>` for a nested ref, stored
in `provenance/<type>.yaml` — the entity's own type, derived from the key. The legacy
single `provenance.json` (509 keys, one file, rewritten whole on every freeze) is split
this way so two people freezing entities of different types never touch the same file
(§4.2's "shrink the merge-conflict surface" — see `scripts/migrate_provenance.py`, the
one-off migration off the old format, deleted after WP-7 lands).

A row is written ONLY when a human runs `kb freeze <id>...` after verifying that ref
against source (SPEC §4.4). `main()` below requires at least one explicit id — SPEC §6:
`kb freeze` with no argument is exit 2, not a bulk refreeze. (`cli.py`'s `cmd_freeze`
already enforces this before delegating here; the check is repeated in this module so a
direct call — tests, `python -m knowsys.provenance` — can't bypass it. The pre-WP-7 tool
refroze every code-bearing entity with no arguments; that behaviour does not survive
into `kb freeze`, SPEC §4.4.)

`kb freeze --merge`, as named in the WP-7 work-package text, is not a real flag: SPEC
§6's CLI table lists only `--by <id>` for `kb freeze`. The "two people can freeze
without clobbering" property this WP exists to deliver comes from sharding itself —
freezing an id only ever loads and rewrites that id's own `provenance/<type>.yaml`,
never a file any other type's freeze would also touch. One case is NOT conflict-free and
is worth stating rather than discovering by surprise: two people freezing the FIRST ever
entity of the same, previously-unfrozen type in a brand-new KB both create
`provenance/<type>.yaml` from nothing — an ordinary git add/add conflict, not a merge
conflict inside the file. Sharding removes the 509-key single-file surface; it does not
remove git's normal two-people-touch-the-same-new-path case.

Missing/empty `provenance/`, or a shard file that doesn't exist yet, is not a §8.6
fail-open — it's the ordinary starting state of a freshly-`kb init`ed KB (§4.1: `kb init`
scaffolds an empty, committed `provenance/`, not a populated one), and `load_all()`
returning `{}` for it is exactly correct: every ref reports `unknown` until a human
freezes it, which is the honest answer for a KB nobody has frozen anything in yet.
"""
import sys
import os
import json
import hashlib
import subprocess
import tempfile
from datetime import datetime, timezone

import yaml


SHARD_DIR = "provenance"


def kb_root():
    """KB root. SPEC §2.1: resolve_kb() is the single entry point; no module here may
    derive the KB root from `__file__`."""
    from knowsys.discover import resolve_kb
    return resolve_kb()


def load_cfg(kb):
    from knowsys.config import load_config
    return load_config(kb)


def slug_of(code):
    from knowsys.config import slug_of as _slug_of
    return _slug_of(code)


def repo_root_for(config, code):
    """Checkout root for a ref's `code.repository`, or None if unmapped (SPEC §1.3)."""
    return config.resolve_repo_path(slug_of(code))


def rev_reader_for(config, code):
    """A drift.RevReader when the ref's repo pins a `rev` (kb.local.yaml / env
    KB_REPO_<SLUG>_REV) — freeze then hashes/anchors the blob at that rev, not the
    working tree. None = working tree (unchanged behaviour)."""
    from knowsys import drift
    root = repo_root_for(config, code)
    if root is None:
        return None
    rev = drift.repo_rev(config, slug_of(code))
    return drift.rev_reader(root, rev) if rev else None


def load_entities(kb):
    with open(os.path.join(kb, "generated", "entities.json")) as f:
        data = json.load(f)
    return list(data.values()) if isinstance(data, dict) else data


def git(args, cwd):
    return subprocess.run(["git", "-C", cwd] + args, capture_output=True, text=True)


def read_lines(root, code_file, cache, reader=None):
    """Cached line list for a repo-relative path under `root`; None if unreadable.
    With a `reader` (pinned rev), lines come from the blob at that rev."""
    key = (root, code_file, reader.sha if reader else None)
    if key in cache:
        return cache[key]
    if reader is not None:
        data = reader.read_path(reader.path_of(code_file))
        cache[key] = (data.decode("utf-8", errors="replace").splitlines()
                      if data is not None else None)
        return cache[key]
    absf = os.path.join(root, code_file)
    try:
        with open(absf, encoding="utf-8", errors="replace") as f:
            cache[key] = f.read().splitlines()
    except OSError:
        cache[key] = None
    return cache[key]


def normalize_span(lines, line, end_line):
    """Whitespace-normalized text of the documented line range, 1-indexed and inclusive
    (SPEC §4.2 `anchor_hash`)."""
    if not lines or not line or line > len(lines):
        return None
    end = min(end_line or line, len(lines))
    if end < line:
        end = line
    span = [l.strip() for l in lines[line - 1:end]]
    return "\n".join(span)


def anchor_for(root, code, cache, reader=None):
    """{anchor_line, anchor_span, anchor_hash, anchor_preview} for a code ref, or {} if
    unavailable (SPEC §4.2)."""
    line = code.get("line")
    if not line:
        return {}
    lines = read_lines(root, code.get("file"), cache, reader)
    text = normalize_span(lines, line, code.get("endLine"))
    if text is None:
        return {}
    return {
        "anchor_line": line,
        "anchor_span": (code.get("endLine") or line) - line + 1,
        "anchor_hash": hashlib.sha256(text.encode()).hexdigest()[:16],
        "anchor_preview": text.splitlines()[0][:100] if text.splitlines() else "",
    }


def hash_source(root, code_file, cache, reader=None):
    """Return {file, hash, hash_kind, commit} for a repo-relative path under `root`, or
    None if the file is missing. `hash_kind` is `git-blob` inside a git checkout (also
    catches uncommitted edits), else `sha256` of raw bytes (SPEC §4.2). Cached per
    (root, file). With a `reader` (pinned rev) the blob at that rev is hashed and
    `commit` is the rev's SHA; the working tree is not read."""
    key = (root, code_file, reader.sha if reader else None)
    if key in cache:
        return cache[key]
    if reader is not None:
        from knowsys.drift import whole_file_hash
        data = reader.read_path(reader.path_of(code_file))
        cache[key] = None if data is None else {
            "file": code_file, "hash": whole_file_hash(data, "git-blob"),
            "hash_kind": "git-blob", "commit": reader.sha}
        return cache[key]
    absf = os.path.join(root, code_file)
    if not os.path.exists(absf):
        cache[key] = None
        return None
    top = git(["rev-parse", "--show-toplevel"], os.path.dirname(absf))
    if top.returncode == 0 and top.stdout.strip():
        gitroot = top.stdout.strip()
        rel = os.path.relpath(absf, gitroot)
        ho = git(["hash-object", "--", rel], gitroot)
        if ho.returncode == 0 and ho.stdout.strip():
            commit = git(["rev-parse", "HEAD"], gitroot).stdout.strip() or None
            res = {"file": code_file, "hash": ho.stdout.strip(),
                   "hash_kind": "git-blob", "commit": commit}
            cache[key] = res
            return res
    with open(absf, "rb") as f:
        res = {"file": code_file, "hash": hashlib.sha256(f.read()).hexdigest(),
               "hash_kind": "sha256", "commit": None}
    cache[key] = res
    return res


# ---------------------------------------------------------------------------
# Code-ref extraction, including nested refs (SPEC §4.2 rev 2, B1 — WP-7 review round 2).
#
# A provenance key is `<entity_id>` for the entity's own top-level `code:`, or
# `<entity_id>#<json-pointer>` for a `code:` ref nested inside `steps`, `panels` and
# similar. Before this fix `kb freeze` and `kb drift` only ever looked at
# `entity.get("code")` — the nested-ref half of the key format existed in name only:
# nothing could freeze one, nothing could even list one as `unknown`. A KB whose flows
# carry `code:` under `steps`/`panels` without lifting them to standalone entities (the KB
# this was developed against happens not to — `index.py` lifts every step to its own
# `step.*` entity — but the base is public and must not assume every KB does the same)
# would silently lose that
# ref's coverage: it would not appear in `kb drift` at all, the exact "shrunken
# denominator prints green" failure §3.3 exists to catch elsewhere.
# ---------------------------------------------------------------------------

def nested_code_refs(entity):
    """`{json_pointer: code_dict}` for every `code:` ref found ANYWHERE below the
    entity's top level (e.g. inside `steps`, `panels`) — the top-level `code:`, if any,
    is deliberately excluded here; callers that want it use `entity.get("code")`
    directly, matching the plain-id half of the key scheme. `json_pointer` is the RFC
    6901 pointer to the `code:` value itself, e.g. `/steps/2/code` — the exact spelling
    SPEC §4.2 uses in `flow.checkout#/steps/2/code`."""
    out = {}

    def walk(obj, path):
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k == "code" and isinstance(v, dict) and v.get("file") and path:
                    out["/" + "/".join(path + [k])] = v
                walk(v, path + [k])
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                walk(v, path + [str(i)])

    for k, v in entity.items():
        if k == "code":
            continue  # the top-level ref: not this function's population
        walk(v, [k])
    return out


def _split_key(key):
    """`<entity_id>` -> (entity_id, None); `<entity_id>#<pointer>` -> (entity_id, pointer)."""
    if "#" in key:
        eid, ptr = key.split("#", 1)
        return eid, ptr
    return key, None


def code_ref_for_key(entity, pointer):
    """The `code:` dict a freeze/drift key resolves to: `entity["code"]` when
    `pointer` is None, else the nested ref at that JSON pointer (or None if the
    pointer no longer resolves to anything — SPEC §4.2's positional-key caveat: a
    pointer that no longer exists at all is a stronger case than the one already
    described there, and is reported to the caller as such rather than silently
    dropped)."""
    if pointer is None:
        code = entity.get("code")
        return code if isinstance(code, dict) else None
    return nested_code_refs(entity).get(pointer)


# ---------------------------------------------------------------------------
# Sharded storage (SPEC §4.2): one committed YAML file per entity type under
# `<kb_root>/provenance/`.
# ---------------------------------------------------------------------------

def type_of(key):
    """Entity type a provenance key belongs to — the shard it lives in. Works for both
    a top-level key (`service.foo`) and a nested-ref key (`flow.checkout#/steps/2/code`,
    §4.2 rev 2): the `#`-pointer half never participates, only the entity id's own type
    segment does."""
    entity_id = key.split("#", 1)[0]
    return entity_id.split(".", 1)[0] if "." in entity_id else entity_id


def shard_path(kb, type_):
    return os.path.join(kb, SHARD_DIR, f"{type_}.yaml")


def _atomic_write_yaml(path, data):
    """SPEC §8.7: write to a temp file in the same directory, then rename — a crash
    mid-write must not leave a truncated shard behind."""
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp-", suffix=".yaml")
    try:
        with os.fdopen(fd, "w") as f:
            yaml.safe_dump(data, f, sort_keys=True, default_flow_style=False,
                            allow_unicode=True)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


class ProvenanceFormatError(Exception):
    """A `provenance/<type>.yaml` shard is not a valid `key: row` mapping — corrupt YAML,
    or a YAML value that parses but isn't a dict (e.g. a list). N2 (WP-7 review round 2):
    this used to surface as a bare `yaml.YAMLError`/`ValueError` traceback out of
    `dict.update`; callers can now catch one clearly-labelled exception."""


def load_shard(kb, type_):
    path = shard_path(kb, type_)
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        try:
            data = yaml.safe_load(f)
        except yaml.YAMLError as e:
            raise ProvenanceFormatError(f"provenance shard {path} is not valid YAML: {e}") from e
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ProvenanceFormatError(
            f"provenance shard {path} must be a YAML mapping (key: row), "
            f"got {type(data).__name__}")
    return data


def save_shard(kb, type_, data):
    _atomic_write_yaml(shard_path(kb, type_), data)


def shard_types(kb):
    """Every `<type>.yaml` currently under `provenance/`."""
    d = os.path.join(kb, SHARD_DIR)
    if not os.path.isdir(d):
        return []
    return sorted(fn[:-len(".yaml")] for fn in os.listdir(d) if fn.endswith(".yaml"))


def load_all(kb):
    """The whole provenance corpus, merged: `key -> row`, across every shard."""
    out = {}
    for type_ in shard_types(kb):
        out.update(load_shard(kb, type_))
    return out


def resolve_verified_by(by_arg, kb):
    """SPEC §4.2 `verified_by`, in order: `--by <id>` on `kb freeze`, then
    `$KB_VERIFIED_BY`, then `git config user.name`. Never an email; `KB_VERIFIED_BY=
    anonymous` is an explicit supported opt-out (both are the caller's business, not
    this function's)."""
    if by_arg:
        return by_arg
    env = os.environ.get("KB_VERIFIED_BY")
    if env:
        return env
    r = git(["config", "user.name"], kb)
    if r.returncode == 0 and r.stdout.strip():
        return r.stdout.strip()
    return "unknown"


def backfill_anchors(kb, config, ents, prov):
    """Add anchor fields to still-fresh rows. Never refreezes, never re-dates — same
    shape of change as the pre-WP-7 `--backfill-anchors`: touch only rows whose file
    hash still matches what was recorded, leave `captured_at` untouched, and leave
    drifted rows flagged for a human to re-verify. `prov` is the merged (`load_all`)
    dict; only the shards a row actually changed in are rewritten."""
    cache, line_cache = {}, {}
    added = skipped_drifted = skipped_unmapped = skipped_have = 0
    touched_types = set()
    for e in ents:
        eid, code = e.get("id"), e.get("code")
        row = prov.get(eid)
        if not row or not isinstance(code, dict) or not code.get("file"):
            continue
        if row.get("anchor_hash"):
            skipped_have += 1
            continue
        root = repo_root_for(config, code)
        if root is None:
            skipped_unmapped += 1
            continue
        reader = rev_reader_for(config, code)
        info = hash_source(root, code["file"], cache, reader)
        if info is None or info["hash"] != row.get("hash"):
            skipped_drifted += 1      # leave it flagged — it needs a real re-verification
            continue
        anchor = anchor_for(root, code, line_cache, reader)
        if not anchor:
            continue
        prov[eid] = {**row, **anchor}
        touched_types.add(type_of(eid))
        added += 1
    for type_ in touched_types:
        save_shard(kb, type_, {k: v for k, v in prov.items() if type_of(k) == type_})
    print(f"backfill-anchors: added {added} anchors; {skipped_have} already had one; "
          f"{skipped_drifted} left untouched (file already drifted — re-verify, don't refreeze); "
          f"{skipped_unmapped} skipped (repo unmapped on this machine).")
    return 0


def _parse_argv(argv):
    """ids, `--by <handle>`, `--backfill-anchors` — `--by`'s value is consumed and never
    mistaken for a target id.

    S5 (WP-7 review round 2): a `--by` with no value (last token, or immediately
    followed by another `--flag`) used to silently resolve `by=None` and fall through to
    `git config user.name` — a user who explicitly typed `--by` to name an attestation
    got a DIFFERENT name instead, with exit 0. `by_missing` surfaces that case so `main()`
    can refuse it (SPEC §6.1: a missing required argument value is exit 2)."""
    ids, by, backfill, by_missing = [], None, False, False
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--backfill-anchors":
            backfill = True
        elif a == "--by":
            if i + 1 < len(argv) and not argv[i + 1].startswith("--"):
                i += 1
                by = argv[i]
            else:
                by_missing = True
        elif a.startswith("--"):
            pass  # unrecognised flag: ignore, cli.py owns validating the CLI surface
        else:
            ids.append(a)
        i += 1
    return ids, by, backfill, by_missing


def main(argv):
    kb = kb_root()
    config = load_cfg(kb)
    ents = load_entities(kb)
    targets, by_arg, backfill, by_missing = _parse_argv(argv)
    known_ids = {e.get("id") for e in ents}
    by_id = {e.get("id"): e for e in ents}

    # S5: a `--by` with a missing/swallowed value is a usage error (SPEC §6.1), not a
    # silent fall-through to `git config user.name`.
    if by_missing:
        print("provenance: --by requires a value", file=sys.stderr)
        return 2

    # S1: `--backfill-anchors` is a bulk operation over every shard, not a targeted
    # freeze. Combined with explicit ids it used to run the bulk pass and silently
    # swallow the ids the caller typed (exit 0, nothing frozen) — now a usage error.
    if backfill and targets:
        print("provenance: --backfill-anchors does not take <id> arguments (it is a "
              "bulk operation over every shard, not a targeted freeze)", file=sys.stderr)
        return 2

    prov = load_all(kb)

    if backfill:
        return backfill_anchors(kb, config, ents, prov)

    # SPEC §4.4 / §6: `kb freeze` with no argument is an error, not a shortcut.
    if not targets:
        print("provenance: at least one <id> is required (bulk refreeze is not exposed "
              "through `kb freeze` — SPEC §4.4)", file=sys.stderr)
        return 2

    # B1: a target may be a plain entity id or `<entity_id>#<json-pointer>` naming a
    # nested ref (SPEC §4.2 rev 2). "Unknown" means the entity id itself doesn't exist;
    # a plain id with a pointer that doesn't resolve to anything is reported separately.
    split = [(t, *_split_key(t)) for t in targets]
    unknown = sorted({t for t, eid, _ in split if eid not in known_ids})
    bad_pointer = []
    verified_by = resolve_verified_by(by_arg, kb)

    cache, line_cache = {}, {}
    captured = skipped_nocode = orphaned = 0
    unmapped_targets = []
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    touched = {}  # type_ -> shard dict, loaded lazily, written once at the end

    for key, eid, pointer in split:
        if eid not in known_ids:
            continue
        code = code_ref_for_key(by_id[eid], pointer)
        if pointer is not None and code is None:
            bad_pointer.append(key)
            print(f"  NO-REF {key}: pointer does not resolve to a `code:` ref in "
                  f"{eid}", file=sys.stderr)
            continue
        if pointer is not None:
            from .drift import _lifted_step_id  # local import: drift imports provenance
            lifted = _lifted_step_id(by_id[eid], pointer)
            if lifted in known_ids:
                print(f"  NOTE {key}: drift reads the lifted entity {lifted}, not this key "
                      f"— freeze {lifted} instead", file=sys.stderr)
        cfile = code.get("file") if isinstance(code, dict) else None
        if not cfile:
            skipped_nocode += 1
            continue
        root = repo_root_for(config, code)
        if root is None:
            unmapped_targets.append(key)
            print(f"  UNMAPPED {key}: code.repository not mapped on this machine "
                  f"(kb.local.yaml / KB_REPO_*) — not frozen (SPEC §6)", file=sys.stderr)
            continue
        reader = rev_reader_for(config, code)
        info = hash_source(root, cfile, cache, reader)
        if info is None:
            orphaned += 1
            print(f"  ORPHANED {key}: source file missing: {cfile}", file=sys.stderr)
            continue
        type_ = type_of(key)
        shard = touched.setdefault(type_, load_shard(kb, type_))
        # `repository` (WP-6/WP-7): the row must be self-describing so SPEC §4.3 step 4
        # can tell whether it still describes the ref its key names — see §4.2.
        shard[key] = {**info, "repository": slug_of(code),
                      **anchor_for(root, code, line_cache, reader),
                      "captured_at": now, "verified_by": verified_by}
        captured += 1

    for type_, shard in touched.items():
        save_shard(kb, type_, shard)

    print(f"kb freeze: wrote {captured} rows ({len(targets)} requested); "
          f"skipped {skipped_nocode} no-code; {len(unmapped_targets)} unmapped; "
          f"{orphaned} orphaned (file missing); {len(bad_pointer)} bad pointer.")
    if unknown:
        print(f"  WARNING: ids not in entities.json: {unknown}", file=sys.stderr)
        return 1
    if bad_pointer:
        print(f"  WARNING: pointers that don't resolve: {bad_pointer}", file=sys.stderr)
        return 1
    if unmapped_targets:
        # SPEC §6: "Freezing a ref whose repo is unmapped is exit 2, not a row." There
        # is no file to hash and no human who could have read it.
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
