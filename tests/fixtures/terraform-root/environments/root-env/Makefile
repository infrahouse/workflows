# The Terraform root CI and CD self-tests' service environment, env root-env: the plan's key is
# plans/root-env/<pull request>.plan, TF_VAR_environment is root-env, and it has the targets a service repository's
# environment may have: the pre-plan hook, whose hook-artifacts/ CI stores with the plan, the pre-apply hook, which
# checks that CD restored them, and the smoke test. Its make bootstrap puts the stand-in ih-plan first on the PATH.
BIN := $(abspath ../../stand-ins)
include ../../terraform.mk

ENV ?=
EXPECTED_ENV := root-env
HOOK_VARIABLES := HOOK_PR_NUMBER HOOK_BASE_SHA HOOK_HEAD_SHA HOOK_REPOSITORY

plan: check-environment

.PHONY: check-environment
check-environment:
	@if [ "$$TF_VAR_environment" != "$(EXPECTED_ENV)" ]; then \
		echo "TF_VAR_environment is '$$TF_VAR_environment', not $(EXPECTED_ENV)" >&2; \
		exit 1; \
	fi

.PHONY: check-hook
check-hook:
	$(NO_TOKEN)
	@if [ "$(ENV)" != "$(EXPECTED_ENV)" ]; then echo "the hook got ENV='$(ENV)', not $(EXPECTED_ENV)" >&2; exit 1; fi
	@for name in $(HOOK_VARIABLES); do \
		if [ -z "$${!name}" ]; then echo "the hook has no $$name" >&2; exit 1; fi; \
	done

.PHONY: pre-plan
pre-plan: check-hook  ## The pre-plan hook: record what it reviewed in hook-artifacts/
	mkdir -p hook-artifacts
	echo "pre-plan reviewed pull request $$HOOK_PR_NUMBER for $(ENV)" > hook-artifacts/reviewed.txt

.PHONY: pre-apply
pre-apply: check-hook  ## The pre-apply hook: check that hook-artifacts/ is what pre-plan left
	@expected="pre-plan reviewed pull request $$HOOK_PR_NUMBER for $(ENV)"; \
	if [ "$$(cat hook-artifacts/reviewed.txt 2>/dev/null)" != "$$expected" ]; then \
		echo "hook-artifacts/reviewed.txt isn't what pre-plan wrote: '$$expected'" >&2; \
		exit 1; \
	fi; \
	echo "pre-apply: $$expected"

.PHONY: smoke
smoke:  ## The smoke test: the configuration's resource is in the state
	$(NO_TOKEN)
	@if [ "$(ENV)" != "$(EXPECTED_ENV)" ]; then echo "smoke got ENV='$(ENV)', not $(EXPECTED_ENV)" >&2; exit 1; fi
	terraform state list | grep -qx terraform_data.this
	@echo "smoke: terraform_data.this is applied"
