"""
tests/test_doctor_provenance_checkout_independent.py — wave D review B1.

`kb doctor`'s coverage/unknown counts must be the SAME whether or not any repo in the
corpus is mapped on this machine (SPEC §4.3 steps 3/4a/4b are explicitly "decidable
without checkout"). Before the fix, `cmd_doctor()` derived `unknown`/`mismatched` from
`drift.status_for()`, whose step 1 (`unmapped`) short-circuits before step 3 (`unknown`)
ever runs — so on a machine with zero repos mapped (exactly `kb-pr.yml`'s runner, §4.1:
`kb.local.yaml` is gitignored), EVERY ref reported `unmapped` regardless of whether a
provenance row existed for it, and the coverage line printed
"<total>/<total> refs have a matching provenance row" — a false all-clear.

This fixture has two entities pointing at the SAME (unmapped) repo: one with a matching
provenance row, one with none at all. Correct behaviour reports 1/2 with one `unknown`
corpus warning, independent of whether the repo is mapped. On the pre-fix code this test
is RED: with no repo mapped it asserts "1/2" but the old code printed "2/2" and raised no
`unknown` warning (confirmed by running this test against the pre-fix `cmd_doctor()` body
before `drift.provenance_status()` existed — `AttributeError` first, then, after stubbing
that in with `status_for()`'s old derivation, a wrong "2/2" / no warning).
"""
from knowsys import cli
from knowsys import provenance as provenance_mod

KB_YAML = (
    'apiVersion: 1\n'
    'name: t-doctor-checkout-independent\n'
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

FROZEN = (
    "id: service.frozen\n"
    "type: service\n"
    "title: Service with a frozen ref\n"
    "description: Fixture.\n"
    "owner: owner.team\n"
    "status: active\n"
    "kind: worker\n"
    "serviceName: frozen\n"
    "code:\n"
    "  repository: repository.demo\n"
    "  file: frozen.py\n"
    "tags: [example]\n"
)

UNFROZEN = (
    "id: service.unfrozen\n"
    "type: service\n"
    "title: Service with no provenance row\n"
    "description: Fixture.\n"
    "owner: owner.team\n"
    "status: active\n"
    "kind: worker\n"
    "serviceName: unfrozen\n"
    "code:\n"
    "  repository: repository.demo\n"
    "  file: unfrozen.py\n"
    "tags: [example]\n"
)


def _mkkb(tmp_path):
    kb = tmp_path / "kb"
    (kb / "entities").mkdir(parents=True)
    (kb / "docs").mkdir()
    (kb / "kb.yaml").write_text(KB_YAML)
    (kb / "entities" / "owner.yaml").write_text(OWNER)
    (kb / "entities" / "repository.yaml").write_text(REPOSITORY)
    (kb / "entities" / "service-frozen.yaml").write_text(FROZEN)
    (kb / "entities" / "service-unfrozen.yaml").write_text(UNFROZEN)
    provenance_mod.save_shard(str(kb), "service", {
        "service.frozen": {
            "repository": "demo",
            "file": "frozen.py",
            "hash": "deadbeef",
            "hash_kind": "sha256",
            "captured_at": "2026-01-01T00:00:00Z",
        }
    })
    return kb


def test_coverage_is_the_same_mapped_or_not(tmp_path, monkeypatch, capsys):
    kb = _mkkb(tmp_path)

    # No repo mapped: no kb.local.yaml, no KB_REPO_DEMO.
    monkeypatch.delenv("KB_REPO_DEMO", raising=False)
    rc = cli.main(["doctor", "--kb", str(kb)])
    out_unmapped = capsys.readouterr().out
    assert rc == 0, out_unmapped
    assert "1/2 refs have a matching provenance row" in out_unmapped, out_unmapped
    assert "1 reference(s) with no provenance row" in out_unmapped, out_unmapped
    assert "service.unfrozen" in out_unmapped, out_unmapped

    # Same repo, now mapped: the provenance count must not change (§4.3 steps 3/4a/4b
    # are checkout-independent).
    repo = tmp_path / "demo-repo"
    repo.mkdir()
    (repo / "frozen.py").write_text("x = 1\n")
    (repo / "unfrozen.py").write_text("y = 2\n")
    monkeypatch.setenv("KB_REPO_DEMO", str(repo))
    rc = cli.main(["doctor", "--kb", str(kb)])
    out_mapped = capsys.readouterr().out
    assert rc == 0, out_mapped
    assert "1/2 refs have a matching provenance row" in out_mapped, out_mapped
    assert "1 reference(s) with no provenance row" in out_mapped, out_mapped
