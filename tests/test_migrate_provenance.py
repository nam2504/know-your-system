"""
scripts/migrate_provenance.py golden test (S2, WP-7 review round 2) — the transform had
zero test coverage, so its most important guarantees (preserve `captured_at`, rewrite
`file` as spelling-only, never launder a stale binding into `fresh`, keep an
untransformable row rather than guess) were only asserted in prose. Four rows, each
proving exactly one of SPEC §4.2's claims:

  a  transformable  — seg(S) names exactly one slug -> `repository` derived, `file`
                       stripped, every other field byte-identical
  b  unmapped seg   — seg(S) not in the table at all -> row kept, untouched, no
                       `repository` added (SPEC §4.3 step 4a will fail-open on it)
  c  ambiguous seg  — seg(S) names TWO slugs -> same as (b): kept, untouched
  d  nested + stale binding — a `<id>#<pointer>` row that migrates cleanly (its own
                       `file`/`repository` are fine) but describes a DIFFERENT file than
                       the live nested ref now names. This is the "does not launder a
                       stale binding" claim: migration must not repoint the row at the
                       live ref, so `kb drift` reports `mismatched`, not `fresh`, once
                       WP-6+WP-7 have both run (SPEC §4.3 step 4c).
"""
import importlib.util
import json
import os

import pytest
import yaml

from knowsys import drift as ccd

SCRIPT_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "scripts",
                            "migrate_provenance.py")


def _load_migrate_module():
    spec = importlib.util.spec_from_file_location("migrate_provenance", SCRIPT_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


migrate = _load_migrate_module()


class _Cfg:
    """Minimal stand-in for knowsys.config.Config: one slug -> one root, matching the
    single-repo shape these fixtures need."""

    def __init__(self, mapping):
        self._mapping = mapping

    def resolve_repo_path(self, slug):
        return self._mapping.get(slug)


LEGACY_ROW_A = {
    "file": "repo1/sub/a.txt", "hash": "aaaa", "hash_kind": "sha256",
    "captured_at": "2026-01-01T00:00:00Z", "commit": None,
    "anchor_hash": "h1", "anchor_line": 3, "anchor_span": 1, "anchor_preview": "x",
}
LEGACY_ROW_B = {
    "file": "unmappedseg/b.txt", "hash": "bbbb", "hash_kind": "sha256",
    "captured_at": "2026-01-02T00:00:00Z", "commit": None,
}
LEGACY_ROW_C = {
    "file": "sharedseg/c.txt", "hash": "cccc", "hash_kind": "sha256",
    "captured_at": "2026-01-03T00:00:00Z", "commit": None,
}
LEGACY_ROW_D = {
    "file": "repo1/sub/OLD_d.txt", "hash": "dddd", "hash_kind": "sha256",
    "captured_at": "2026-01-04T00:00:00Z", "commit": None,
}

LEGACY_PROV = {
    "service.a": LEGACY_ROW_A,
    "service.b": LEGACY_ROW_B,
    "service.c": LEGACY_ROW_C,
    "flow.d#/steps/0/code": LEGACY_ROW_D,
}

# seg(S) table built independently of the corpus's current (post-WP-6) spelling —
# the "seg read from a pre-rewrite snapshot, not the map, and not the current ref"
# claim. `repo1` names exactly one slug; `sharedseg` names two (ambiguous);
# `unmappedseg` names none at all.
LEGACY_REFS = {
    "refs": {
        "k1": {"repository": "repo1", "raw_file": "repo1/sub/a.txt"},
        "k2": {"repository": "repo1", "raw_file": "repo1/sub/other.txt"},
        "k3": {"repository": "repoX", "raw_file": "sharedseg/x.txt"},
        "k4": {"repository": "repoY", "raw_file": "sharedseg/y.txt"},
    }
}


@pytest.fixture
def kb(tmp_path):
    kb_dir = tmp_path / "kb"
    kb_dir.mkdir()
    (kb_dir / "provenance.json").write_text(json.dumps(LEGACY_PROV))
    legacy_refs_path = tmp_path / "legacy-refs.json"
    legacy_refs_path.write_text(json.dumps(LEGACY_REFS))
    return kb_dir, legacy_refs_path


def _run(kb_dir, legacy_refs_path):
    rc = migrate.main([str(kb_dir), "--legacy-refs", str(legacy_refs_path)])
    assert rc == 0
    assert not (kb_dir / "provenance.json").exists()
    shards = {}
    for f in (kb_dir / "provenance").glob("*.yaml"):
        shards.update(yaml.safe_load(f.read_text()) or {})
    return shards


def test_a_transformable_row_gets_repository_and_spelling_only_rewrite(kb):
    kb_dir, legacy_refs_path = kb
    shards = _run(kb_dir, legacy_refs_path)
    row = shards["service.a"]
    assert row["repository"] == "repo1"
    assert row["file"] == "sub/a.txt"           # segment stripped, nothing else changed
    # every non-spelling field is byte-identical to the legacy row (§4.2's "step (3) is
    # the ONE exception to a migration not touching what a row asserts")
    for k in ("hash", "hash_kind", "captured_at", "commit", "anchor_hash", "anchor_line",
              "anchor_span", "anchor_preview"):
        assert row[k] == LEGACY_ROW_A[k], k


def test_b_unmapped_segment_kept_not_guessed(kb):
    kb_dir, legacy_refs_path = kb
    shards = _run(kb_dir, legacy_refs_path)
    row = shards["service.b"]
    assert "repository" not in row
    assert row["file"] == "unmappedseg/b.txt"   # untouched, old spelling
    assert row["captured_at"] == LEGACY_ROW_B["captured_at"]


def test_c_ambiguous_segment_kept_not_guessed(kb):
    kb_dir, legacy_refs_path = kb
    shards = _run(kb_dir, legacy_refs_path)
    row = shards["service.c"]
    assert "repository" not in row
    assert row["file"] == "sharedseg/c.txt"


def test_d_migration_does_not_launder_a_stale_binding_into_fresh(kb, tmp_path):
    """The row transforms cleanly (seg(S) resolves) but still describes a file the LIVE
    ref no longer names. `kb drift` must report `mismatched`, never `fresh` — laundering
    would mean hashing a file nobody verified and calling it verified."""
    kb_dir, legacy_refs_path = kb
    shards = _run(kb_dir, legacy_refs_path)
    row = shards["flow.d#/steps/0/code"]
    assert row["repository"] == "repo1"
    assert row["file"] == "sub/OLD_d.txt"        # spelling-only rewrite of the OLD path

    root = tmp_path / "repo1root"
    (root / "sub").mkdir(parents=True)
    (root / "sub" / "d.txt").write_bytes(b"current content\n")  # the file the LIVE ref names
    # deliberately do NOT create sub/OLD_d.txt — SPEC §3.3: neither path need exist for
    # step 4c's realpath comparison to fire.

    live_code = {"repository": "repository.repo1", "file": "sub/d.txt", "line": 1}
    config = _Cfg({"repo1": str(root)})
    got = ccd.status_for("flow.d#/steps/0/code", live_code, config, row)
    assert got["status"] == "mismatched", got
