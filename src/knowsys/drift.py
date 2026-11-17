#!/usr/bin/env python3
"""
drift.py — code-drift detection: the source file an entity's `code:` ref points to may
have changed since a human froze it into provenance (SPEC-multiuser.md §4).

WP-6 rewrite: resolution no longer goes through `workspace_root` (deleted, §2.4) — every
ref resolves as `join(resolve_repo_path(code.repository), code.file)` via `kb.yaml ->
repos` + `kb.local.yaml` / `KB_REPO_<SLUG>` (§1.3), and the ten-branch status algorithm of
§4.3 is implemented here verbatim and in order (first match wins). The ad hoc status_for()
that used to live at this file's old lines 129-164 covered fresh/stale/moved/orphaned/
unknown only; this version adds `unmapped` (step 1) and `mismatched` (step 4) and is
ordered exactly as §4.3 states.

Statuses (closed set, §4.3): fresh, moved, stale, orphaned, unmapped, unknown, mismatched.
Consumers must treat an unrecognised future status as non-`fresh` (§4.3) — this module
already emits only the seven above.

Deferred, not implemented: §4.3's worst-wins entity-level aggregation (for an entity
carrying more than one code ref). §0 forbids the base from assuming a corpus's shape, so
this is not scoped to "corpora observed so far never need it" — it is an open gap, tracked
in workstreams/BACKLOG.md ("§4.3 worst-wins aggregation", WP-6 review), not asserted away
here.

Usage:
  kb drift check <id> [<id> ...] [--json]   # lazy, query-time
  kb drift scan [--json] [--strict]         # full sweep

Exit code:
  check : always 0 (informational — read statuses from the output).
  scan  : 0 by default even on drift (drift never gates a build, §6); --strict returns 1
          when any of stale/orphaned/unknown/mismatched exists. `unmapped` never gates,
          even under --strict (§4.3).
"""
import sys
import os
import json
import hashlib
import atexit
import posixpath
import re
import subprocess

from knowsys import config as config_mod
from collections import Counter


def kb_root():
    """KB root. SPEC §2.1: resolve_kb() is the single entry point; no module here may
    derive the KB root from `__file__`."""
    from knowsys.discover import resolve_kb
    return resolve_kb()


def load_cfg(kb):
    from knowsys.config import load_config
    return load_config(kb)


def load_json(path, default):
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    return default


def entity_code_refs(kb):
    """key -> its `code:` dict (or None). `key` is `<entity_id>` for a top-level ref, or
    `<entity_id>#<json-pointer>` for a ref nested inside `steps`/`panels`/similar (SPEC
    §4.2 rev 2). Nested extraction is `provenance.nested_code_refs()` — the same walk
    `kb freeze` uses to resolve a `<id>#<pointer>` target, so a ref `kb freeze` can
    freeze is exactly a ref `kb drift` can see (B1, WP-7 review round 2: previously only
    the top-level ref was listed here, so a nested ref did not appear at all, not even
    as `unknown` — the "shrunken denominator prints green" failure §3.3 warns about)."""
    from knowsys import provenance as prov_mod
    data = load_json(os.path.join(kb, "generated", "entities.json"), {})
    items = list(data.values() if isinstance(data, dict) else data)
    ids = {e.get("id") for e in items}
    out = {}
    for e in items:
        eid = e.get("id")
        code = e.get("code")
        out[eid] = code if isinstance(code, dict) else None
        for ptr, ncode in prov_mod.nested_code_refs(e).items():
            if _lifted_step_id(e, ptr) in ids:
                continue  # counted once, as the lifted `step.*` entity's top-level ref
            out[f"{eid}#{ptr}"] = ncode
    return out


def _lifted_step_id(entity, pointer):
    """`step.<flow-slug>.<step-id>` when `pointer` is `/steps/N/code` of a flow-like
    entity (the id `index.lift_steps` gives that step), else None. A provenance row
    keyed `<flow>#/steps/N/code` is ignored by drift/doctor once the lifted entity
    exists (the lifted entity's own row is the one consulted); `kb freeze` of that
    explicit key still works."""
    m = re.fullmatch(r"/steps/(\d+)/code", pointer)
    steps = entity.get("steps")
    eid = entity.get("id") or ""
    if entity.get("type") != "flow":  # index.lift_steps only lifts flow steps
        return None
    if not m or not isinstance(steps, list) or "." not in eid or int(m.group(1)) >= len(steps):
        return None
    step = steps[int(m.group(1))]
    sid = step.get("id") if isinstance(step, dict) else None
    return f"step.{eid.split('.', 1)[1]}.{sid}" if sid is not None else None


