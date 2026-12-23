# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## First Steps

**Your first tool call in this repository MUST be reading .claude/CODING_STANDARD.md.
Do not read any other files, search, or take any actions until you have read it.**
This contains InfraHouse's comprehensive coding standards for Terraform, Python, and general formatting rules.

## What This Repository Does

`infrahouse/workflows` holds the reusable GitHub Actions workflows (`on: workflow_call`) that every repository in the
InfraHouse organization calls at `@v1`. It is the **only place where actions are pinned**: callers carry no SHAs,
because GitHub's SHA-pinning policy covers actions but lets a reusable workflow be called by tag. Renovate updates
the pins here, in one grouped pull request a month, and maintainers promote a tested commit to a release and move
`v1` to it.

It is public. The design is "Design: pinning GitHub Actions in one place (SEC-46 slice 6)", attached to the Linear
ticket SEC-46; [README.md](README.md) documents each workflow's inputs, secrets and permissions, with a caller example.

## Common Commands

```bash
make bootstrap          # Install the Python dependencies (in a virtualenv)
make lint               # yamllint, actionlint, the pin check, black, pylint
make test               # Test the pin check, the release script, module CI's and CD's and the drift workflow's steps
make test-fixture       # Run the fixture module's and library's bootstrap, lint and test; plan the drift fixtures
make format             # black and terraform fmt
make release-minor      # A maintainer's promotion (also release-patch, release-major); see RELEASING.md
make clean              # Remove caches and the fixture's files
```

`make lint` needs `actionlint` on the `PATH`; `make test-fixture` needs `terraform`, and Python 3.10 or later as
`python3`.

## Layout

- `.github/workflows/terraform-module-ci.yml`, `terraform-module-cd.yml`: a Terraform module's CI and CD.
- `.github/workflows/terraform-drift.yml`: the drift workflow of every Terraform root repository (IH-216). It plans as
  the caller's CI does and sets `drift` from `ih-plan has-changes`; on `main` with drift, `config-drift-pr` runs
  `ih-github config-drift-pr` in the caller's `config-drift` environment. Its tests are in
  `tests/test_terraform_drift.py`.
- `.github/workflows/terraform-root-ci.yml`, `terraform-root-cd.yml`: the CI and CD of every Terraform root repository
  (SEC-46 slice 6): CI plans a pull request, publishes the plan and stores it with the state manager's role under
  `plans/[<env>/]<pull request>.plan`; CD, for a merged pull request only, applies exactly that plan and removes it.
  The callers' `make` targets do the work, `ih-plan` comes from their `make bootstrap`, and the job's `GITHUB_TOKEN`
  goes to `ih-plan publish` and the pre-plan hook's comment only. Their tests, the handoff from CI to CD end to end
  with a real `terraform`, are in `tests/test_terraform_root.py`.
- `.github/workflows/vulnerability-scanner-public.yml`, `vulnerability-scanner-private.yml`: the OSV scanner for public
  repositories, and `ih-github scan` on the self-hosted runners for private ones.
- `.github/workflows/secrets-scanner.yml`, `vulnerability-scanner-service.yml`, `slack-notify-failure.yml`: the
  service repositories' workflows (TruffleHog; `ih-github scan` and semgrep; the drift wrapper's Slack job), which
  github-control's service templates call. TruffleHog's image is pinned by digest with the action's version, and its
  test fails until both move. The Slack notification never runs in the self-tests (`slack-notify`'s condition: no
  token here). Their tests are in `tests/test_service_workflows.py`.
- `.github/workflows/checkov.yml`, `docs.yml`, `release.yml`, `terraform-module-review.yml`, `notify-on-failure.yml`:
  the module templates' workflows, which github-control's templates call (SEC-46 slice 6). docs' deploy, the release,
  the review and the notification never run in the self-tests: their own conditions skip them, and
  `module-templates-skipped` asserts it. Their tests are in `tests/test_module_templates.py` and, for the review's
  steps, `tests/test_terraform_module_review.py`; both run github-script steps with `node` (`tests/github_script.py`).
- `.github/workflows/trivy.yml`, `python-ci.yml`: hand-written workflows that more than one repository ran (SEC-46
  slice 6): three modules' Trivy scan, with each module's `trivy.yaml`, and infrahouse-core's and pytest-infrahouse's
  CI. `python-ci.yml` asks for no permissions: its job has the caller's, and only a caller with a role grants
  `id-token: write`. The role can't run in the self-tests. Their tests are in `tests/test_trivy.py` and
  `tests/test_python_ci.py`.
