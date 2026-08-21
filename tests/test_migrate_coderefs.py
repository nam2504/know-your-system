"""
scripts/migrate_coderefs.py self-test (S4, WP-6 review round 1) — base-owned, needs no
real corpus. Builds a synthetic pre-WP-6-shaped KB (workspace-relative code.file) under
tmp_path, matching the two-levels-up `workspace_root` layout §3.1 defines
(`<workspace>/knowledgeBase/knowledge`), and drives capture()/verify() directly.

Three cases SPEC §3.3 exists to catch, each proven here:
  - a permutation (ref A's file swapped onto ref B's and vice versa, both existing)
    must FAIL verify (exit 1) even though every count stays identical — the whole point
    of comparing per-ref tuples instead of totals.
  - an unmapped repo at capture time must exit 2 (the migration precondition), never a
    blind pass.
  - a baseline missing a ref the corpus now enumerates must exit 2 at verify time.
"""
import importlib.util
import json
import os
import sys

import pytest
import yaml

SCRIPT_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "scripts",
                            "migrate_coderefs.py")


def _load_migrate_module():
    spec = importlib.util.spec_from_file_location("migrate_coderefs", SCRIPT_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


migrate = _load_migrate_module()


def _write_yaml(path, data):
    with open(path, "w") as f:
        yaml.safe_dump(data, f)


def _make_kb(tmp_path, monkeypatch, entities, mapped=True):
    """<tmp>/ws/repo/{a,b}.txt + <tmp>/ws/knowledgeBase/knowledge (the KB), matching
    §3.1's `workspace_root = dirname(dirname(kb_root))`. `entities` is
    {filename: entity_dict}, each entity's code.file already workspace-relative
    (`repo/...`), matching the pre-rewrite corpus shape capture() expects."""
    ws = tmp_path / "ws"
    repo_dir = ws / "repo"
    repo_dir.mkdir(parents=True)
    (repo_dir / "a.txt").write_text("AAAA\n")
    (repo_dir / "b.txt").write_text("BBBB\n")

    kb = ws / "knowledgeBase" / "knowledge"
    (kb / "entities").mkdir(parents=True)
    for name, data in entities.items():
        _write_yaml(kb / "entities" / f"{name}.yaml", data)

    _write_yaml(kb / "kb.yaml", {
        "apiVersion": 1, "name": "t", "knowsys": ">=0.1,<0.2",
        "repos": {"repo": {}},
    })
    _write_yaml(kb / "kb.local.yaml", {
        "repos": {"repo": str(repo_dir)} if mapped else {},
    })
    with open(kb / "provenance.json", "w") as f:
        json.dump({}, f)

    monkeypatch.setenv("KB_ROOT", str(kb))
    monkeypatch.delenv("KB_REPO_REPO", raising=False)
    return kb, repo_dir


def _two_entity_corpus():
    return {
        "a": {"id": "service.a", "type": "service", "title": "A",
              "code": {"repository": "repository.repo", "file": "repo/a.txt", "line": 1}},
        "b": {"id": "service.b", "type": "service", "title": "B",
              "code": {"repository": "repository.repo", "file": "repo/b.txt", "line": 1}},
    }


def test_permutation_fails_verify(tmp_path, monkeypatch):
    kb, repo_dir = _make_kb(tmp_path, monkeypatch, _two_entity_corpus())
    baseline = tmp_path / "baseline.json"

    assert migrate.main(["capture", str(baseline)]) == 0

    # Simulate a buggy rewrite: strip the legacy prefix but SWAP the targets (A<->B).
    # Every count (2 refs, 2 files) is unchanged; only the per-ref identity is wrong.
    a = kb / "entities" / "a.yaml"
    b = kb / "entities" / "b.yaml"
    da, db = yaml.safe_load(a.read_text()), yaml.safe_load(b.read_text())
    da["code"]["file"], db["code"]["file"] = "b.txt", "a.txt"
    _write_yaml(a, da)
    _write_yaml(b, db)

    rc = migrate.main(["verify", str(baseline)])
    assert rc == 1, "a permutation must fail verify, not pass because totals matched"


def test_unmapped_repo_exits_2_at_capture(tmp_path, monkeypatch):
    kb, repo_dir = _make_kb(tmp_path, monkeypatch, _two_entity_corpus(), mapped=False)
    baseline = tmp_path / "baseline.json"

    rc = migrate.main(["capture", str(baseline)])
    assert rc == 2
    assert not baseline.exists(), "capture must write no baseline at all on precondition failure"


def test_verify_exits_2_when_baseline_missing_a_ref(tmp_path, monkeypatch):
    # Capture with only entity "a", then let the corpus grow a second ref before verify —
    # the baseline no longer covers everything the corpus enumerates now.
    kb, repo_dir = _make_kb(tmp_path, monkeypatch, {
        "a": {"id": "service.a", "type": "service", "title": "A",
              "code": {"repository": "repository.repo", "file": "repo/a.txt", "line": 1}},
    })
    baseline = tmp_path / "baseline.json"
    assert migrate.main(["capture", str(baseline)]) == 0

    _write_yaml(kb / "entities" / "b.yaml", {
        "id": "service.b", "type": "service", "title": "B",
        "code": {"repository": "repository.repo", "file": "b.txt", "line": 1},
    })

    rc = migrate.main(["verify", str(baseline)])
    assert rc == 2
