# Contributing

Thanks for looking at `know-your-system` (package `knowsys`, CLI `kb`).

## Ground rules

- This is a **generic, organisation-agnostic** harness (SPEC §5.2). Domain vocabulary (service
  kinds, storage clusters, deployment shape…) belongs in a KB's own `kb.yaml`, never in the base
  schemas under `src/knowsys/schema/`. A PR that adds an enum value specific to one organisation's
  stack will be asked to move it to `vocabulary:` instead.
- **Nothing about any specific deployment of this tool belongs in this repo** — no cluster names,
  internal hostnames, IP ranges, or private corpora. `leak-check.yml` scans the full git history of
  every push and PR for exactly this; a red leak-check on your PR means something needs to come out
  before merge, not after.
- Public-repo hygiene applies to test fixtures too: `examples/demo-kb` and `tests/examples/**` are
  fictional on purpose. Keep new fixtures that way.

## Working on it

```bash
git clone <this-repo>
cd know-your-system
pip install -e .[dev]
pytest tests/                 # base self-test — no corpus needed
kb check examples/demo-kb     # the demo corpus this repo ships for exactly this purpose
```

## Sending a change

- One logical change per PR; explain the *why* in the description, not just the *what*.
- If you touch `.proto`-equivalent contracts here — `kb.yaml`'s schema, the entity JSON Schemas, or
  the `kb-pr.yml` reusable workflow's inputs — call out what downstream KBs need to do, since those
  are the base's public contract with every KB that pins a `knowsys:` version.
- CI (`base-ci.yml`, `leak-check.yml`) must be green before review.

## Reporting a leak

If you find internal vocabulary, an IP, or anything else that shouldn't be public already sitting
in this repo's history, please **do not open a public issue with it quoted in cleartext**. Open an
issue describing the category of the leak (e.g. "a cluster name in commit X") without repeating the
value itself, or contact a maintainer privately.
