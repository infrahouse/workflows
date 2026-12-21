.DEFAULT_GOAL := help

# The files github-control pushes here, callers of the shared workflows at @v1 (see CLAUDE.md); the pin check skips
# them. workflow-references.yml arrives once v1 has the workflow-reference check.
MANAGED_WORKFLOWS ?= .github/workflows/vuln-scanner-pr.yml .github/workflows/workflow-references.yml
# The workflow-reference check's script, formatted to 110 columns: workflow-reference-check.yml carries a copy of it,
# indented by 10, and yamllint allows 120.
REFERENCE_CHECK ?= scripts/check_workflow_references.py
PYTHON_FILES ?= scripts/check_action_pins.py scripts/release.py tests/test_check_action_pins.py tests/test_release.py \
	tests/test_terraform_drift.py tests/test_check_workflow_references.py \
	tests/test_module_zero_config.py tests/github_script.py tests/test_module_templates.py \
	tests/test_terraform_module_review.py tests/test_service_workflows.py tests/conftest.py \
	tests/test_terraform_module_ci.py tests/fixtures/terraform-module/ci_env.py tests/fixtures/terraform-module/tests \
	tests/test_trivy.py tests/test_python_ci.py tests/fixtures/python-package/step_env.py \
	tests/fixtures/python-package/src tests/fixtures/python-package/tests tests/workflow_step.py tests/test_python_cd.py \
	tests/fixtures/python-cd/src tests/test_ecr_public_image.py tests/test_debian_package.py tests/test_terraform_root.py
# The drift fixture's environments: the plans of in-sync, fetches-main and version-at-root have no changes,
# drifted's has.
DRIFT_FIXTURE := tests/fixtures/terraform-root/environments

.PHONY: help
help:  ## Show this help
	@grep -E '^[a-z-]+:.*## ' Makefile | awk 'BEGIN {FS = ":.*## "}; {printf "%-16s %s\n", $$1, $$2}'

.PHONY: install-hooks
install-hooks:  ## Install the git hooks from hooks/, if the repository has any
	@if [ -d hooks ]; then for hook in hooks/*; do ln -sf "../../$$hook" .git/hooks/; done; fi

.PHONY: bootstrap
bootstrap: install-hooks  ## Install the Python dependencies (in a virtualenv)
	pip install -r requirements.txt

.PHONY: lint
lint:  ## yamllint, actionlint, the pin check, black and pylint
	yamllint --strict .
	actionlint
	python scripts/check_action_pins.py $(addprefix --exclude ,$(MANAGED_WORKFLOWS)) .github
	black --check $(PYTHON_FILES)
	black --check --line-length 110 $(REFERENCE_CHECK)
	pylint $(PYTHON_FILES) $(REFERENCE_CHECK)

.PHONY: test
test:  ## Test the pin check, the release script, and the shared workflows' steps (needs node)
	pytest -v

.PHONY: test-fixture
test-fixture:  ## Run the fixtures' targets: the module's, the library's, the docs build, the drift plans
	$(MAKE) -C tests/fixtures/terraform-module bootstrap lint test
	$(MAKE) -C tests/fixtures/python-package bootstrap lint test
	$(MAKE) -C tests/fixtures/docs bootstrap build
	$(MAKE) -C $(DRIFT_FIXTURE)/in-sync expect-no-changes
	$(MAKE) -C $(DRIFT_FIXTURE)/drifted expect-changes
	$(MAKE) -C $(DRIFT_FIXTURE)/fetches-main expect-no-changes
	$(MAKE) -C $(DRIFT_FIXTURE)/version-at-root expect-no-changes

# Release targets, for a maintainer after a pull request merges (RELEASING.md): each checks main's commit and its
# self-test run, shows the plan, asks, creates the immutable release vX.Y.Z, then moves the major tag (v1) to it.
# RELEASE_COMMIT releases another commit on main than origin/main's. Claude never runs them.
RELEASE_COMMIT ?=

.PHONY: release-patch
release-patch:  ## Release a patch version (x.x.PATCH)
	python scripts/release.py patch $(if $(RELEASE_COMMIT),--commit $(RELEASE_COMMIT))

.PHONY: release-minor
release-minor:  ## Release a minor version (x.MINOR.0)
	python scripts/release.py minor $(if $(RELEASE_COMMIT),--commit $(RELEASE_COMMIT))

.PHONY: release-major
release-major:  ## Release a major version (MAJOR.0.0), with a new major tag
	python scripts/release.py major $(if $(RELEASE_COMMIT),--commit $(RELEASE_COMMIT))

.PHONY: format
format:  ## Format the Python and Terraform files
	black $(PYTHON_FILES)
	black --line-length 110 $(REFERENCE_CHECK)
	terraform fmt -recursive tests/fixtures

.PHONY: clean
clean:  ## Remove caches and the fixture's files
	find . -type d -name __pycache__ -not -path "./.venv/*" -exec rm -rf {} +
	rm -rf .pytest_cache
	$(MAKE) -C tests/fixtures/terraform-module clean
	$(MAKE) -C tests/fixtures/python-package clean
	$(MAKE) -C tests/fixtures/docs clean
	$(MAKE) -C tests/fixtures/debian-package clean
	$(MAKE) -C $(DRIFT_FIXTURE)/in-sync clean
	$(MAKE) -C $(DRIFT_FIXTURE)/drifted clean
	$(MAKE) -C $(DRIFT_FIXTURE)/fetches-main clean
	$(MAKE) -C $(DRIFT_FIXTURE)/version-at-root clean
