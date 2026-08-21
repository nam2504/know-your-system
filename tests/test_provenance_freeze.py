"""
knowsys.provenance.main() — freeze writes a self-describing row (N7, WP-6 review round 2,
closed in WP-7). The `repository` field on a freshly captured row (SPEC §4.2 — required
so §4.3 step 4 can tell whether a row still describes the ref its key names) was added to
this module during WP-6 but never exercised by any test: 0 rows had ever actually been
captured through that code path. This file drives `main()` end to end against a synthetic
KB and asserts the written row.

Also covers: the row lands in the correct `provenance/<type>.yaml` shard (WP-7's own
job), `verified_by` resolves from `--by`, and `kb freeze` with no id is exit 2 (SPEC §4.4)
rather than the old tool's bulk refreeze.
"""
import json
import os

import yaml

from knowsys import provenance as prov


def _make_kb(tmp_path):
    """<tmp>/repo/src/Demo.java + <tmp>/kb, entity citing it with a repo-relative
    `code.file` (post-WP-6 shape)."""
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "Demo.java").write_text("class Demo {\n  void f() {}\n}\n")

    kb = tmp_path / "kb"
    (kb / "generated").mkdir(parents=True)
    code = {"repository": "repository.repo", "file": "src/Demo.java", "line": 2}
    (kb / "generated" / "entities.json").write_text(json.dumps({
        "service.demo": {"id": "service.demo", "type": "service", "title": "Demo",
                          "code": code},
    }))
    (kb / "kb.yaml").write_text(yaml.safe_dump({
        "apiVersion": 1, "name": "t", "knowsys": ">=0.1,<0.2",
        "repos": {"repo": {}},
    }))
    (kb / "kb.local.yaml").write_text(yaml.safe_dump({"repos": {"repo": str(repo)}}))
    return kb


def test_freeze_writes_repository_and_verified_by(tmp_path, monkeypatch):
    kb = _make_kb(tmp_path)
    monkeypatch.setenv("KB_ROOT", str(kb))
    monkeypatch.delenv("KB_REPO_REPO", raising=False)

    rc = prov.main(["service.demo", "--by", "alice"])
    assert rc == 0

    shard_path = kb / "provenance" / "service.yaml"
    assert shard_path.exists()
    with open(shard_path) as f:
        shard = yaml.safe_load(f)

    row = shard["service.demo"]
    assert row["repository"] == "repo"          # N7: this field must actually be written
    assert row["file"] == "src/Demo.java"
    assert row["verified_by"] == "alice"
    assert row["hash_kind"] in ("git-blob", "sha256")
    assert "captured_at" in row


def test_freeze_with_no_id_is_exit_2(tmp_path, monkeypatch):
    kb = _make_kb(tmp_path)
    monkeypatch.setenv("KB_ROOT", str(kb))
    monkeypatch.delenv("KB_REPO_REPO", raising=False)

    rc = prov.main([])
    assert rc == 2
    assert not (kb / "provenance").exists() or not os.listdir(kb / "provenance")


def test_freeze_unmapped_repo_is_exit_2_and_writes_no_row(tmp_path, monkeypatch):
    kb = _make_kb(tmp_path)
    monkeypatch.setenv("KB_ROOT", str(kb))
    monkeypatch.delenv("KB_REPO_REPO", raising=False)
    # Overwrite kb.local.yaml with an empty repo map -> `repo` is unmapped.
    (kb / "kb.local.yaml").write_text(yaml.safe_dump({"repos": {}}))

    rc = prov.main(["service.demo"])
    assert rc == 2
    shard_path = kb / "provenance" / "service.yaml"
    assert not shard_path.exists()


# ---------------------------------------------------------------------------
# WP-7 review round 2
# ---------------------------------------------------------------------------

def _make_kb_with_nested(tmp_path):
    """As `_make_kb`, plus a `flow.demo` entity carrying a nested `code:` ref under
    `steps[0]` (SPEC §4.2 rev 2's `<entity_id>#<json-pointer>` population, B1)."""
    kb = _make_kb(tmp_path)
    repo = tmp_path / "repo"
    (repo / "src" / "Step.java").write_text("class Step {\n  void run() {}\n}\n")
    data = json.loads((kb / "generated" / "entities.json").read_text())
    data["flow.demo"] = {
        "id": "flow.demo", "type": "flow", "title": "Flow",
        "steps": [{"id": "s1",
                   "code": {"repository": "repository.repo", "file": "src/Step.java",
                             "line": 2}}],
    }
    (kb / "generated" / "entities.json").write_text(json.dumps(data))
    return kb


