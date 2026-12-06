.DEFAULT_GOAL := help

# The fixture module's targets, as terraform-module-ci.yml and terraform-module-cd.yml run them.
# Python packages go in a virtualenv of the fixture's own, not in the runner's Python.
VENV ?= .venv

.PHONY: help
help:  ## Show this help
	@grep -E '^[a-z-]+:.*## ' Makefile | awk 'BEGIN {FS = ":.*## "}; {printf "%-12s %s\n", $$1, $$2}'

# In a job, bootstrap also puts bin/ first on the PATH of the steps that follow, as a real module's bootstrap may
# install infrahouse-toolkit: the CD self-test's `ih-registry upload` then runs bin/ih-registry, a stand-in.
.PHONY: bootstrap
bootstrap:  ## Create the virtualenv, install the test dependencies, and in a job put bin/ on the PATH
	python3 -m venv $(VENV)
	$(VENV)/bin/pip install -r requirements.txt
	@if [ -n "$$GITHUB_PATH" ]; then echo "$(CURDIR)/bin" >> "$$GITHUB_PATH"; echo "Added $(CURDIR)/bin to PATH"; fi

.PHONY: lint
lint:  ## Check the Terraform formatting
	terraform fmt -check -recursive

.PHONY: test
test:  ## Validate the module and run the tests
	terraform init -backend=false -input=false
	terraform validate
	$(VENV)/bin/pytest -v

.PHONY: clean
clean:  ## Remove the virtualenv, Terraform's files and caches
	rm -rf $(VENV) .terraform .terraform.lock.hcl .pytest_cache tests/__pycache__