- `.github/workflows/python-cd.yml`, `ecr-public-image.yml`, `debian-package.yml`: the publishing workflows (SEC-46
  slice 6): the PyPI CD of infrahouse-core and pytest-infrahouse, two modules' ECR Public image, and the APT packages of
  puppet-code, infrahouse-puppet-data and osv-scanner (and puppet-code's build-only CI). The self-tests publish
  nothing: python-cd's fixture is a version PyPI has, the image is built without a role, and the Debian package goes
  to the fixture's stand-in `ih-s3-reprepro`. `debian-package.yml`, like `python-ci.yml`, asks for no permissions.
  Their tests, which run the steps' scripts with stand-ins (`tests/workflow_step.py`), are in `tests/test_python_cd.py`,
  `tests/test_ecr_public_image.py` and `tests/test_debian_package.py`.
- `.github/workflows/workflow-reference-check.yml`: the workflow-reference check (SEC-46 slice 6), which every
  active repository calls from github-control's `workflow-references.yml` and requires, as
  `workflow-references / check`. It fails a pull request whose workflows call a reusable workflow other than
  `./.github/workflows/<file>` or `infrahouse/workflows/.github/workflows/<file>@v1`, exactly. It checks the
  caller's repository out into `repository/`, and `scripts/check_workflow_references.py` alone from its own commit
  (`job.workflow_repository` at `job.workflow_sha`, checked to be a full SHA first) into `workflow-reference-check/`,
  and runs the one on the other: a pull request here tests its own script. actionlint 1.7.12 doesn't know the two
  `job.workflow_*` properties: `.github/actionlint.yaml` ignores that message for this file only. Its PyYAML pin
  (the `Install PyYAML` step's `env`: the version and both wheels' SHA-256) is in no file Renovate reads: update it
  by hand, with the hashes PyPI lists for the CPython 3.13 manylinux wheels, x86_64 and aarch64, as a patch release.
- `.github/workflows/self-test.yml`: the self-tests.
- `scripts/check_action_pins.py`: the pin check; its tests are in `tests/test_check_action_pins.py`.
- `scripts/release.py`: the `make release-*` targets' promotion; its tests are in `tests/test_release.py`.
- `scripts/check_workflow_references.py`: the workflow-reference check; its tests, on fixture workflow files written
  for each test, are in `tests/test_check_workflow_references.py`.
- `tests/test_runner_labels.py`: every workflow's `runs-on`, and every `runs-on` input's default, that names
  `self-hosted` names `noble` too. Only the production pools' runners have it: terraform-aws-actions-runner's tests
  register runners with `self-hosted`, `Linux` and `X64` in the organization, in the test account (SEC-100).
- `tests/test_terraform_module_ci.py`: which module CI steps get which secrets, and its Google steps' scripts, run.
- `tests/test_module_zero_config.py`: module CI's and CD's role derivation, run for several repository names, the
  `aws-credentials` switch, and both workflows' defaults, which are the configuration every module runs.
- `tests/fixtures/terraform-module/`: the fixture module the module CI and CD self-tests run against. Its `ci_env.py`
  checks each step's variables in a job; `tests/test_google_credentials.py` checks the Google credential file. Its
  `cliff.toml` is the changelog self-test's.
- `tests/fixtures/checkov/`: the Checkov self-test's log group, which fails one check that its `.checkov.yml` skips.
  Nothing initializes it.
- `tests/fixtures/docs/`: the one-page MkDocs project the docs self-test builds.
- `tests/fixtures/trivy/`: the Trivy self-tests' resources. Its `trivy.yaml` skips `skipped/`, which fails a check;
  `scanned/` passes, and has no `trivy.yaml`. Nothing initializes them.
- `tests/fixtures/python-package/`: the one-function library the python-ci self-test runs. Its `step_env.py` checks
  each step in a job: no AWS credentials or token, setup-python's `python3`, and in the test step, Terraform at
  `.terraform-version`'s version.
- `tests/fixtures/python-cd/`: python-cd's library, infrahouse-core 0.1.0 by its metadata, so the upload is skipped.
- `tests/fixtures/ecr-public-image/`: an image of one file, from scratch.
- `tests/fixtures/debian-package/`: the targets debian-package.yml runs; `make package` builds a one-file package for
  `OS_VERSION` with `dpkg-deb` and puts `bin/`, with the stand-in `ih-s3-reprepro`, first on the job's `PATH`.
- `tests/fixtures/terraform-root/`: the root configuration the drift and Terraform root self-tests plan, without AWS.
  Its environments `in-sync` and `drifted` share it and differ only in their committed state; `fetches-main`, in sync,
  fetches `main` from origin in its `make plan`, and checks that git has the checkout's token; `version-at-root`, in
  sync, has no `.terraform-version`, so the drift check reads the repository root's. `root-plain` (no `env`) and
  `root-env` (with the hooks and a smoke test) are the root CI and CD's: their `make bootstrap` puts `stand-ins/`,
  whose `ih-plan` checks CI's calls and stores nothing, first on the `PATH`; the drift environments put `bin/`, whose
  `ih-plan` is a decoy that fails. Every target fails if it has `GITHUB_TOKEN`.
- `.terraform-version`: the drift fixture's Terraform version, at the repository root for `version-at-root`; the
  fixture's `.terraform-version` links to it.

## The pinning rule

Every `uses:` outside this repository is a full 40-character commit SHA with the full version in a comment:

```yaml
uses: actions/checkout@fbc6f3992d24b796d5a048ff273f7fcc4a7b6c09  # v5.1.0
```

- Never a tag or branch (`@v5`), a short SHA, or a partial version comment (`# v5`).
- Resolve the SHA in the action's own repository, never a fork: the commit of the release tag, dereferenced when the
  tag is annotated (`gh api repos/<owner>/<repo>/git/ref/tags/<tag>`, then `git/tags/<sha>` if its type is `tag`).
- Don't call another repository's reusable workflow; bring its job in, with its actions pinned (as
  `vulnerability-scanner-public.yml` does with Google's OSV workflow).
- A composite action's own `uses:` count too: read its `action.yml` at the pinned commit when the action is added or
  updated, Renovate's monthly pull request included, and pick a release whose steps are pinned by SHA (as
  `docs.yml` takes `actions/upload-pages-artifact` v5.0.0, not v3, whose upload step was `@v4`).
- `make lint` runs the pin check over `.github/`; the `workflow-lint` self-test runs it on every pull request. It reads
  only this repository's files, not the actions' own.

## Module CI and CD take no settings

Every module repository's CI and CD caller is the same file, with no `with:` (decided 2026-12-07): no per-repository
settings in the callers or in github-control's `repos.tf`. The roles are derived from the repository's name, in
the `Choose the AWS role` step: `terraform-aws-<module>` assumes `arn:aws:iam::303467602807:role/<module>-tester` in
CI and `arn:aws:iam::493370826424:role/ih-tf-terraform-aws-<module>-github` in CD, and any other name fails. Every
other value is a default: Python 3.13 in both, the noble runners, CI's 360 minutes and 28800-second session, no CI
environment, `production` for CD, Terraform `latest`. CI's 360 minutes fit the longest module test,
terraform-aws-actions-runner's: 3 hours 20 minutes, and about 4 hours with SEC-95's slice 2. A job that hits the limit
is killed in the middle of a test and leaves its resources in the test account, so the limit goes up before a longer
test arrives. The role session must outlast the job, within what the tester roles allow (12 hours).

- **A module that differs is fixed in the module, not configured here.** A longer test, another Python or region, a
  Terraform version matrix, Google credentials or a separate lint step changes in the module repository (its
  Makefile, its tests), not as a new input, a caller setting or a special case here.
- The inputs that exist stay in v1 for compatibility and for the self-tests: `role-arn` (an ARN, or `""`, v1.0's way to
  skip AWS), `aws-credentials: false` to turn AWS off, `working-directory` and the targets. The Google inputs are
  deprecated, and no caller may start using them: a module whose tests need Google credentials builds them in its own
  tests, from the job's OIDC token. terraform-aws-openvpn doesn't yet (its CI uses `google-github-actions/auth@v2`),
  and must before its CI becomes the zero-input caller.
- A default is the configuration every module runs: change it only as a decision for all of them, with
  `tests/test_module_zero_config.py`, and say in the pull request which release it is under `RELEASING.md`: major,
  unless no caller relies on the default (every caller passes the input) or the change raises a limit (a longer
  timeout, or a longer role session that every caller's role allows), and the pull request names the callers.

## Test secrets are an explicit list

`terraform-module-ci.yml` declares every secret it reads under `on.workflow_call.secrets`, each `required: false`, and
maps each one by name into the `env` of the steps that need it: `GH_TOKEN` into the three `make` steps as
`GITHUB_TOKEN`, the test secrets (`CI_TEST_TOKEN`, `OPENVPN_CLIENT_SECRET`) into the test step only. A secret the
caller doesn't have is an empty variable.

- Never a pass-through: no input that names secrets, no `toJSON(secrets)`, no job-level `env` with secrets, and no
  secret in an action's `with:`.
- Adding a name is a minor release, reviewed like any other: the `secrets:` entry, the test step's `env`, `README.md`'s
  secrets table, `tests/test_terraform_module_ci.py` (which pins the list) and the fixture's `ci_env.py`.
- The Google credential file follows the same rule: written after the lint step under `RUNNER_TEMP`, `0600`, given to
  the test step only, and removed by an `if: always()` last step. Inputs reach a `run:` script through `env`, never
  as `${{ }}` in the script.

## Self-tests call the workflows by local path

`self-test.yml` calls each shared workflow as `./.github/workflows/<file>.yml`, so a pull request tests its own
commit. Never call them there as `infrahouse/workflows/...@v1`: that tests the released version, and Renovate would
pin the reference. The self-tests use no AWS role and no secrets: the module jobs pass `aws-credentials: false` or
v1.0's empty `role-arn` (this repository's name derives no role), the drift jobs an empty `role-arn`, and no job passes
`secrets: inherit`. They run on every pull request, Renovate's included, and on every push to `main`, so the commit a
maintainer promotes has its own run.

The workflow-reference check runs here twice once github-control pushes its caller: the self-test
`workflow-reference-check` at the commit under test, and the caller's `workflow-references` at `v1`. Keep the two job
names apart, so each check has a name of its own.

No self-test may reach `terraform-drift.yml`'s `config-drift-pr`, the only job that names the `config-drift`
environment: GitHub would create the environment here, unprotected. It runs only on `main` with drift, so the fixture
environment with drift never runs on `main` (`if: github.ref != 'refs/heads/main'`), and nothing here names an
environment.

A new workflow gets a self-test. Don't add an input that only a test needs if it could weaken the workflow for real
callers: the CD self-test runs the real `ih-registry upload` step against a stand-in in the fixture's `bin/`, which
the fixture's `make bootstrap` puts on the job's `PATH`, instead of an input that replaces the command.

## Releases

[RELEASING.md](RELEASING.md) has the commands. In short:

- after a merge, a maintainer runs `make release-patch`, `make release-minor` or `make release-major`
  (`scripts/release.py`): it creates the immutable release `v1.N.M` on the merge commit, whose self-test run passed,
  then moves `v1` to it with `git push -f origin <sha>:refs/tags/v1`;
- a rollback moves `v1` to the previous release's commit the same way; it needs only Git. Never delete and recreate
  `v1`;
- a new workflow or a new optional input is a minor release, a fix or a pin update a patch, and anything that can break
  a caller (a removed or changed input, more permissions, a renamed job) goes to `v2`.

Claude never creates a release or a tag, never moves `v1`, and never runs `make release-*` or `scripts/release.py`.
Its tests (`tests/test_release.py`) run against a fake git and gh, and fail on any real git or gh call.

## What github-control manages here

[github-control](https://github.com/infrahouse/github-control) creates this repository and overwrites these files on
every apply. Don't edit them here; change them in github-control:

- `renovate.json`: the shared configuration plus this repository's override
  (`modules/plain-repo/files/overrides/workflows/renovate.json`), which turns the `github-actions` manager on here,
  in one grouped monthly pull request, and off for `vuln-scanner-pr.yml`.
- `.github/CODEOWNERS`: `.github/` belongs to `@infrahouse/maintainers`.
- `.github/workflows/vuln-scanner-pr.yml`: the organization's scanner workflow, and
  `.github/workflows/workflow-references.yml`, the workflow-reference check's caller, once `v1` has the check. Both
  call `@v1`, so the pin check skips them (`MANAGED_WORKFLOWS` in the `Makefile`).
- `.claude/CODING_STANDARD.md` and `.claude/instructions.md`.

It also manages the rulesets: the `main` branch rulesets (an approval, passing checks), "Version Tags" (only
maintainers create, move or delete `v*` tags), "Release Tags" (nobody moves or deletes `vX.Y.Z`) and "No Version
Branches" (no branch named like `v1`, which a call to `@v1` would use while the tag doesn't exist). The self-test
checks become required checks there. Immutable releases are turned on by hand in the repository's settings.