def test_b1_freeze_nested_ref_writes_row_under_pointer_key(tmp_path, monkeypatch):
    kb = _make_kb_with_nested(tmp_path)
    monkeypatch.setenv("KB_ROOT", str(kb))
    monkeypatch.delenv("KB_REPO_REPO", raising=False)

    rc = prov.main(["flow.demo#/steps/0/code", "--by", "alice"])
    assert rc == 0

    shard = yaml.safe_load((kb / "provenance" / "flow.yaml").read_text())
    row = shard["flow.demo#/steps/0/code"]
    assert row["repository"] == "repo"
    assert row["file"] == "src/Step.java"
    assert row["verified_by"] == "alice"


def test_b1_top_level_and_nested_ref_both_freeze_as_two_rows(tmp_path, monkeypatch):
    """SPEC §9: an entity with BOTH a top-level `code:` and a nested one gets two
    independent rows."""
    kb = _make_kb_with_nested(tmp_path)
    data = json.loads((kb / "generated" / "entities.json").read_text())
    data["flow.demo"]["code"] = {"repository": "repository.repo", "file": "src/Demo.java",
                                   "line": 2}
    (kb / "generated" / "entities.json").write_text(json.dumps(data))
    monkeypatch.setenv("KB_ROOT", str(kb))
    monkeypatch.delenv("KB_REPO_REPO", raising=False)

    rc = prov.main(["flow.demo", "flow.demo#/steps/0/code"])
    assert rc == 0
    shard = yaml.safe_load((kb / "provenance" / "flow.yaml").read_text())
    assert set(shard) == {"flow.demo", "flow.demo#/steps/0/code"}


def test_b1_bad_pointer_is_exit_1_and_writes_nothing(tmp_path, monkeypatch):
    kb = _make_kb_with_nested(tmp_path)
    monkeypatch.setenv("KB_ROOT", str(kb))
    monkeypatch.delenv("KB_REPO_REPO", raising=False)

    rc = prov.main(["flow.demo#/steps/99/code"])
    assert rc == 1
    assert not (kb / "provenance" / "flow.yaml").exists()


def test_s1_backfill_with_ids_is_exit_2_usage_error(tmp_path, monkeypatch):
    kb = _make_kb(tmp_path)
    monkeypatch.setenv("KB_ROOT", str(kb))
    monkeypatch.delenv("KB_REPO_REPO", raising=False)

    rc = prov.main(["service.demo", "--backfill-anchors"])
    assert rc == 2
    assert not (kb / "provenance" / "service.yaml").exists()


def test_s5_by_with_missing_value_is_exit_2(tmp_path, monkeypatch):
    kb = _make_kb(tmp_path)
    monkeypatch.setenv("KB_ROOT", str(kb))
    monkeypatch.delenv("KB_REPO_REPO", raising=False)

    rc = prov.main(["service.demo", "--by"])
    assert rc == 2
    assert not (kb / "provenance" / "service.yaml").exists()


def test_s5_by_immediately_followed_by_another_flag_is_exit_2(tmp_path, monkeypatch):
    kb = _make_kb(tmp_path)
    monkeypatch.setenv("KB_ROOT", str(kb))
    monkeypatch.delenv("KB_REPO_REPO", raising=False)

    rc = prov.main(["service.demo", "--by", "--backfill-anchors"])
    assert rc == 2


def test_s3_load_all_on_missing_or_empty_provenance_dir_is_empty_dict(tmp_path):
    kb = tmp_path / "kb"
    kb.mkdir()
    assert prov.load_all(str(kb)) == {}          # provenance/ doesn't exist at all
    (kb / "provenance").mkdir()
    assert prov.load_all(str(kb)) == {}           # provenance/ exists, no shards
    (kb / "provenance" / "service.yaml").write_text("")
    assert prov.load_all(str(kb)) == {}           # an empty shard file parses to {}
