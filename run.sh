#!/usr/bin/env bash
# ============================================================================
# Knowledge base — validate the corpus in this directory.
#
# This is a thin wrapper around `kb check` (SPEC-multiuser.md §6): build + validate +
# eval against THIS KB's entities/, nothing else. Proving the validators actually
# reject bad input is the base's own job, not a KB's: that lives in the base's
# `pytest` suite (kb-harness/tests/) and never ships to a user's KB. See
# kb-harness/docs/SPEC-multiuser.md §6 for the exit-code contract.
#
# WP-3 status (2026-08-16): `kb check` does not exist in src/knowsys/cli.py yet — only
# individual subcommands (index/manifest/validate-structural/validate-semantic/drift/
# provenance/spec-drift/query) are wired so far. This wrapper is written to the target
# shape and will start working once that composite subcommand lands; until then it
# exits 2 (unknown command). See the WP-3 report for the ownership boundary.
# ============================================================================
cd "$(dirname "$0")" || exit 2
exec kb check "$@"
