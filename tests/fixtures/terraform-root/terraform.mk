# The make targets of the fixture's environments, which each environment's Makefile includes, as a service
# repository's environments include its makefiles/. Both the drift self-tests and the Terraform root CI and CD
# self-tests run them:
#
# - terraform-drift.yml runs `make bootstrap`, then `make plan`, which runs terraform init itself and saves the plan
#   as tf.plan;
# - terraform-root-ci.yml runs `make bootstrap`, `make lint` and `make plan`, which also writes what terraform printed
#   as plan.stdout and plan.stderr, as the callers' does; terraform-root-cd.yml runs `make apply` on tf.plan.
.DEFAULT_GOAL := help
# For pipefail in plan.
SHELL := /bin/bash

FIXTURE := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
# The directory `make bootstrap` puts first on the job's PATH: the drift environments' decoy ih-plan, which fails, by
# default; the root CI and CD environments set the stand-in ih-plan's.
BIN ?= $(FIXTURE)/bin

# The shared workflows give the job's GITHUB_TOKEN to ih-plan publish and to the hook comment only: a make target that
# has it fails.
NO_TOKEN = @if [ -n "$$GITHUB_TOKEN" ]; then echo "GITHUB_TOKEN reached make $@: no make step may have it" >&2; \
	exit 1; fi

.PHONY: help
help:  ## Show this help
	@grep -hE '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "%-18s %s\n", $$1, $$2}'

# In a job, bootstrap checks that it runs in the job's virtualenv, which the shared workflows create, and puts $(BIN)
# first on the PATH of the steps that follow, as a caller's bootstrap installs its infrahouse-toolkit.
.PHONY: bootstrap
bootstrap:  ## In a job: check the job's virtualenv, and put $(BIN) first on the PATH
	$(NO_TOKEN)
	@if [ -n "$$GITHUB_PATH" ]; then \
		if [ "$$VIRTUAL_ENV" != "$$RUNNER_TEMP/venv" ] || [ "$$(command -v python)" != "$$VIRTUAL_ENV/bin/python" ]; then \
			echo "make bootstrap isn't in the job's virtualenv: VIRTUAL_ENV is '$$VIRTUAL_ENV'" >&2; \
			exit 1; \
		fi; \
		echo "$(BIN)" >> "$$GITHUB_PATH"; \
		echo "In $$VIRTUAL_ENV; put $(BIN) first on the PATH"; \
	fi

.PHONY: lint
lint:  ## Check the configuration's formatting
	$(NO_TOKEN)
	terraform fmt -check -no-color $(FIXTURE)

.PHONY: init
init:
	$(NO_TOKEN)
	terraform init -input=false

.PHONY: plan
plan: init  ## Plan, and save the plan as tf.plan and what terraform printed as plan.stdout and plan.stderr
	set -o pipefail; terraform plan -no-color -out=tf.plan 2> plan.stderr | tee plan.stdout || (cat plan.stderr; exit 1)

.PHONY: apply
apply:  ## Apply tf.plan
	$(NO_TOKEN)
	terraform apply -auto-approve -no-color -input=false tf.plan

# For `make test-fixture` on a workstation: terraform plan -detailed-exitcode exits 0 without changes, 2 with.
.PHONY: expect-no-changes
expect-no-changes: init  ## Check that the plan has no changes
	terraform plan -input=false -detailed-exitcode

.PHONY: expect-changes
expect-changes: init  ## Check that the plan has changes
	terraform plan -input=false -detailed-exitcode; test $$? -eq 2

.PHONY: clean
clean:  ## Remove Terraform's files, the plan and the hooks' artifacts
	rm -rf .terraform .terraform.lock.hcl tf.plan plan.stdout plan.stderr hook-artifacts
