# The Terraform root CI and CD self-tests' terraform_aws root: no env, so the plan's key is plans/<pull request>.plan
# and TF_VAR_environment is unset. Without a state, the plan creates the configuration's one resource. Its
# make bootstrap puts the stand-in ih-plan first on the PATH.
BIN := $(abspath ../../stand-ins)
include ../../terraform.mk

plan: check-environment

.PHONY: check-environment
check-environment:
	@if [ -n "$${TF_VAR_environment+set}" ]; then \
		echo "TF_VAR_environment is set to '$$TF_VAR_environment': a root without env must leave it unset" >&2; \
		exit 1; \
	fi
