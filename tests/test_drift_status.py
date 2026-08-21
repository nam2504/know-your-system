"""
knowsys.drift.status_for() — one synthetic fixture per SPEC §4.3 branch (S1, WP-6 review
round 2). test_drift_anchor.py already covers branches 5/8/9/10 end to end against a real
frozen row; this file covers the branches that had ZERO coverage anywhere, including
`mismatched` (4b/4c) — a status that fires 0 times on the real corpus today and is
explicitly marked `synthetic` for exactly that reason.

Branch map (§4.3, first match wins). N6 (WP-6 review round 2, closed in WP-7): the
previous revision of this docstring and its test names mislabelled 4a/4b — genuine 4a is
NOT a `mismatched` case at all, it is the fail-open that makes 4a/4b/4c reachable in the
first place, and it had no dedicated test asserting `step4_skipped`. Fixed below.
  1  unmapped     — repo not resolvable on this machine
  2  orphaned     — resolvable root, file missing
  3  unknown      — file present, no provenance row
  4a (not mismatched) — row has no `repository` (legacy row) -> step 4 declines to
                   evaluate, falls through to step 5+; `step4_skipped` is set
  4b mismatched   — row.repository != code.repository's slug, OR row has repository but
                   no file (SPEC §4.2/§4.3 bundle both under 4b)
  4c mismatched   — slugs agree, resolved paths differ
  5  fresh        — whole-file hash matches (short-circuits before ANY anchor read)
  6  stale        — file-granularity ref (no `line`), file changed
  7  stale        — line-scoped ref, row has no anchor_hash (legacy row)

No corpus, no KB fixture — status_for() takes `resolved_root` directly.
"""
import hashlib
import os

from knowsys import drift as ccd


class _Cfg:
    """Minimal stand-in for knowsys.config.Config — only resolve_repo_path() is used."""

    def __init__(self, root):
        self._root = root

    def resolve_repo_path(self, slug):
        return self._root


def _code(file="a.txt", line=None, endLine=None):
    c = {"repository": "repository.repo", "file": file}
    if line is not None:
        c["line"] = line
    if endLine is not None:
        c["endLine"] = endLine
    return c


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def test_branch1_unmapped(tmp_path):
    got = ccd.status_for("e", _code(line=1), _Cfg(None), row=None)
    assert got["status"] == "unmapped"


def test_branch2_orphaned(tmp_path):
    got = ccd.status_for("e", _code(file="missing.txt", line=1), _Cfg(str(tmp_path)), row=None)
    assert got["status"] == "orphaned"


def test_branch3_unknown(tmp_path):
    (tmp_path / "a.txt").write_bytes(b"hello\n")
    got = ccd.status_for("e", _code(line=1), _Cfg(str(tmp_path)), row=None)
    assert got["status"] == "unknown"


def test_branch4a_legacy_row_no_repository_falls_through(tmp_path):
    """The GENUINE §4.3 step 4a: a row predating WP-7's `repository` field cannot be
    checked for rebinding at all, so step 4 declines to fire — a deliberate fail-open
    (§8.6 exc. (f)) — and evaluation falls through to step 5+. This must NOT report
    `mismatched`, and `step4_skipped` must be set so the count is visible (§8.8)."""
    data = b"unchanged\n"
    (tmp_path / "a.txt").write_bytes(data)
    row = {"repository": None, "hash": _sha256(data), "hash_kind": "sha256"}
    got = ccd.status_for("e", _code(line=1), _Cfg(str(tmp_path)), row=row)
    assert got["status"] == "fresh"
    assert got.get("step4_skipped") is True


def test_branch4b_mismatched_repository_slug(tmp_path):
    (tmp_path / "a.txt").write_bytes(b"hello\n")
    row = {"repository": "some-other-repo", "file": "a.txt", "hash": "x", "hash_kind": "sha256"}
    got = ccd.status_for("e", _code(line=1), _Cfg(str(tmp_path)), row=row)
    assert got["status"] == "mismatched"
    assert "row.repository" in got["detail"]
    assert not got.get("step4_skipped")


def test_branch4b_mismatched_no_file(tmp_path):
    (tmp_path / "a.txt").write_bytes(b"hello\n")
    row = {"repository": "repo", "hash": "x", "hash_kind": "sha256"}  # no `file`
    got = ccd.status_for("e", _code(line=1), _Cfg(str(tmp_path)), row=row)
    assert got["status"] == "mismatched"
    assert "row has no file" in got["detail"]


def test_branch4c_mismatched_different_file(tmp_path):
    (tmp_path / "a.txt").write_bytes(b"hello\n")
    (tmp_path / "b.txt").write_bytes(b"world\n")
    row = {"repository": "repo", "file": "b.txt", "hash": "x", "hash_kind": "sha256"}
    got = ccd.status_for("e", _code(file="a.txt", line=1), _Cfg(str(tmp_path)), row=row)
    assert got["status"] == "mismatched"
    assert "different file" in got["detail"]


def test_branch5_short_circuits_before_reading_anchor(tmp_path):
    """Whole-file hash match must report `fresh` WITHOUT ever consulting the anchor —
    proven by giving it an anchor that would fail every later branch if it were read."""
    data = b"line one\nline two\nline three\n"
    (tmp_path / "a.txt").write_bytes(data)
    row = {
        "repository": None,  # 4a: legacy row, step 4 declines to evaluate
        "hash": _sha256(data), "hash_kind": "sha256",
        # deliberately wrong anchor: if step 5 didn't short-circuit, this would land on
        # stale/moved instead of fresh.
        "anchor_hash": "0000000000000000", "anchor_line": 999, "anchor_span": 1,
    }
    got = ccd.status_for("e", _code(line=1, endLine=1), _Cfg(str(tmp_path)), row=row)
    assert got["status"] == "fresh"


def test_branch6_stale_file_granularity(tmp_path):
    (tmp_path / "a.txt").write_bytes(b"changed content\n")
    row = {"repository": None, "hash": "not-the-real-hash", "hash_kind": "sha256"}
    got = ccd.status_for("e", _code(), _Cfg(str(tmp_path)), row=row)  # no `line` at all
    assert got["status"] == "stale"


def test_branch7_stale_no_anchor_in_row(tmp_path):
    (tmp_path / "a.txt").write_bytes(b"changed content\n")
    row = {"repository": None, "hash": "not-the-real-hash", "hash_kind": "sha256"}
    got = ccd.status_for("e", _code(line=1), _Cfg(str(tmp_path)), row=row)
    assert got["status"] == "stale"
    assert "no anchor" in got["detail"]
