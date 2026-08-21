#!/usr/bin/env python3
"""
Spec-drift check (SPEC-multiuser.md §4.6): a KB is authored against an external authoring
spec — a document set that lives outside the corpus. If that document set changes, the KB
may need re-review.

Everything about the check is KB-owned. `kb.yaml`:

    spec_baseline:
      path: ../files        # relative to the KB root; `../` is allowed here (SPEC §1.1)
      sha256: "00ff17…"     # 64 hex chars, recorded when the KB was authored

The base ships **no** baseline hash and **no** default path. `spec_baseline` absent =>
the check is skipped and says so (§8.6 exception (b), §8.8) — never a silent pass.

Skip vs setup error — the distinction this check lives or dies by:

  * no `spec_baseline:` at all  -> skipped, exit 0, prints the skip line.
  * `spec_baseline:` declared but unusable (no `path`, no `sha256`, malformed hash, the
    path does not exist, or it names a directory with no files in it) -> **exit 2**,
    setup error (§6.1). The operator asked for this check; a check that was asked for and
    could not run must not report itself as skipped, because "skipped" reads as "fine".
  * declared, ran, hash differs -> **exit 1**, a finding, not a setup error.

Hashing rule. `path` may name a single file or a directory. For a directory, every regular
file below it is hashed, ordered by its path relative to `path` (byte-wise sort of the
relative path; `os.walk`'s directory order is sorted too, so readdir order never leaks in).
For each file, in order, the digest absorbs

    <relative path>\0<size in bytes>\0<file contents>

The framing is not decoration. Concatenating contents alone made two *different* file sets
collide: `a.md="alpha"` + `sub/b.md="beta"` hashes the same as `a.md="alph"` +
`sub/b.md="abeta"` — both files edited, digest unchanged, check green. That is precisely the
"passes without verifying anything" state SPEC §9 question 2 asks about, so the framing is a
correctness requirement, not a hardening nicety. Including the path makes a pure rename drift
too (a file count cannot see one: it does not change).

Consequence, deliberately accepted: the digest is not reproducible by a `cat | sha256sum`
one-liner. The tool is the definition — `python3 -m knowsys.spec_drift` prints the digest it
computed on the `current:` line, and that is the value to record in `kb.yaml`.

Symlinks: a symlink to a file is followed and hashed (it is a file to every reader of the
spec); symlinked directories are not descended into, so a link cannot make the walk cyclic.
"""
import hashlib
import os
import sys

from knowsys.config import load_config
from knowsys.discover import CliError, resolve_kb

USAGE = "usage: python3 -m knowsys.spec_drift"

# The exact wording SPEC §6's coverage block prescribes.
SKIP_LINE = "spec drift: skipped (no spec_baseline in kb.yaml)"

_HEX = set("0123456789abcdef")


def _setup_error(msg):
    raise CliError(f"spec_baseline: {msg}", code=2)


def _base_of(target):
    """The directory relative paths are taken against: `target` itself for a directory, its
    parent for a single-file baseline (so the file contributes its own name)."""
    return target if os.path.isdir(target) else os.path.dirname(target)


def spec_files(target):
    """(abs_path, relative_path) for every regular file under `target`, ordered by relative
    path. A file target is itself the whole set. Deterministic on every filesystem: the sort
    is on the relative path string, never on readdir order."""
    base = _base_of(target)
    if os.path.isfile(target):
        found = [target]
    else:
        found = []
        for dirpath, dirnames, filenames in os.walk(target):
            dirnames.sort()
            for name in filenames:
                p = os.path.join(dirpath, name)
                if os.path.isfile(p):
                    found.append(p)
    pairs = [(p, os.path.relpath(p, base).replace(os.sep, "/")) for p in found]
    return sorted(pairs, key=lambda pr: pr[1])


