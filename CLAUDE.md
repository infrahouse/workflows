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
make test               # Test the pin check (pytest)
make test-fixture       # Run the fixture module's bootstrap, lint and test, as the module CI self-test does
make format             # black and terraform fmt
make clean              # Remove caches and the fixture's files
```

`make lint` needs `actionlint` on the `PATH`; `make test-fixture` needs `terraform`.

## Layout

- `.github/workflows/terraform-module-ci.yml`, `terraform-module-cd.yml`: a Terraform module's CI and CD.
- `.github/workflows/vulnerability-scanner-public.yml`, `vulnerability-scanner-private.yml`: the OSV scanner for public
  repositories, and `ih-github scan` on the self-hosted runners for private ones.
- `.github/workflows/self-test.yml`: the self-tests.
- `scripts/check_action_pins.py`: the pin check; its tests are in `tests/test_check_action_pins.py`.
- `tests/fixtures/terraform-module/`: the fixture module the module CI and CD self-tests run against.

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
- `make lint` runs the pin check over `.github/`; the `workflow-lint` self-test runs it on every pull request.

## Self-tests call the workflows by local path

`self-test.yml` calls each shared workflow as `./.github/workflows/<file>.yml`, so a pull request tests its own
commit. Never call them there as `infrahouse/workflows/...@v1`: that tests the released version, and Renovate would
pin the reference. The self-tests use no AWS role and no secrets: `role-arn` is empty, and no job passes
`secrets: inherit`. They run on every pull request, Renovate's included, and on every push to `main`, so the commit a
maintainer promotes has its own run.

A new workflow gets a self-test. Don't add an input that only a test needs if it could weaken the workflow for real
callers: the CD self-test runs the real `ih-registry upload` step against a stand-in in the fixture's `bin/`, which
the fixture's `make bootstrap` puts on the job's `PATH`, instead of an input that replaces the command.

## Releases

[RELEASING.md](RELEASING.md) has the commands. In short:

- after a merge, a maintainer creates the immutable release `v1.N.M` on the merge commit, whose self-test run passed,
  then moves `v1` to it: `git push -f origin <sha>:refs/tags/v1`;
- a rollback moves `v1` to the previous release's commit the same way; it needs only Git. Never delete and recreate
  `v1`;
- a new workflow or a new optional input is a minor release, a fix or a pin update a patch, and anything that can break
  a caller (a removed or changed input, more permissions, a renamed job) goes to `v2`.

Claude never creates a release or a tag, and never moves `v1`.

## What github-control manages here

[github-control](https://github.com/infrahouse/github-control) creates this repository and overwrites these files on
every apply. Don't edit them here; change them in github-control:

- `renovate.json`: the shared configuration plus this repository's override
  (`modules/plain-repo/files/overrides/workflows/renovate.json`), which turns the `github-actions` manager on here,
  in one grouped monthly pull request, and off for `vuln-scanner-pr.yml`.
- `.github/CODEOWNERS`: `.github/` belongs to `@infrahouse/maintainers`.
- `.github/workflows/vuln-scanner-pr.yml`: the organization's scanner workflow. github-control pins it, so the pin
  check skips it (`MANAGED_WORKFLOWS` in the `Makefile`).
- `.claude/CODING_STANDARD.md` and `.claude/instructions.md`.

It also manages the rulesets: the `main` branch rulesets (an approval, passing checks), "Version Tags" (only
maintainers create, move or delete `v*` tags), "Release Tags" (nobody moves or deletes `vX.Y.Z`) and "No Version
Branches" (no branch named like `v1`, which a call to `@v1` would use while the tag doesn't exist). The self-test
checks become required checks there. Immutable releases are turned on by hand in the repository's settings.
