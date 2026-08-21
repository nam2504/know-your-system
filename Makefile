SHELL := /bin/bash
PY    ?= python3

.DEFAULT_GOAL := help
.PHONY: help all check build validate eval drift query test deps clean

help:            ## Show this help
	@grep -hE '^[a-z-]+:.*?## ' $(MAKEFILE_LIST) \
	  | awk -F':.*?## ' '{printf "  \033[36m%-10s\033[0m %s\n", $$1, $$2}'

all: check        ## Alias for `check` — validate this KB's corpus

check:           ## Validate this KB's corpus (build + validate + eval); see run.sh
	@./run.sh

build:           ## Rebuild generated/ from entities/ (kb build, SPEC §6)
	@kb build

validate:        ## Structural + semantic validation only (kb validate, SPEC §6)
	@kb validate

eval:            ## Retrieval eval against kb.yaml's eval: gate (kb eval, SPEC §6)
	@kb eval

drift:           ## Code-drift sweep (source files vs provenance.json baseline) (kb drift, SPEC §6)
	@kb drift

query:           ## Ask the KB: make query Q="how does create message persist to hbase"
	@kb query $(if $(N),-n $(N),) $(Q)

test:            ## Base self-test: proves the validators reject bad input (no corpus needed)
	@pytest tests/

deps:            ## Install this package (editable) plus dev deps (pytest) for `make test`
	@$(PY) -m pip install -e .[dev]

clean:           ## Remove generated artifacts and caches
	@rm -rf generated/*.json .pytest_cache
	@find . -name __pycache__ -type d -exec rm -rf {} +
	@echo "cleaned (run 'make build' to regenerate)"
