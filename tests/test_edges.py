"""kb edges: topic consumes/emits edges linted against code in a throwaway git repo."""
import json
import os
import subprocess

import pytest

from knowsys import cli, edges


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def _write(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


class _Cfg:
    def __init__(self, path, rev=None):
        self.path, self.rev = str(path), rev

    def resolve_repo_path(self, slug):
        return self.path if slug == "app" else None

    def resolve_repo_rev(self, slug):
        return self.rev


def _svc(name, edges_=(), kind="consumes"):
    e = {"id": f"service.{name}", "type": "service",
         "code": {"repository": "repository.app", "file": f"svc/{name}/src/main/Main.java"}}
    if edges_:
        e[kind] = list(edges_)
    return e


TOPIC = {"id": "topic.orders", "type": "topic", "topicName": "shop.orders"}
DLQ = {"id": "topic.orders-dlq", "type": "topic", "topicName": "shop.orders.dlq"}


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "app"
    r.mkdir()
    _git(r, "init", "-q")
    _git(r, "config", "user.email", "t@t")
    _git(r, "config", "user.name", "t")
    _write(r, "svc/a/src/main/Main.java", 'String T = "shop.orders";\n')
    _write(r, "svc/b/src/main/Main.java", 'consume("shop.orders");\n')
    _write(r, "svc/c/src/main/Main.java", "nothing here\n")
    _write(r, "svc/d/src/main/Main.java", 'consume("shop.orders.dlq");\n')
    _write(r, "svc/e/src/test/FooTest.java", 'consume("shop.orders");\n')
    _git(r, "add", "-A")
    _git(r, "commit", "-q", "-m", "one")
    return r


def _kb(tmp_path, entities, lint=None):
    kb = tmp_path / "kb"
    (kb / "generated").mkdir(parents=True)
    (kb / "generated" / "entities.json").write_text(json.dumps({e["id"]: e for e in entities}))
    if lint is not None:
        (kb / "edges-lint.yaml").write_text(lint)
    return str(kb)


def _pairs(rows):
    return {(r["service"], r["topic"]) for r in rows}


def test_missing_reported_and_present_edge_not(tmp_path, repo):
    kb = _kb(tmp_path, [TOPIC, DLQ, _svc("a"), _svc("b", ["topic.orders"]), _svc("c"), _svc("d"),
                        _svc("e")])
    rep = edges.analyse(kb, _Cfg(repo))
    # d references only the .dlq topic, e only from a test path: neither is an orders edge
    assert _pairs(rep["missing"]) == {("service.a", "topic.orders"),
                                      ("service.d", "topic.orders-dlq")}
    assert rep["stale"] == []


def test_stale_edge_reported(tmp_path, repo):
    kb = _kb(tmp_path, [TOPIC, _svc("a", ["topic.orders"]), _svc("b", ["topic.orders"]),
                        _svc("c", ["topic.orders"], kind="emits")])
    rep = edges.analyse(kb, _Cfg(repo))
    assert rep["missing"] == []
    assert _pairs(rep["stale"]) == {("service.c", "topic.orders")}


def test_step_edge_under_service_root_counts(tmp_path, repo):
    step = {"id": "step.x.s1", "type": "step", "consumes": ["topic.orders"],
            "code": {"repository": "repository.app", "file": "svc/a/src/main/Consumer.java"}}
    kb = _kb(tmp_path, [TOPIC, _svc("a"), _svc("b", ["topic.orders"]), step])
    assert edges.analyse(kb, _Cfg(repo))["missing"] == []


def test_rev_mode_reads_code_at_rev_not_working_tree(tmp_path, repo):
    old = _git(repo, "rev-parse", "HEAD")
    _write(repo, "svc/a/src/main/Main.java", "gone\n")
    _git(repo, "commit", "-q", "-am", "two")
    kb = _kb(tmp_path, [TOPIC, _svc("a"), _svc("b", ["topic.orders"])])
    assert _pairs(edges.analyse(kb, _Cfg(repo, rev=old))["missing"]) == {("service.a", "topic.orders")}
    assert edges.analyse(kb, _Cfg(repo))["missing"] == []


def test_patterns_and_path_map_from_lint_file(tmp_path, repo):
    _write(repo, "svc/c/src/main/Main.java", "@OrdersTopic Producer p;\n")
    _write(repo, "deploy/f/app.conf", 'topic = "shop.orders"\n')
    _write(repo, "deploy/c/app.conf", 'topic = "shop.orders"\n')
    lint = ("topics:\n  topic.orders:\n    patterns: [OrdersTopic]\n"
            "repos:\n  app:\n    search_paths: [deploy/]\n"
            "    path_map:\n      - from: '^deploy/([^/]+)/'\n        to: 'svc/\\1/'\n")
    _git(repo, "add", "-A")
    kb = _kb(tmp_path, [TOPIC, _svc("a", ["topic.orders"]), _svc("b", ["topic.orders"]), _svc("c"),
                        _svc("f")], lint)
    rep = edges.analyse(kb, _Cfg(repo))
    by = {(m["service"], m["topic"]): m for m in rep["missing"]}
    assert set(by) == {("service.f", "topic.orders"), ("service.c", "topic.orders")}
    assert by[("service.f", "topic.orders")]["mapped_only"] is True
    assert by[("service.c", "topic.orders")]["mapped_only"] is False


def test_constant_in_shared_code_is_followed(tmp_path, repo):
    _write(repo, "common/Topics.kt", 'enum class Topics { ORDERS_TOPIC("shop.orders") }\n')
    _write(repo, "svc/c/src/main/Main.java", "consume(Topics.ORDERS_TOPIC)\n")
    _git(repo, "add", "-A")
    kb = _kb(tmp_path, [TOPIC, _svc("a", ["topic.orders"]), _svc("b", ["topic.orders"]), _svc("c")],
             "repos:\n  app:\n    search_paths: [common/]\n")
    assert _pairs(edges.analyse(kb, _Cfg(repo))["missing"]) == {("service.c", "topic.orders")}


def test_unsearchable_topic_reports_no_stale(tmp_path, repo):
    ghost = {"id": "topic.ghost", "type": "topic", "topicName": "shop.ghost"}
    kb = _kb(tmp_path, [ghost, _svc("c", ["topic.ghost"])])
    rep = edges.analyse(kb, _Cfg(repo))
    assert rep["stale"] == [] and rep["unsearchable_topics"] == ["topic.ghost"]


def test_bounded_match():
    assert edges._bounded('x("shop.orders")', "shop.orders")
    assert not edges._bounded('x("shop.orders.dlq")', "shop.orders")
    assert not edges._bounded('x("eu.shop.orders")', "shop.orders")
    assert edges._bounded("bind(OrdersTopic.class)", "OrdersTopic")
    assert not edges._bounded("OrdersTopicModule", "OrdersTopic")


def test_check_summary_never_raises(tmp_path, capsys):
    class Boom:
        def resolve_repo_path(self, slug):
            raise RuntimeError("boom")
    kb = _kb(tmp_path, [TOPIC, _svc("a")])
    assert cli._edges_summary(kb, Boom()) is None
    assert "edges: skipped" in capsys.readouterr().out
