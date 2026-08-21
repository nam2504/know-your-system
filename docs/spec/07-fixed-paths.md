## 7. Fixed paths other work packages key on

| path | owner | note |
|---|---|---|
| `examples/demo-kb/` | WP-10 | neutral demo corpus; base CI runs `kb check examples/demo-kb` |
| `tests/` | WP-3 | base self-test, incl. negative fixtures ported from `examples/broken/` |
| `src/knowsys/schema/` | WP-10 | shipped in the wheel, loaded via `importlib.resources` |
| `src/knowsys/templates/` | WP-2 | what `kb init` copies; a skeleton, not a filled corpus |
| `plugin/` | WP-5 | Claude Code plugin, path-free |
| `provenance/<type>.yaml` | WP-7 | sharded provenance in the KB; WP-7 owns both the format and `kb freeze`, the only writer of it (§4.1) |
| `scripts/` | WP-6, WP-7 | one-off migrations, deleted once landed |

WP-3 may write CI referencing `examples/demo-kb` before WP-10 creates it. That is intended; the path
is fixed here so the two can run in parallel.

---

