"""Follow-up fixes: env-name collisions, directory refs, git grep scope, path_map errors,
Vietnamese stopwords scope, lifted-step ref dedupe."""
import json
import subprocess

import pytest

from knowsys import drift, edges, query, tokens
from knowsys.config import Config
from knowsys.discover import CliError


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                   check=True, capture_output=True)


def test_slugs_sharing_an_env_name_are_rejected():
    with pytest.raises(CliError, match="KB_REPO_A_B"):
        Config(None, {"repos": {"a-b": {}}}, {"repos": {"a_b": "/x"}})
    Config(None, {"repos": {"a-b": {}, "a-c": {}}}, {})  # distinct names are fine


@pytest.mark.parametrize("pin_rev", [False, True])
def test_a_directory_ref_is_orphaned_with_and_without_rev(tmp_path, pin_rev):
    repo = tmp_path / "r"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg" / "A.java").write_text("x\n")
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "c")
    local = {"path": str(repo), "rev": "HEAD"} if pin_rev else str(repo)
    cfg = Config(None, {"repos": {"r": {}}}, {"repos": {"r": local}})
    code = {"repository": "repository.r", "file": "pkg"}
    row = {"repository": "r", "file": "pkg", "hash": "0", "hash_kind": "git-blob"}
    assert drift.status_for("service.x", code, cfg, row)["status"] == "orphaned"


def test_git_grep_in_a_repo_subdir_ignores_untracked_but_plain_dir_still_works(tmp_path):
    repo = tmp_path / "r"
    (repo / "sub").mkdir(parents=True)
    (repo / "sub" / "a.txt").write_text('"t.topic"\n')
    (repo / ".gitignore").write_text("ignored.txt\n")
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "c")
    (repo / "sub" / "ignored.txt").write_text('"t.topic"\n')
    hits = {h[0] for h in edges.git_grep(str(repo / "sub"), None, {"t.topic"}, {"."})}
    assert hits == {"a.txt"}
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "b.txt").write_text('"t.topic"\n')
    assert {h[0] for h in edges.git_grep(str(plain), None, {"t.topic"}, {"."})} == {"b.txt"}


@pytest.mark.parametrize("body, needle", [
    ("repos:\n  app:\n    path_map:\n      - {from: '(', to: x}\n", "repos.app.path_map[0].from"),
    ("repos:\n  app:\n    path_map:\n      - {from: a}\n", "repos.app.path_map[0]"),
    ("repos:\n  app:\n    path_map: nope\n", "repos.app.path_map"),
    ("repos: [app]\n", "repos must be a mapping"),
])
def test_bad_path_map_is_a_named_edges_error(tmp_path, body, needle):
    (tmp_path / "edges-lint.yaml").write_text(body)
    with pytest.raises(edges.EdgesError) as ei:
        edges.load_lint_config(str(tmp_path))
    assert "edges-lint.yaml" in str(ei.value) and needle in str(ei.value)


def test_vietnamese_stopwords_only_for_vietnamese_text():
    assert tokens.tokenize("ma de tai") == {"ma", "de", "tai"}      # English KB keeps them
    assert tokens.tokenize("lưu ở đâu thì làm gì") == {"luu"}
    assert query.query_tokens("lưu ở đâu", {"luu": "store"}) == {"store"}
    assert tokens.TOKENIZER_VERSION >= 4


def test_lifted_step_ref_is_counted_once(tmp_path):
    code = {"repository": "repository.r", "file": "A.java", "line": 3}
    flow = {"id": "flow.f", "type": "flow",
            "steps": [{"id": "s1", "code": code}, {"id": "s2", "code": code}]}
    lifted = {"id": "step.f.s1", "type": "step", "code": code}   # s2 has no lifted entity
    (tmp_path / "generated").mkdir()
    (tmp_path / "generated" / "entities.json").write_text(
        json.dumps({e["id"]: e for e in (flow, lifted)}))
    refs = drift.entity_code_refs(str(tmp_path))
    assert "step.f.s1" in refs and "flow.f#/steps/0/code" not in refs
    assert "flow.f#/steps/1/code" in refs


def test_only_flow_steps_count_as_lifted():
    steps = [{"id": "s1", "code": {"file": "a.py"}}]
    assert drift._lifted_step_id({"id": "flow.foo", "type": "flow", "steps": steps},
                                 "/steps/0/code") == "step.foo.s1"
    assert drift._lifted_step_id({"id": "runbook.foo", "type": "runbook", "steps": steps},
                                 "/steps/0/code") is None