def read_bytes(path):
    """Bytes at `path`, or None if unreadable (permissions, device node, ...). A missing
    file is `orphaned` before this is ever called (§4.3 step 2); this is only the
    "bytes cannot be read" case (§4.3, the genuine skip after step 4)."""
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


class RevReader:
    """Reads blobs of one repo at one pinned git revision (`rev` in kb.local.yaml or
    `KB_REPO_<SLUG>_REV`) instead of the working tree. One long-lived
    `git cat-file --batch` process per (root, rev), so a drift scan over ~1k refs does
    not spawn git per ref. Paths are the same repo-relative `code.file` strings,
    resolved against the checkout root's position inside its git repository."""

    def __init__(self, root, rev):
        from knowsys.discover import CliError
        self.root, self.rev = root, rev

        def g(*args):
            p = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True)
            return p.stdout.strip() if p.returncode == 0 else None

        sha = g("rev-parse", "--verify", "--quiet", rev + "^{commit}")
        if not sha:
            raise CliError(f"cannot resolve rev '{rev}' in git checkout {root}", code=2)
        self.sha = sha
        self.prefix = g("rev-parse", "--show-prefix") or ""
        self.date = g("log", "-1", "--format=%cI", sha) or "?"
        self._proc = None
        self._cache = {}

    def path_of(self, file):
        """Repo-root-relative normalised path for a ref's `file`, or None if it escapes
        the repository (no blob can exist there)."""
        p = posixpath.normpath(posixpath.join(self.prefix, file))
        if p == ".." or p.startswith("../") or p.startswith("/"):
            return None
        return p

    def read_path(self, path):
        """Blob bytes of `path` (from path_of) at the rev, or None if no such file."""
        if path is None or "\n" in path:
            return None
        if path in self._cache:
            return self._cache[path]
        if self._proc is None:
            self._proc = subprocess.Popen(
                ["git", "-C", self.root, "cat-file", "--batch", "--follow-symlinks"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self._proc.stdin.write(f"{self.sha}:{path}\n".encode())
        self._proc.stdin.flush()
        header = self._proc.stdout.readline().decode(errors="replace").split()
        data = None
        size = None
        if len(header) == 3 and header[2].isdigit():      # <oid> <type> <size>
            size = int(header[2])
        elif len(header) == 2 and header[1].isdigit():    # dangling/loop/notdir/symlink
            size = int(header[1])
        if size is not None:
            body = self._proc.stdout.read(size)
            self._proc.stdout.read(1)  # trailing LF
            if len(header) == 3 and header[1] == "blob":
                data = body
        self._cache[path] = data
        return data

    def close(self):
        if self._proc is not None:
            try:
                self._proc.stdin.close()
                self._proc.wait(timeout=5)
            except Exception:
                self._proc.kill()
            self._proc = None


_REV_READERS = {}


def rev_reader(root, rev):
    """Cached RevReader for (root, rev). Raises CliError(2) if `rev` does not resolve."""
    key = (os.path.realpath(root), rev)
    r = _REV_READERS.get(key)
    if r is None:
        r = _REV_READERS[key] = RevReader(root, rev)
    return r


@atexit.register
def _close_rev_readers():
    for r in _REV_READERS.values():
        r.close()


repo_rev = config_mod.repo_rev


def whole_file_hash(data, hash_kind):
    """§4.3: 'step 5 recomputes in row.hash_kind, and that is always possible' — git-blob
    is a pure function of the bytes (sha1("blob " + len + "\\0" + bytes), what `git
    hash-object` computes), needing no repository at all. Never substitute the other kind."""
    if hash_kind == "git-blob":
        header = ("blob %d\0" % len(data)).encode()
        return hashlib.sha1(header + data).hexdigest()
    if hash_kind == "sha256":
        return hashlib.sha256(data).hexdigest()
    return None  # unrecognised hash_kind: caller treats as "cannot recompute"


def read_lines(data):
    return data.decode("utf-8", errors="replace").splitlines()


def span_hash(lines, line, span_len):
    """Whitespace-normalised hash of `span_len` lines starting at 1-indexed `line`."""
    if not lines or not line or line > len(lines):
        return None
    chunk = [l.strip() for l in lines[line - 1:line - 1 + span_len]]
    if not chunk:
        return None
    return hashlib.sha256("\n".join(chunk).encode()).hexdigest()[:16]


def locate_anchor(lines, want, span_len):
    """First 1-indexed line whose span hashes to `want` (§4.3 step 9: lowest match wins,
    deterministic tie-break), else None."""
    if not lines:
        return None
    for i in range(1, len(lines) - span_len + 2):
        if span_hash(lines, i, span_len) == want:
            return i
    return None


def provenance_status(eid, code, row):
    """Checkout-independent read of a ref's provenance row: only §4.3 steps 3 (`unknown`)
    and 4a/4b (`mismatched` by slug string comparison) — the sub-steps the spec calls out
    as "decidable without checkout" (§4.3 step 4b: "Slugs are compared as strings; no path
    resolution is involved, so an unmapped or nonexistent slug in the row is still
    decidable"). Returns `None` when neither applies (no row-level verdict — the ref may
    still turn out `fresh`/`stale`/`moved`/`orphaned`/`mismatched-by-4c`, all of which
    need a mapped checkout and are `status_for()`'s job, unchanged).

    Exists because `status_for()`'s step 1 (`unmapped`) short-circuits before step 3, so
    on a machine with zero repos mapped every ref reports `unmapped` regardless of
    whether a provenance row exists for it — `kb doctor`'s coverage/warning counts must
    NOT depend on that (wave D review B1): they answer "is this ref attested", which the
    row and the ref's own `repository`/`file` spelling can answer on their own."""
    if not code or not code.get("file"):
        return None
    slug = config_mod.slug_of(code)
    if row is None:
        return {"id": eid, "file": code["file"], "status": "unknown"}
    row_repo = row.get("repository")
    if row_repo is None:
        # step 4a: legacy row predating `repository` — cannot be evaluated at all here,
        # not even by 4b/4c. Not a verdict either way.
        return None
    if row_repo != slug:
        return {"id": eid, "file": code["file"], "status": "mismatched",
                "detail": "row.repository != code.repository"}
    if not row.get("file"):
        return {"id": eid, "file": code["file"], "status": "mismatched",
                "detail": "row has no file"}
    return None


def status_for(eid, code, config, row, resolved_root=None):
    """Resolve + evaluate one ref. `resolved_root` lets callers pin the checkout root
    (used by step 4c below); normally derived from config.resolve_repo_path()."""
    if not code or not code.get("file"):
        return {"id": eid, "status": "no-code", "file": None}

    slug = config_mod.slug_of(code)
    root = resolved_root if resolved_root is not None else config.resolve_repo_path(slug)
    mapped = root is not None

    # Pinned rev (kb.local.yaml `rev` / KB_REPO_<SLUG>_REV): every file read below —
    # existence, bytes, hash, anchor — comes from the git blob at that rev, never the
    # working tree. No rev: the working tree, exactly as before.
    rev = repo_rev(config, slug) if mapped else None
    if rev:
        reader = rev_reader(root, rev)
        norm, read = reader.path_of, reader.read_path

        def exists(p):
            return reader.read_path(p) is not None
    else:
        def norm(f):
            return os.path.realpath(os.path.join(root, f))
        exists, read = os.path.isfile, read_bytes

    resolved_path = None
    if mapped:
        resolved_path = norm(code["file"])

    if not mapped:
        result = {"status": "unmapped"}
    elif not exists(resolved_path):
        result = {"status": "orphaned"}
    elif row is None:
        result = {"status": "unknown"}
    else:
        row_repo = row.get("repository")
        mismatched = None
        step4_skipped = row_repo is None
        if row_repo is not None:  # 4a: no `repository` on the row -> cannot evaluate, fall through
            if row_repo != slug:
                mismatched = "row.repository != code.repository"
            elif not row.get("file"):
                mismatched = "row has no file"
            else:
                row_resolved = norm(row["file"])
                if row_resolved != resolved_path:
                    mismatched = "row describes a different file"
        if mismatched:
            result = {"status": "mismatched", "detail": mismatched}
        else:
            result = _status_from_step5(code, row, resolved_path, read)
        # §4.3 step 4a is a deliberate fail-open (§8.6 exc. (f)): a row predating §4.2's
        # `repository` field cannot be checked for rebinding at all. §8.8 rule (f)
        # requires the skipped count to be printed, not just silently fallen through.
        if step4_skipped:
            result["step4_skipped"] = True

    return {"id": eid, "file": code["file"], **result}


def _status_from_step5(code, row, resolved_path, read=read_bytes):
    data = read(resolved_path)
    if data is not None:
        cur_hash = whole_file_hash(data, row.get("hash_kind"))
        if cur_hash is not None and cur_hash == row.get("hash"):
            return {"status": "fresh"}

    if not code.get("line"):
        detail = "file unreadable — file-level check skipped" if data is None else "file changed"
        return {"status": "stale", "detail": detail}

    if not row.get("anchor_hash"):
        return {"status": "stale", "detail": "no anchor in baseline — re-capture"}

    if data is None:
        return {"status": "stale", "detail": "file unreadable — file-level check skipped"}

    lines = read_lines(data)
    span_len = row.get("anchor_span") or 1
    want = row.get("anchor_hash")

    if span_hash(lines, row.get("anchor_line"), span_len) == want:
        return {"status": "fresh"}

    found = locate_anchor(lines, want, span_len)
    if found:
        return {"status": "moved", "line": code.get("line"), "now_at_line": found,
                "detail": f"documented lines moved {code.get('line')} -> {found}"}

    return {"status": "stale", "line": code.get("line"),
            "detail": "documented lines changed or removed"}


def rev_baselines(config):
    """`baseline:   <slug>@<rev> = <sha> (<commit date>)` for each mapped repo with a
    pinned rev. Raises CliError(2) when a pinned rev does not resolve."""
    out = []
    for slug in sorted(getattr(config, "repos", {}) or {}):
        rev = repo_rev(config, slug)
        root = config.resolve_repo_path(slug)
        if not rev or root is None:
            continue
        r = rev_reader(root, rev)
        out.append(f"baseline:   {slug}@{rev} = {r.sha} ({r.date})")
    return out


BASELINE_MAX_AGE_DAYS = 7  # env KB_BASELINE_MAX_AGE_DAYS overrides


def baseline_age_warnings(config, now=None):
    """One warning per pinned repo whose rev commit is older than the threshold.

    `fresh` only means "matches the code at the pinned rev". A rev pinned to a SHA, or
    a symbolic rev like `origin/master` that nobody has fetched for weeks, silently
    keeps every ref `fresh` while the real code moves on. The warning names the age so
    the reader knows what `fresh` is relative to. A rev that does not resolve is
    skipped, never raised: it is reported where it matters (rev_baselines, status_for),
    and an unrelated repo's bad rev must not discard `kb query --drift` statuses."""
    from datetime import datetime, timezone
    from knowsys.discover import CliError
    try:
        max_days = float(os.environ.get("KB_BASELINE_MAX_AGE_DAYS", BASELINE_MAX_AGE_DAYS))
    except ValueError:
        max_days = BASELINE_MAX_AGE_DAYS
    now = now or datetime.now(timezone.utc)
    out = []
    for slug in sorted(getattr(config, "repos", {}) or {}):
        rev = repo_rev(config, slug)
        root = config.resolve_repo_path(slug)
        if not rev or root is None:
            continue
        try:
            r = rev_reader(root, rev)
        except CliError:
            continue
        try:
            age = (now - datetime.fromisoformat(r.date)).total_seconds() / 86400
        except (TypeError, ValueError):
            continue
        if age > max_days:
            out.append(f"warning: baseline {slug}@{rev} is {int(age)} days old ({r.date}) "
                       f"— 'fresh' is relative to that commit, not today's code; "
                       f"`git fetch` the repo or move `rev` (kb.local.yaml or "
                       f"{config_mod.slug_to_env(slug)}_REV)")
    return out


def main(argv):
    if not argv or argv[0] not in ("check", "scan"):
        print(__doc__)
        return 2
    cmd, rest = argv[0], argv[1:]
    as_json = "--json" in rest
    strict = "--strict" in rest
    ids = [a for a in rest if not a.startswith("--")]

    kb = kb_root()
    config = load_cfg(kb)
    # S3 fix: `entity_code_refs()` used to default a missing generated/entities.json to
    # `{}` — indistinguishable from "a KB with zero code-bearing entities". `kb drift
    # scan --strict` on a KB nobody has `kb build`-ed then prints `refs: 0 mapped / 0
    # total` and exits 0: the "shrunken denominator prints green" failure §3.3 warns
    # about, landed in the everyday command. A missing build artifact is a setup error
    # (§6.1), not an empty corpus.
    entities_path = os.path.join(kb, "generated", "entities.json")
    if not os.path.exists(entities_path):
        print(f"kb drift: {entities_path} does not exist — run `kb build` first",
              file=sys.stderr)
        return 2
    code_refs = entity_code_refs(kb)
    # WP-7: provenance is sharded under provenance/<type>.yaml (SPEC §4.2), not a single
    # provenance.json — provenance.load_all() is the stable accessor; call that instead
    # of reading the old path directly.
    from knowsys import provenance as prov_mod
    prov = prov_mod.load_all(kb)

    if cmd == "check":
        if not ids:
            print("check needs at least one <id>", file=sys.stderr)
            return 2
        targets = ids
    else:
        targets = sorted(i for i, c in code_refs.items() if c and c.get("file"))

    from knowsys.discover import CliError
    try:
        baselines = rev_baselines(config)
        age_warnings = baseline_age_warnings(config)
        results = [status_for(i, code_refs.get(i), config, prov.get(i)) for i in targets]
    except CliError as e:
        print(f"kb drift: {e}", file=sys.stderr)
        return e.code

    # Which code each pinned repo was read at, and how old it is. Only printed when a
    # rev is pinned, so unpinned output is byte-for-byte unchanged.
    for line in baselines:
        print(line, file=sys.stderr if as_json else sys.stdout)
    for line in age_warnings:
        print(line, file=sys.stderr)

    if as_json:
        print(json.dumps(results, indent=2))

    counts = Counter(r["status"] for r in results)
    n_code = sum(1 for r in results if r["status"] not in ("no-code",))
    # `moved` is not drift (documented code intact, only the line number shifted);
    # `unmapped` is never drift (§4.3: "never fails a build ... never promoted to an
    # error by --strict"). stale/orphaned/unknown/mismatched are the drift set.
    drift = [r for r in results if r["status"] in ("stale", "orphaned", "unknown", "mismatched")]
    moved = [r for r in results if r["status"] == "moved"]
    unmapped = [r for r in results if r["status"] == "unmapped"]
    mapped_n = n_code - len(unmapped)
    step4_skipped = sum(1 for r in results if r.get("step4_skipped"))

    if not as_json:
        # §6 / §8.8: every silently-skippable check prints its own coverage as a number.
        print(f"refs:       {mapped_n} mapped / {n_code} total")
        print(f"step 4:     {step4_skipped} refs unverifiable (legacy rows without "
              f"repository)   # §4.3 4a")
        print(
            f"code-drift: {counts.get('fresh', 0)} fresh, {counts.get('moved', 0)} moved, "
            f"{counts.get('stale', 0)} stale, {counts.get('orphaned', 0)} orphaned, "
            f"{counts.get('unknown', 0)} unknown, {counts.get('mismatched', 0)} mismatched, "
            f"{len(unmapped)} unmapped"
        )
        for r in drift:
            detail = f"  ({r['detail']})" if r.get("detail") else ""
            print(f"  {r['status'].upper():10} {r['id']}  <- {r['file']}{detail}")
        for r in moved:
            print(f"  MOVED      {r['id']}  <- {r['file']}:{r.get('line')} -> :{r.get('now_at_line')}")
        if unmapped:
            print(f"  {len(unmapped)} unmapped (repo not mapped on this machine; not an error)")

    if cmd == "scan" and drift and strict:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
