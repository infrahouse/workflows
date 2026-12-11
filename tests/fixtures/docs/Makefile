.DEFAULT_GOAL := help

# The fixture MkDocs project's targets, as docs.yml runs them in a module repository: `make bootstrap` installs what
# `mkdocs build --strict` needs, into the job's Python, as a module's bootstrap does.

.PHONY: help
help:  ## Show this help
	@grep -E '^[a-z-]+:.*## ' Makefile | awk 'BEGIN {FS = ":.*## "}; {printf "%-12s %s\n", $$1, $$2}'

.PHONY: bootstrap
bootstrap:  ## Install MkDocs
	pip install -r requirements.txt

.PHONY: build
build:  ## Build the site in site/, as docs.yml does
	mkdocs build --strict

.PHONY: clean
clean:  ## Remove the built site
	rm -rf site
