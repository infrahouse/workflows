.DEFAULT_GOAL := help

# The fixture module's targets, as terraform-module-ci.yml and terraform-module-cd.yml run them.
# Python packages go in a virtualenv of the fixture's own, not in the runner's Python.
VENV ?= .venv

# module-ci-google's inputs in self-test.yml, as options of ci_env.py and of the tests. No workload identity pool
# trusts them, and nothing here calls Google. Keep them equal to self-test.yml's.
GOOGLE_SELF_TEST_ARGS := \
	--google-provider=projects/0/locations/global/workloadIdentityPools/self-test/providers/self-test \
	--google-service-account=self-test@self-test-project.iam.gserviceaccount.com \
	--google-project=self-test-project

.PHONY: help
help:  ## Show this help
	@grep -E '^[a-z-]+:.*## ' Makefile | awk 'BEGIN {FS = ":.*## "}; {printf "%-12s %s\n", $$1, $$2}'

# Each target first checks its step's variables (ci_env.py), in a job only: module CI gives the test secrets and
# Google's variables to the test step alone, and module CD gives its bootstrap step no secret.
#
# In a job, bootstrap also puts bin/ first on the PATH of the steps that follow, as a real module's bootstrap may
# install infrahouse-toolkit: the CD self-test's `ih-registry upload` then runs bin/ih-registry, a stand-in.
.PHONY: bootstrap
bootstrap:  ## Create the virtualenv, install the test dependencies, and in a job put bin/ on the PATH
	python3 ci_env.py bootstrap
	python3 -m venv $(VENV)
	$(VENV)/bin/pip install -r requirements.txt
	@if [ -n "$$GITHUB_PATH" ]; then echo "$(CURDIR)/bin" >> "$$GITHUB_PATH"; echo "Added $(CURDIR)/bin to PATH"; fi

.PHONY: lint
lint:  ## Check the Terraform formatting
	python3 ci_env.py lint
	terraform fmt -check -recursive

.PHONY: test
test:  ## Validate the module and run the tests
	python3 ci_env.py test $(GOOGLE_ARGS)
	terraform init -backend=false -input=false
	terraform validate
	$(VENV)/bin/pytest -v -rP $(GOOGLE_ARGS)

# module-ci-google's test target: test, with that self-test's Google inputs, so the step's Google variables are
# expected, and tests/test_google_credentials.py checks the credential configuration.
.PHONY: test-google
test-google: GOOGLE_ARGS = $(GOOGLE_SELF_TEST_ARGS)
test-google: test  ## As test, expecting the Google credentials of the module-ci-google self-test
	@echo "TEMPORARY: the test step fails after its checks, to show the last step removing the credentials"
	@ls -l "$$GOOGLE_APPLICATION_CREDENTIALS"
	@exit 1

.PHONY: clean
clean:  ## Remove the virtualenv, Terraform's files and caches
	rm -rf $(VENV) .terraform .terraform.lock.hcl .pytest_cache tests/__pycache__ __pycache__
