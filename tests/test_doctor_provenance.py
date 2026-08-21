"""
tests/test_doctor_provenance.py — `kb doctor`'s missing-provenance / mismatched checks
(WP-9, SPEC-multiuser.md §6.2). Review round 1, S1: the only corpus in CI
(`examples/demo-kb`) has zero `code:` refs, so this block ran with `targets == []` on
every base CI run to date and neither branch was ever exercised. New file — mirrors the
`cli.main([...])` pattern used by tests/test_spec_drift.py.

Covers:
  - a mapped, unfrozen ref (no provenance row) -> `unknown` -> corpus warning, exit 0
    plain / exit 1 under `--strict`.
  - a ref whose provenance row names a different file -> `mismatched`, counted and
    reported SEPARATELY from `unknown` (§6.2: "the two demand opposite actions").
"""
import json

from knowsys import cli
from knowsys import provenance as provenance_mod

KB_YAML_HEAD = (
    'apiVersion: 1\n'
    'name: t-doctor-prov\n'
    'knowsys: ">=0.1,<0.2"\n'
    'repos:\n'
    '  demo: { remote: "https://example.invalid/demo.git", default_rev: "v1.0.0" }\n'
)

OWNER = (
    "id: owner.team\n"
    "type: owner\n"
    "title: Team\n"
    "description: Fixture owner.\n"
    "status: active\n"
    "tags: [example]\n"
)

REPOSITORY = (
    "id: repository.demo\n"
    "type: repository\n"
    "title: demo repo\n"
    "description: Fixture repository entity.\n"
    "status: active\n"
    "vcs: git\n"
    "tags: [example]\n"
)


def _service(file="main.py"):
    return (
        "id: service.caller\n"
        "type: service\n"
        "title: Service with a code ref\n"
        "description: Fixture.\n"
        "owner: owner.team\n"
        "status: active\n"
        "kind: worker\n"
        "serviceName: caller\n"
        "code:\n"
        f"  repository: repository.demo\n"
        f"  file: {file}\n"
        "tags: [example]\n"
    )


def _mkkb(tmp_path, monkeypatch, repo_file="main.py"):
    kb = tmp_path / "kb"
    (kb / "entities").mkdir(parents=True)
    (kb / "docs").mkdir()
    (kb / "kb.yaml").write_text(KB_YAML_HEAD)
    (kb / "entities" / "owner.yaml").write_text(OWNER)
    (kb / "entities" / "repository.yaml").write_text(REPOSITORY)
    (kb / "entities" / "service.yaml").write_text(_service())

    repo = tmp_path / "demo-repo"
    repo.mkdir()
    (repo / repo_file).write_text("def handler():\n    pass\n")
    monkeypatch.setenv("KB_REPO_DEMO", str(repo))
    return kb


def test_clean_kb_with_no_code_refs_stays_green_under_strict(tmp_path, monkeypatch, capsys):
    # B3 (review round 2): the coverage line ("provenance: N/M refs...") is informational
    # (§6/§8.8), not a §6.2 table entry — it must never be promoted by --strict. A
    # perfectly clean KB with zero code refs ("0/0") was going red under
    # `kb doctor --strict` purely because that line used to live in `corpus_warnings`,
    # and `kb-pr.yml` defaults `strict-doctor: true` — every downstream PR would have
    # been permanently blocked regardless of what it changed.
    kb = tmp_path / "kb"
    (kb / "entities").mkdir(parents=True)
    (kb / "docs").mkdir()
    (kb / "kb.yaml").write_text(
        'apiVersion: 1\nname: t-doctor-clean\nknowsys: ">=0.1,<0.2"\n'
    )
    (kb / "entities" / "owner.yaml").write_text(OWNER)

    rc = cli.main(["doctor", "--kb", str(kb), "--strict"])
    out = capsys.readouterr().out
    assert rc == 0, out
    assert "provenance:" in out
    assert "0/0 refs have a matching provenance row" in out


def test_unfrozen_ref_is_a_corpus_warning_not_an_error(tmp_path, monkeypatch, capsys):
    kb = _mkkb(tmp_path, monkeypatch)
    rc = cli.main(["doctor", "--kb", str(kb)])
    out = capsys.readouterr().out
    assert rc == 0, out
    # N1: CLI output stays English-only (a public repo's leak-check has no Vietnamese
    # in its deny-list).
    assert all(ord(ch) < 128 for ch in out), out
    assert "no provenance row" in out
    assert "service.caller" in out


def test_strict_promotes_the_unfrozen_ref_to_exit_1(tmp_path, monkeypatch, capsys):
    kb = _mkkb(tmp_path, monkeypatch)
    rc = cli.main(["doctor", "--kb", str(kb), "--strict"])
    assert rc == 1


def test_mismatched_is_counted_separately_from_unknown(tmp_path, monkeypatch, capsys):
    kb = _mkkb(tmp_path, monkeypatch)
    # S2: written the way `kb freeze` writes it — the sharded provenance/<type>.yaml
    # (§4.2, §7), via provenance.save_shard(), not the pre-WP-7 provenance.json.
    provenance_mod.save_shard(str(kb), "service", {
        "service.caller": {
            "repository": "demo",
            "file": "other.py",  # names a file the ref does not point at -> mismatched
            "hash": "deadbeef",
            "hash_kind": "sha256",
            "captured_at": "2026-01-01T00:00:00Z",
        }
    })
    rc = cli.main(["doctor", "--kb", str(kb)])
    out = capsys.readouterr().out
    assert rc == 0, out
    assert "mismatched" in out
    assert "no provenance row" not in out  # must not double-count as `unknown`


def test_json_mode_carries_the_same_findings(tmp_path, monkeypatch, capsys):
    kb = _mkkb(tmp_path, monkeypatch)
    rc = cli.main(["doctor", "--kb", str(kb), "--json"])
    out = capsys.readouterr().out
    assert rc == 0, out
    data = json.loads(out)
    assert any("no provenance row" in w for w in data["corpus_warnings"])
