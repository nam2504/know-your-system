"""
knowsys.drift.main() coverage line (S4, WP-7 review round 2). Since WP-7's migration, a
real production KB's population of "legacy rows without `repository`" (SPEC §4.3 step 4a) has
gone to 0 permanently — correct, not a regression — but that leaves the `step 4: N refs
unverifiable` line (§8.8's printed-coverage requirement) with nothing exercising it at the
`main()` level: a bug in the count at `drift.py`'s summary computation would print `0` for
either the right or the wrong reason, and no test would notice. This builds a KB fixture
with exactly one legacy row (no `repository`) and asserts both the human-readable line and
the `--json` `step4_skipped` field.
"""
import json

import yaml

from knowsys import drift as ccd


def _make_kb(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.txt").write_bytes(b"hello\n")

    kb = tmp_path / "kb"
    (kb / "generated").mkdir(parents=True)
    (kb / "generated" / "entities.json").write_text(json.dumps({
        "service.demo": {"id": "service.demo", "type": "service", "title": "Demo",
                          "code": {"repository": "repository.repo", "file": "a.txt",
                                    "line": 1}},
    }))
    (kb / "kb.yaml").write_text(yaml.safe_dump({
        "apiVersion": 1, "name": "t", "knowsys": ">=0.1,<0.2",
        "repos": {"repo": {}},
    }))
    (kb / "kb.local.yaml").write_text(yaml.safe_dump({"repos": {"repo": str(repo)}}))
    # A legacy row: whole-file hash matches (so it would report `fresh` once step 4
    # declines to fire, per SPEC §4.3 step 4a), but it has NO `repository` field.
    (kb / "provenance").mkdir()
    import hashlib
    row = {"service.demo": {
        "file": "a.txt", "hash": hashlib.sha256(b"hello\n").hexdigest(),
        "hash_kind": "sha256", "captured_at": "2026-01-01T00:00:00Z",
    }}
    (kb / "provenance" / "service.yaml").write_text(yaml.safe_dump(row))
    return kb


def test_step4_skipped_count_in_human_output(tmp_path, monkeypatch, capsys):
    kb = _make_kb(tmp_path)
    monkeypatch.setenv("KB_ROOT", str(kb))
    monkeypatch.delenv("KB_REPO_REPO", raising=False)

    rc = ccd.main(["scan"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "step 4:     1 refs unverifiable" in out, out


def test_step4_skipped_flag_in_json_output(tmp_path, monkeypatch, capsys):
    kb = _make_kb(tmp_path)
    monkeypatch.setenv("KB_ROOT", str(kb))
    monkeypatch.delenv("KB_REPO_REPO", raising=False)

    rc = ccd.main(["scan", "--json"])
    assert rc == 0
    out = capsys.readouterr().out
    results = json.loads(out)
    row = next(r for r in results if r["id"] == "service.demo")
    assert row.get("step4_skipped") is True
    assert row["status"] == "fresh"
