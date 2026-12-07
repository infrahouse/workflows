# The make targets of the drift fixture's environments, which each environment's Makefile includes, as a service
# repository's environments include its makefiles/. terraform-drift.yml runs `make bootstrap`, then `make plan`, which
# runs terraform init itself and saves the plan as tf.plan.
.DEFAULT_GOAL := help

FIXTURE := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))

.PHONY: help
help:  ## Show this help
	@grep -hE '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "%-18s %s\n", $$1, $$2}'

# In a job, bootstrap checks that it runs in the job's virtualenv, which terraform-drift.yml creates, and puts bin/
# first on the PATH of the steps that follow, as a caller's bootstrap may install an older infrahouse-toolkit. The
# drift check must still run its own toolkit's ih-plan: bin/ih-plan is a decoy that fails.
.PHONY: bootstrap
bootstrap:  ## In a job: check the job's virtualenv, and put the decoy ih-plan first on the PATH
	@if [ -n "$$GITHUB_PATH" ]; then \
		if [ "$$VIRTUAL_ENV" != "$$RUNNER_TEMP/venv" ] || [ "$$(command -v python)" != "$$VIRTUAL_ENV/bin/python" ]; then \
			echo "make bootstrap isn't in the job's virtualenv: VIRTUAL_ENV is '$$VIRTUAL_ENV'" >&2; \
			exit 1; \
		fi; \
		echo "$(FIXTURE)/bin" >> "$$GITHUB_PATH"; \
		echo "In $$VIRTUAL_ENV; put the decoy $(FIXTURE)/bin/ih-plan first on the PATH"; \
	fi

.PHONY: init
init:
	terraform init -input=false

.PHONY: plan
plan: init  ## Plan, and save the plan as tf.plan
	terraform plan -no-color -out=tf.plan

# For `make test-fixture` on a workstation: terraform plan -detailed-exitcode exits 0 without changes, 2 with.
.PHONY: expect-no-changes
expect-no-changes: init  ## Check that the plan has no changes
	terraform plan -input=false -detailed-exitcode

.PHONY: expect-changes
expect-changes: init  ## Check that the plan has changes
	terraform plan -input=false -detailed-exitcode; test $$? -eq 2

.PHONY: clean
clean:  ## Remove Terraform's files and the plan
	rm -rf .terraform .terraform.lock.hcl tf.plan