def digest(files):
    """sha256 over `<rel>\\0<size>\\0<contents>` per file, in the order given. The framing
    is what stops two different file sets from colliding — see the module docstring."""
    h = hashlib.sha256()
    for p, rel in files:
        try:
            size = os.path.getsize(p)
            h.update(rel.encode("utf-8") + b"\0" + str(size).encode() + b"\0")
            with open(p, "rb") as f:
                read = 0
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
                    read += len(chunk)
            if read != size:
                # The file changed under us mid-run; a digest over a torn read is a lie.
                _setup_error(f"{p} changed while it was being hashed — re-run")
        except OSError as e:
            _setup_error(f"cannot read {p}: {e}")
    return h.hexdigest()


def resolve_baseline(kb_root, spec_baseline):
    """(abs_path, expected_sha256) for a declared `spec_baseline`, or CliError(2) if the
    declaration cannot be honoured."""
    if not isinstance(spec_baseline, dict):
        _setup_error("expected a mapping of {path, sha256}")
    path = spec_baseline.get("path")
    expected = spec_baseline.get("sha256")
    if not path or not isinstance(path, str):
        _setup_error("declared without 'path' — nothing to hash")
    if not expected or not isinstance(expected, str):
        _setup_error("declared without 'sha256' — nothing to compare against")
    expected = expected.strip().lower()
    if len(expected) != 64 or not set(expected) <= _HEX:
        _setup_error(
            f"sha256 {spec_baseline.get('sha256')!r} is not 64 hex characters. Record the "
            "full digest (the SPEC's `b0fa90d3…` is an abbreviation for the page, not a value)"
        )
    if os.path.isabs(path):
        _setup_error("path must be relative to the KB root (SPEC §8.2)")
    absolute = os.path.normpath(os.path.join(kb_root, path))
    if not os.path.exists(absolute):
        _setup_error(
            f"path '{path}' does not exist (resolved to {absolute}). This KB declared a "
            "spec-drift check; it is a setup error, not a skip"
        )
    return absolute, expected


def main(argv=None):
    argv = [] if argv is None else list(argv)
    # This command takes no flags. `--strict` used to switch warn-only off; a hash mismatch
    # is now always a finding (exit 1), so there is nothing left for it to mean. Accepting
    # it as a no-op would be worse than rejecting it: a CI that adds `--strict` would read
    # its unchanged behaviour as "already strict". §6 grants the name to `kb doctor` and
    # `kb drift` only. Unknown argument = usage error, exit 2 (§6.1).
    if argv:
        print(f"spec_drift: unexpected argument(s) {argv}\n{USAGE}", file=sys.stderr)
        return 2

    kb_root = resolve_kb()
    cfg = load_config(kb_root)

    if cfg.spec_baseline is None:
        print(SKIP_LINE)
        return 0

    target, expected = resolve_baseline(kb_root, cfg.spec_baseline)
    files = spec_files(target)
    if not files:
        _setup_error(
            f"path '{cfg.spec_baseline.get('path')}' contains no files (resolved to "
            f"{target}) — a baseline over an empty set would pass forever without checking "
            "anything"
        )
    current = digest(files)
    n = len(files)
    plural = "" if n == 1 else "s"

    if current == expected:
        print(f"spec-drift: OK ({n} file{plural}, baseline {expected[:16]}… unchanged)")
        return 0

    rel = cfg.spec_baseline.get("path")
    print("=" * 72, file=sys.stderr)
    print(f"WARNING: SPEC DRIFT DETECTED — {rel} changed since the KB was authored.",
          file=sys.stderr)
    print(f"  path    : {target} ({n} file{plural})", file=sys.stderr)
    print(f"  baseline: {expected}", file=sys.stderr)
    print(f"  current : {current}", file=sys.stderr)
    print("  Action: re-review the KB against the changed spec, then record the `current:` "
          "digest above in kb.yaml under spec_baseline.sha256.", file=sys.stderr)
    print("=" * 72, file=sys.stderr)
    return 1


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except CliError as e:
        print(f"spec_drift: error: {e}", file=sys.stderr)
        sys.exit(e.code)
