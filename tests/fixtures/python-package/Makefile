.DEFAULT_GOAL := help

# The fixture library's targets, as python-ci.yml runs them in the python-ci self-test.
# Python packages go in a virtualenv of the fixture's own, made with the step's python3: setup-python's in a job.
VENV ?= .venv
# The python-ci self-test passes this repository's .terraform-version as terraform-version (tests/test_python_ci.py
# checks it), and the test step checks that terraform is that version.
TERRAFORM_VERSION := $(shell cat ../../../.terraform-version)

.PHONY: help
help:  ## Show this help
	@grep -E '^[a-z-]+:.*## ' Makefile | awk 'BEGIN {FS = ":.*## "}; {printf "%-12s %s\n", $$1, $$2}'

# Each target first checks its step (step_env.py), in a job only: no AWS credentials and no GitHub token in any step,
# none left in git's configuration, and setup-python's python3; in the test step, the Terraform version too.
.PHONY: bootstrap
bootstrap:  ## Create the virtualenv and install the test dependencies
	python3 step_env.py bootstrap
	python3 -m venv $(VENV)
	$(VENV)/bin/pip install -r requirements.txt

.PHONY: lint
lint:  ## Compile the sources and the tests
	python3 step_env.py lint
	$(VENV)/bin/python -m compileall -q src tests

.PHONY: test
test:  ## Run the tests
	python3 step_env.py test --terraform-version $(TERRAFORM_VERSION)
	$(VENV)/bin/pytest -v

.PHONY: clean
clean:  ## Remove the virtualenv and the caches
	rm -rf $(VENV) .pytest_cache
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
