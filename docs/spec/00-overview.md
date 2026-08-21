## 0. What changes and why

Until now the harness lived *inside* the one knowledge base it was written for. Every tool found its
inputs by walking up from `__file__`, code references were spelled relative to one engineer's home
directory, and the schemas encoded one company's cluster names. That is fine for one person on one
machine and impossible for anyone else.

This spec defines the boundary that makes the harness a general tool:

- **The base owns mechanism.** Parsing, validating, indexing, ranking, drift detection.
- **The KB owns vocabulary and identity.** Which service kinds exist, which clusters exist, which
  repositories the code lives in, and where those repositories sit on *this* machine.

Nothing in the base may name a company, a cluster, a hostname, or an entity id from a real corpus.

**The failure mode this spec is written against is fail-open**: a check that reports "pass" while
verifying nothing. Every check defined here states what happens when its input is missing, and §9
maps each one to the test that proves it still bites — and to the state in which it would pass
blind.

---

