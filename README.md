# infrahouse/workflows

Reusable GitHub Actions workflows for the InfraHouse organization.

InfraHouse's self-hosted runners are shared across repositories and kept from job to job, so a compromised action
that a workflow pulls by tag could capture the secrets and AWS roles of later jobs. Every action must therefore be
pinned to a full commit SHA. Instead of pinning, and updating, every action in every repository, the repositories call
the reusable workflows here, and only this repository pins actions:

- every `uses:` of an action here is a full 40-character commit SHA, with the full version in a comment
  (`# v5.1.0`);
- Renovate updates the pins here, in one grouped pull request a month, and the self-tests run on it;
- maintainers promote a tested commit to an immutable release `v1.N.M` and move the `v1` tag to it
  ([RELEASING.md](RELEASING.md)).

**Callers use `@v1`**, never a SHA, a release tag or `@main`:

```yaml
uses: infrahouse/workflows/.github/workflows/terraform-module-ci.yml@v1
```

GitHub's SHA-pinning policy applies to actions, not to reusable workflows, so the callers carry no SHAs. `v1` moves
only to a tested release, and a change that breaks callers goes to `v2`. Every repository's
[workflow-reference check](#workflow-reference-checkyml) fails a pull request that calls a shared workflow at any
other ref.

The design is "Design: pinning GitHub Actions in one place (SEC-46 slice 6)", attached to the Linear ticket SEC-46.

## Workflows

| Workflow | Replaces |
| --- | --- |
| [`terraform-module-ci.yml`](#terraform-module-ciyml) | a module's `terraform-CI.yml` |
| [`terraform-module-cd.yml`](#terraform-module-cdyml) | a module's `terraform-CD.yml` |
| [`terraform-drift.yml`](#terraform-driftyml) | the service repositories' `terraform-drift.yml` |
| [`terraform-root-ci.yml`](#terraform-root-ciyml) | a Terraform root repository's `terraform-CI.yml` |
| [`terraform-root-cd.yml`](#terraform-root-cdyml) | a Terraform root repository's `terraform-CD.yml` |
| [`vulnerability-scanner-public.yml`](#vulnerability-scanner-publicyml) | `vuln-scanner-pr-public.yml` |
| [`vulnerability-scanner-private.yml`](#vulnerability-scanner-privateyml) | `vuln-scanner-pr-private.yml` |
| [`checkov.yml`](#checkovyml) | a module's `checkov.yml` |
| [`docs.yml`](#docsyml) | a module's `docs.yml` |
| [`release.yml`](#releaseyml) | a module's `release.yml` |
| [`terraform-module-review.yml`](#terraform-module-reviewyml) | a module's `terraform-review.yml` |
| [`notify-on-failure.yml`](#notify-on-failureyml) | a module's `notify-on-failure.yml` |
| [`secrets-scanner.yml`](#secrets-scanneryml) | a service's `secrets-scanner.yml` |
| [`vulnerability-scanner-service.yml`](#vulnerability-scanner-serviceyml) | a service's `vuln-scanner-pr.yml` |
| [`slack-notify-failure.yml`](#slack-notify-failureyml) | the drift wrapper's `notify_on_failure` job |
| [`trivy.yml`](#trivyyml) | a module's hand-written `trivy.yml` |
| [`python-ci.yml`](#python-ciyml) | a Python library's `python-CI.yml` |
| [`python-cd.yml`](#python-cdyml) | a Python library's `python-CD.yml` |
| [`ecr-public-image.yml`](#ecr-public-imageyml) | a module's container image CD |
| [`debian-package.yml`](#debian-packageyml) | a Debian package's CD, and puppet-code's CI |
| [`workflow-reference-check.yml`](#workflow-reference-checkyml) | nothing: every repository's merge-time check |

The two scanners replace the templates of the same names in github-control's `modules/plain-repo/files/`. The drift
workflow replaces github-control's `modules/service-repo/templates/terraform-drift.yml`, and is the one drift workflow
of the `terraform_aws` repositories, which have none today (IH-217). The Terraform root pair replaces the
`terraform_aws` repositories' hand-written CI and CD and the service repositories' generated ones
(`modules/service-repo/templates/`). The five module workflows replace the templates of the same names in
`modules/plain-repo/files/` (the review's is `terraform-review.yml`). The last three replace the service repositories'
templates in `modules/service-repo/templates/`: `secrets-scanner.yml`, `vuln-scanner-pr.yml`, and the drift wrapper's
Slack job. The rest replace hand-written workflows, not templates: `trivy.yml` the `trivy.yml` of three modules,
`python-ci.yml` and `python-cd.yml` the `python-CI.yml` and `python-CD.yml` of infrahouse-core and pytest-infrahouse,
`ecr-public-image.yml` the image CD of two modules, and `debian-package.yml` the CD of three Debian packages and
puppet-code's CI. `workflow-reference-check.yml` replaces nothing: it is the check every repository requires before a
pull request merges.

Only module CI, the review, the Slack notification and Python CD read secrets: each an explicit list of optional ones,
given to the steps that need it by name. Module CI's caller passes them with `secrets: inherit`; the others' callers
pass their one secret by name. A caller must grant at least the permissions a workflow lists; the workflow can't use
more than the caller grants. `python-ci.yml` and `debian-package.yml` list none: their jobs have the caller's, so only
a caller that passes a role grants `id-token: write`. Concurrency stays in the caller.

A job in a called workflow reports its check as `<caller job> / <called job>`, for example
`terraform / Terraform Test`. A repository's required checks change when it starts calling a shared workflow.

### `terraform-module-ci.yml`

Lints and tests a Terraform module: checkout, the module's tester role through OIDC, Terraform, Python, then
`make bootstrap`, `make lint` and `make test`. The job is named `Terraform Test`.

**Every module repository calls it the same way, with no inputs.** This is the whole caller,
`.github/workflows/terraform-CI.yml`, the same file in every module repository:

```yaml
---
name: 'Terraform CI'

on:  # yamllint disable-line rule:truthy
  pull_request:

permissions:
  id-token: write
  contents: read

concurrency:
  group: aws-control
  cancel-in-progress: false

jobs:
  terraform:
    uses: infrahouse/workflows/.github/workflows/terraform-module-ci.yml@v1
    secrets: inherit
```

The role comes from the repository's name, and everything else is a default: Python 3.13, Terraform `latest`, the
`["self-hosted", "Linux", "noble"]` runners, 360 minutes, a 28800-second (8-hour) role session in `us-west-1`, no
deployment environment, and `make lint` and `make test` at the repository's root. The 360 minutes fit the longest
module test, terraform-aws-actions-runner's, which takes 3 hours 20 minutes, and about 4 hours with SEC-95's slice 2;
the role session outlasts the job, and every tester role allows 12 hours. A module that needs something else, such as
a test longer than that, another Python, a Terraform version matrix, another region or Google credentials, is changed
to fit, in the module; it isn't configured in its caller or here (see [CLAUDE.md](CLAUDE.md)).

**Role:** `role-arn`'s default, `derived`, is the repository's tester role. `terraform-aws-<module>` assumes
`arn:aws:iam::303467602807:role/<module>-tester`, which aws-control-303467602807 creates for every module
(`tester_roles`) and which trusts the repository's OIDC subjects. The `Choose the AWS role` step fills it in from
`github.repository`, the caller's. A repository whose name isn't `terraform-aws-<module>` (lowercase letters, digits
and single hyphens) fails there, instead of guessing a role.

- `role-arn` set to an ARN assumes that role instead, as v1.0's callers do.
- `aws-credentials: false` turns AWS off: no role, no derivation, no AWS credentials step. The self-tests use it.
- An empty `role-arn` turns AWS off too, as it did on v1.0 and v1.1. It stays in v1 for compatibility; new callers
  write `aws-credentials: false`. Both at once, `aws-credentials: false` with an ARN, fail.

**Permissions:** `id-token: write`, `contents: read`.

**Secrets:** an explicit list, all optional. Each is an environment variable of the steps below, by the same name
except `GH_TOKEN`, and empty when the caller has none. The actions don't get them.

| Secret | Variable | Steps | Today |
| --- | --- | --- | --- |
| `GH_TOKEN` | `GITHUB_TOKEN` | the three `make` steps | 32 module CIs set it today |
| `CI_TEST_TOKEN` | `CI_TEST_TOKEN` | `make test` only | actions-runner's `make test`; kibana's CI sets it |
| `OPENVPN_CLIENT_SECRET` | `OPENVPN_CLIENT_SECRET` | `make test` only | openvpn's tests |

A caller passes them with `secrets: inherit`, which passes all of its secrets, but a step gets only the ones in this
list. There is no pass-through: no input that names secrets, and no `toJSON(secrets)`. A new name is a reviewed minor
release (see [CLAUDE.md](CLAUDE.md)).

**Inputs:** a module repository's caller passes none. They stay for v1's callers and for the self-tests.

| Input | Default | Description |
| --- | --- | --- |
| `role-arn` | `derived` | The tester role: `derived` from the repository's name, or an ARN. `""` skips AWS. |
| `aws-credentials` | `true` | `false` skips the role and the AWS step. |
| `aws-region` | `us-west-1` | Region of the role's session. |
| `role-duration-seconds` | `28800` | The role's session: 8 hours, longer than the job. Tester roles allow 12. |
| `role-session-name` | `terraform-ci` | Session name, as CloudTrail records it. |
| `timeout-minutes` | `360` | Job timeout, 6 hours. |
| `runs-on` | `'["self-hosted", "Linux", "noble"]'` | Runner labels as JSON: a list, or a string, `'"ubuntu-latest"'`. |
| `environment` | `""` | Deployment environment of the job. `""` runs it without one. |
| `python-version` | `"3.13"` | Python for `actions/setup-python`. `""` skips the step. |
| `terraform-version` | `latest` | Terraform for `hashicorp/setup-terraform`. |
| `lint-target` | `lint` | Make target(s) of the code style check, separated by spaces. |
| `test-target` | `test` | Make target(s) of the tests, separated by spaces. |
| `working-directory` | `.` | Where the make targets run, relative to the repository root. |
| `gcp-workload-identity-provider` | `""` | Deprecated. Google workload identity provider. `""` skips Google. |
| `gcp-service-account` | `""` | Deprecated. Service account the tests impersonate. Required with the provider. |
| `gcp-project` | `""` | Deprecated. Google Cloud project ID, the tests' `GOOGLE_PROJECT`. Required with the provider. |

#### Google Cloud workload identity (deprecated)

No caller uses the three `gcp-*` inputs, and none should start. A module whose tests need Google credentials builds
them in its own tests, from the job's OIDC token, which every step of the job can request (`id-token: write`).
terraform-aws-openvpn doesn't yet: its CI gets them from a `google-github-actions/auth@v2` step, and must build them in
its tests before it becomes the zero-input caller. The inputs stay in v1 for compatibility, and work as follows.

With `gcp-workload-identity-provider` set, the test step gets Google Cloud credentials through workload identity
federation. No third-party action is involved:

1. After the lint step, a step writes Google's external-account credential configuration
   ([AIP-4117](https://google.aip.dev/auth/4117)) with the fields and values `google-github-actions/auth` v2 writes:
   - `credential_source`: the job's OIDC token request URL (`ACTIONS_ID_TOKEN_REQUEST_URL`), with the provider's
     default audience, `https://iam.googleapis.com/<provider>`, and the job's request token as its `Authorization`
     header. Google's libraries and Terraform's google provider fetch a fresh GitHub token from it whenever they need
     one, so tests that run for hours keep working;
   - `audience` `//iam.googleapis.com/<provider>`, `token_url` `https://sts.googleapis.com/v1/token`;
   - `service_account_impersonation_url` for `gcp-service-account`.

   The file is `$RUNNER_TEMP/terraform-module-ci-google/credentials.json`, mode `0600` in a `0700` directory.
2. The test step, and only it, gets `GOOGLE_APPLICATION_CREDENTIALS` (the file) and `GOOGLE_PROJECT` (`gcp-project`).
   The bootstrap and lint steps run before the file exists.
3. The job's last step removes the directory with `if: always()`, so also after a failed step or a cancelled job:
   the runners are shared and kept from job to job, and the file holds the job's OIDC request token. The runner also
   empties `RUNNER_TEMP` at the start and end of each job.

The provider must accept the default audience (a provider with no allowed audiences does), and its attribute
condition sees the caller's claims: in a called workflow, `repository` and `sub` stay the caller's. The other variables
`google-github-actions/auth` exports (`GOOGLE_CLOUD_PROJECT`, `CLOUDSDK_*` and so on) aren't set. Without the provider
the step is skipped and the tests get no Google variable at all; a service account or project without it fails.

### `terraform-module-cd.yml`

Publishes a module to registry.infrahouse.com when a tag is pushed: checkout, the module's registry role, Python,
`make bootstrap`, then `ih-registry upload`, in the `production` environment. The job is named `Publish Module`.

**Every module repository calls it the same way, with no inputs.** This is the whole caller,
`.github/workflows/terraform-CD.yml`:

```yaml
---
name: 'Terraform CD'

on:  # yamllint disable-line rule:truthy
  push:
    tags:
      - "*"

permissions:
  id-token: write
  contents: read

jobs:
  publish:
    uses: infrahouse/workflows/.github/workflows/terraform-module-cd.yml@v1
```

**Role:** `role-arn`'s default, `derived`, is the repository's registry role. `terraform-aws-<module>` assumes
`arn:aws:iam::493370826424:role/ih-tf-terraform-aws-<module>-github`, the role every module's CD assumes today. It
trusts the repository's OIDC subjects (`repo:infrahouse/<repository>:*`), with or without an environment. A repository
named otherwise fails, an ARN in `role-arn` names another role, and `aws-credentials: false` or an empty `role-arn`
turns AWS off, as in module CI.

**Permissions:** `id-token: write`, `contents: read`.

**Secrets:** none. The caller needs no `secrets: inherit`.

**Inputs:** a module repository's caller passes none. They stay for v1's callers and for the self-tests.

| Input | Default | Description |
| --- | --- | --- |
| `role-arn` | `derived` | The registry role: `derived` from the repository's name, or an ARN. `""` skips AWS. |
| `aws-credentials` | `true` | `false` skips the role and the AWS step; an upload then has no credentials. |
| `aws-region` | `us-west-1` | Region of the role's session. |
| `role-session-name` | `github-actions` | Session name, as CloudTrail records it. |
| `timeout-minutes` | `60` | Job timeout. |
| `runs-on` | `'["self-hosted", "Linux", "noble"]'` | Runner labels as JSON. |
| `environment` | `production` | Deployment environment of the job. `""` runs it without one. |
| `python-version` | `"3.13"` | Python for `actions/setup-python`, module CI's. `""` skips the step. |
| `working-directory` | `.` | Where `make bootstrap` and the upload run. |

`ih-registry` is infrahouse-toolkit's: the self-hosted runners have it, and a module whose requirements list
infrahouse-toolkit installs it in `make bootstrap`.

### `terraform-drift.yml`

Checks a Terraform root configuration for drift, and turns drift into a pull request that CI plans (IH-211, IH-216).
Every Terraform root repository calls it on a schedule: the service repositories, one root configuration per
environment, and the `terraform_aws` repositories, one at the repository's root. The inputs carry every difference
between them; nothing in the workflow is specific to a caller.

- **`Terraform Drift Detection`** (job `terraform-drift`) plans as the caller's CI does: checkout, CI's role through
  OIDC in CI's environment, Terraform from `.terraform-version` in `working-directory`, or without one there the
  repository root's, as the service repositories' CI reads it (without setup-terraform's wrapper), Python in a
  virtualenv of the job's, `make bootstrap`, `make plan`. Then `ih-plan has-changes tf.plan` sets `drift`, `true` or
  `false`, the job's output and the workflow's. It writes nothing. The checkout keeps the job's `GITHUB_TOKEN` for
  git, as the callers' CI checkouts do, so that `make plan` can fetch from origin: LoopProof production's runs
  `www-release`, which fetches `main`, and a private repository's fetch needs the token. The token is
  `contents: read`.
- **`Open or update the drift pull request`** (job `config-drift-pr`) runs only on `main` (`github.ref` is
  `refs/heads/main`) and only when `drift` is `true`, in the caller's environment `config-drift`. It assumes the
  environment's `CONFIG_DRIFT_ROLE_ARN` and runs
  `ih-github config-drift-pr --branch config-drift/<env> --environment <env>`, which opens the pull request from
  `config-drift/<env>` into `main` with the label `config-drift`, or pushes a new empty commit to the open one, as
  the GitHub App `infrahouse-config-drift`: GitHub starts CI for what an App pushes or opens, not for the job's
  `GITHUB_TOKEN`. The toolkit mints the App's token for the caller's repository only and keeps it in the process; no
  step handles a token. The job checks nothing out and runs none of the caller's code.

Only `config-drift-pr` names the environment `config-drift`. A run of another branch, through `workflow_dispatch`,
only checks: the environment, which allows `main` only, would refuse it anyway.

Both commands come from infrahouse-toolkit **2.74.0**, installed in a virtualenv of the workflow's own,
`$RUNNER_TEMP/terraform-drift-toolkit`, and run by that path: whatever the caller's `make bootstrap` installs, an
older toolkit without `ih-plan has-changes` included. A newer toolkit is a patch release here.

**Permissions:** `contents: read`, `id-token: write`.

**Secrets:** none. The caller needs no `secrets: inherit`.

**Output:** `drift`, `true` if the plan has changes, `false` if not.

| Input | Default | Description |
| --- | --- | --- |
| `env` | required | The environment's name: the drift branch `config-drift/<env>`, the commit's and the PR's texts. |
| `ci-environment` | required | The drift check's environment, CI's: the one CI's role trusts. `""` runs without one. |
| `role-arn` | required | CI's role, which plans. `""` skips the AWS step. |
| `working-directory` | `.` | The root configuration: `make bootstrap`, `make plan`, `.terraform-version`. |
| `aws-region` | `us-west-1` | Region of both roles' sessions. The App's key is in its alias ARN's region. |
| `role-session-name` | `terraform-drift` | Session name of CI's role, as CloudTrail records it. |
| `runs-on` | `'["self-hosted", "Linux", "noble"]'` | Runner labels of both jobs, as JSON. |
| `timeout-minutes` | `15` | The drift check's timeout; `config-drift-pr`'s is 10 minutes. |
| `python-version` | `"3.14"` | Python for `actions/setup-python`, in both jobs. |

#### What a calling repository must have

1. **`make bootstrap` and `make plan`** in `working-directory`. `make bootstrap` installs the repository's Python
   packages into the job's virtualenv (`VIRTUAL_ENV`, first on the `PATH`). `make plan` runs `terraform init` itself
   and saves the plan as `tf.plan` in that directory, as the service repositories' and the `terraform_aws`
   repositories' makefiles do; it runs with `TF_INPUT=false`. A repository whose CI runs other targets, such as
   `make bootstrap-ci`, is brought into line, not special-cased (IH-217).
2. **`.terraform-version`**, with one exact version, such as `1.17.3`: in `working-directory` (a link is fine, as in
   LoopProof's environments), or, without one there, at the repository root, where the service repositories' CI
   reads it (aws-service-infrahouse-app's). A link in `working-directory` that leads nowhere fails rather than falls
   back to the root's. The error names both paths.
3. **CI's role** (`role-arn`), trusting the drift check's OIDC subject, which is CI's own:
   `repo:infrahouse/<repository>:environment:<ci-environment>`, for a scheduled run of `main` too.
4. **The environment `config-drift`**, which allows `main` only, with the variables `CONFIG_DRIFT_ROLE_ARN`, the role
   `ih-tf-config-drift-<repository>` that trusts only this environment and may only sign with the App's key, and
   `CONFIG_DRIFT_KMS_ALIAS_ARN`, the alias of that key. github-control creates the environment and sets both;
   aws-control-493370826424 creates the role. Without the environment, GitHub would create it, unprotected, the
   first time `config-drift-pr` runs.
5. **The label `config-drift`**, which github-control creates: `ih-github config-drift-pr` opens no pull request
   without it.
6. **The App `infrahouse-config-drift`** installed: it is on every repository of the organization.
7. **A caller workflow** that runs on `schedule` (and `workflow_dispatch`), grants `contents: read` and
   `id-token: write`, and sets `concurrency`, with `cancel-in-progress: false`. Concurrency stays in the caller, so
   that it can share a group with the repository's CI and CD: a drift plan holds the state lock. A caller with a
   matrix sets `fail-fast: false`: a Terraform run must never be cancelled, and with GitHub's default one
   environment's failure cancels the others' plans, which leaves their state locked.

#### Variables and the OIDC subject in a called workflow

What GitHub's documentation says, and what it means here:

- **Variables are the caller's.** "For reusable workflows, the variables from the caller workflow's repository are
  used" ([variables](https://docs.github.com/en/actions/reference/workflows-and-actions/variables)). Environment
  variables "are only available to workflow jobs that use the environment"
  ([environments](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)),
  and "the job that calls the reusable workflow can't use the `environment` keyword"
  ([reusing workflows](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows)), so
  `config-drift-pr` names `config-drift` itself and reads its `vars.CONFIG_DRIFT_ROLE_ARN` and
  `vars.CONFIG_DRIFT_KMS_ALIAS_ARN`. The caller's workflow-level `env` is "not propagated to the called workflow"
  ([reusing workflow configurations](https://docs.github.com/en/actions/reference/workflows-and-actions/reusing-workflow-configurations)):
  everything else comes through the inputs, and a caller's `with:` may read its repository's `vars`.
- **The `github` context is the caller's.** "When a reusable workflow is triggered by a caller workflow, the `github`
  context is always associated with the caller workflow" (reusing workflow configurations): `github.ref` in
  `config-drift-pr`'s condition, and `GITHUB_REPOSITORY` and `GITHUB_SHA` in `ih-github config-drift-pr`, are the
  caller's run's.
- **The OIDC subject is the caller's.** A called workflow's token "will include the standard claims that contain
  information about the calling workflow, and will also include a custom claim called `job_workflow_ref`"
  ([OIDC with reusable workflows](https://docs.github.com/en/actions/how-tos/secure-your-work/security-harden-deployments/oidc-with-reusable-workflows)),
  and "the subject claim includes the environment name when the job references an environment"
  ([OIDC reference](https://docs.github.com/en/actions/reference/security/oidc)). So `config-drift-pr` presents
  `repo:infrahouse/<caller>:environment:config-drift`, the subject `ih-tf-config-drift-<caller>` trusts, and the drift
  check presents `repo:infrahouse/<caller>:environment:<ci-environment>`, as CI's job does. `job_workflow_ref` names
  this workflow; no role checks it.
- **The immutable subject**, `repo:OWNER@OWNER-ID/REPO@REPO-ID:...` (OIDC reference), is the default for repositories
  created after July 15, 2026, and an opt-in for the organization or a repository (`use_immutable_subject`). Its IDs
  are those of the repository in the standard claims, the caller's. `ih-tf-config-drift-<repository>` trusts both
  formats, with both IDs pinned.
- **Permissions:** "The `GITHUB_TOKEN` permissions passed from the caller workflow can be only downgraded (not
  elevated) by the called workflow" (reusing workflow configurations).
- **An environment that doesn't exist is created:** "Running a workflow that references an environment that does not
  exist will create an environment with the referenced name" (environments). Hence item 4 above, and the self-test
  that never reaches `config-drift-pr` (see [Self-tests](#self-tests)).

#### Callers

A service repository's drift workflow, one call per environment. `ROLE_GITHUB` and `AWS_DEFAULT_REGION` are
repository variables that github-control sets, JSON maps by environment, so the caller's `with:` can read them:

```yaml
---
name: "[Meta] Terraform Drift Detection"

on:  # yamllint disable-line rule:truthy
  workflow_dispatch:
  schedule:
    - cron: "19 10 * * *"

permissions:
  contents: read
  id-token: write

jobs:
  config-drift-check:
    strategy:
      # One environment's failure must not cancel another's plan, which would leave its state locked.
      fail-fast: false
      matrix:
        env: ["production", "staging"]
    concurrency:
      group: terraform-drift-${{ matrix.env }}
      cancel-in-progress: false
    uses: infrahouse/workflows/.github/workflows/terraform-drift.yml@v1
    with:
      env: ${{ matrix.env }}
      ci-environment: continuous-integration-${{ matrix.env }}
      role-arn: ${{ fromJSON(vars.ROLE_GITHUB)[matrix.env] }}
      aws-region: ${{ fromJSON(vars.AWS_DEFAULT_REGION)[matrix.env] }}
      role-session-name: github-actions-${{ matrix.env }}
      working-directory: environments/${{ matrix.env }}
```

Its `notify_on_failure` job stays in the caller. A `terraform_aws` repository's, one root configuration at the
repository's root, planned by CI's role in the repository's account:

```yaml
---
name: "Terraform Drift Detection"

on:  # yamllint disable-line rule:truthy
  workflow_dispatch:
  schedule:
    - cron: "41 11 * * *"

permissions:
  contents: read
  id-token: write

jobs:
  drift:
    concurrency:
      group: terraform-drift
      cancel-in-progress: false
    uses: infrahouse/workflows/.github/workflows/terraform-drift.yml@v1
    with:
      env: production
      ci-environment: continuous-integration
      role-arn: "arn:aws:iam::<account>:role/ih-tf-<repository>-github"
```

The checks are `<caller job> / Terraform Drift Detection` and `<caller job> / Open or update the drift pull request`.

### `terraform-root-ci.yml`

A Terraform root repository's CI, for every pull request: it plans the root configuration, publishes the plan on the
pull request, and stores it under the pull request's number, for [`terraform-root-cd.yml`](#terraform-root-cdyml) to
apply exactly that plan once the pull request is merged. The `terraform_aws` repositories call it once, for the root
configuration at the repository's root; the service repositories once per environment, with `env`. The job is named
`Terraform Plan`.

On `["self-hosted", "Linux", "noble"]`, for every caller, in the caller's deployment environment (`environment`), and
in `working-directory`:

1. checkout, which keeps the job's `GITHUB_TOKEN` for git, as the callers' checkouts did, so that `make plan` can
   fetch from origin; a check that the run is a pull request's, and that `env` is letters, digits, `.`, `_` and `-`,
   which sets `TF_VAR_environment` to it (an empty `env` leaves it unset);
2. the role through OIDC (`role-arn`, `role-session-name`, `aws-region`; `""` skips it);
3. Terraform from `.terraform-version`, in `working-directory` or else at the repository root, as the drift workflow
   reads it, without setup-terraform's wrapper; Python `python-version` in a virtualenv of the job's;
4. `make bootstrap`, `make lint`, then `make test` if the repository has the target;
5. `terraform init -input=false`, `terraform validate -no-color`;
6. the pre-plan hook, if the repository has `pre-plan`: `make pre-plan ENV=<env>` with `HOOK_PR_NUMBER`,
   `HOOK_BASE_SHA`, `HOOK_HEAD_SHA` and `HOOK_REPOSITORY`; its `hook-artifacts/comment.md`, if any, is posted on the
   pull request behind a marker per environment, updating that environment's comment from an earlier run;
7. `make plan` with `TF_INPUT=false`, after removing any `tf.plan`, `plan.stdout` and `plan.stderr` an earlier job
   left on the runner;
8. `ih-plan publish <repository> <pull request> plan.stdout plan.stderr`, the plan's comment;
9. `ih-plan --aws-assume-role-arn <state-manager-role-arn> upload --key-name=<key> tf.plan`, where the key is
   `plans/<pull request>.plan`, or `plans/<env>/<pull request>.plan` with an `env`; and the hook's
   `hook-artifacts/`, as `<key without .plan>.hook-artifacts.tar.gz`, if there is a pre-plan hook.

`ih-plan` is the caller's: `make bootstrap` installs infrahouse-toolkit. Every input reaches a script through `env`.
The job's `GITHUB_TOKEN` goes to two steps only, `ih-plan publish` and the hook's comment: no `make` target has it.

It replaces the hand-written `terraform-CI.yml` of the `terraform_aws` repositories and github-control's generated CI
of the service repositories.

**Permissions:** `id-token: write`, `contents: read`, `pull-requests: write`.

**Secrets:** none. The job's own `GITHUB_TOKEN` publishes the plan.

| Input | Default | Description |
| --- | --- | --- |
| `role-arn` | required | The role that plans, through OIDC. `""` skips the AWS step. |
| `state-manager-role-arn` | required | The role `ih-plan` assumes to store the plan: the repository's state manager. |
| `environment` | required | The job's deployment environment, the one the role trusts. `""` runs without one. |
| `env` | `""` | A service repository's environment: `TF_VAR_environment`, the hooks' `ENV`, the plan's key. |
| `working-directory` | `.` | The root configuration: the make targets, terraform, `.terraform-version`. |
| `aws-region` | `us-west-1` | Region of the role's session. |
| `role-session-name` | `terraform-ci` | Session name of the role, as CloudTrail records it. |
| `timeout-minutes` | `60` | The job's timeout. |
| `python-version` | `"3.14"` | Python for `actions/setup-python`. |

#### What a calling repository must have

1. **The make targets**, in `working-directory`: `bootstrap`, which installs the repository's Python packages,
   infrahouse-toolkit among them, into the job's virtualenv (`VIRTUAL_ENV`, first on the `PATH`); `lint`; `plan`,
   which runs `terraform init` itself, saves the plan as `tf.plan` and what terraform printed as `plan.stdout` and
   `plan.stderr`; and, for CD, `apply`, which applies `tf.plan`. Optional: `test`, `pre-plan`, `pre-apply`, `smoke`.
   None of them gets the job's `GITHUB_TOKEN`.
2. **`.terraform-version`**, with one exact version, in `working-directory` or at the repository root, as for the
   drift workflow.
3. **The roles:** `role-arn`, trusting the job's OIDC subject,
   `repo:infrahouse/<repository>:environment:<environment>`, and allowed to assume `state-manager-role-arn`, which
   reads and writes the plans' bucket.
4. **The deployment environment**, which github-control creates.
5. **A caller workflow** on `pull_request` that grants the three permissions, and, where CI and CD must not run at
   once, a `concurrency` group with `cancel-in-progress: false`: concurrency stays in the caller. A caller with a
   matrix sets `fail-fast: false`: a Terraform run must never be cancelled, which would leave its state locked.

#### Callers

A `terraform_aws` repository's `.github/workflows/terraform-CI.yml`, one root configuration at the repository's root:

```yaml
---
name: Terraform CI

on:  # yamllint disable-line rule:truthy
  pull_request:

permissions:
  id-token: write
  contents: read
  pull-requests: write

jobs:
  terraform:
    uses: infrahouse/workflows/.github/workflows/terraform-root-ci.yml@v1
    with:
      role-arn: "arn:aws:iam::<account>:role/ih-tf-<repository>-github"
      state-manager-role-arn: "arn:aws:iam::<state account>:role/ih-tf-<repository>-state-manager"
      environment: continuous-integration
      role-session-name: github-action-<repository>-ci
```

A service repository's, one plan per environment. `ROLE_GITHUB`, `ROLE_STATE_MANAGER` and `AWS_DEFAULT_REGION` are
repository variables that github-control sets, JSON maps by environment:

```yaml
---
name: "Terraform CI"

on:  # yamllint disable-line rule:truthy
  pull_request:

permissions:
  id-token: write
  contents: read
  pull-requests: write

concurrency:
  group: terraform
  cancel-in-progress: false

jobs:
  plan:
    strategy:
      fail-fast: false
      matrix:
        env: ["production", "staging"]
    uses: infrahouse/workflows/.github/workflows/terraform-root-ci.yml@v1
    with:
      role-arn: ${{ fromJSON(vars.ROLE_GITHUB)[matrix.env] }}
      state-manager-role-arn: ${{ fromJSON(vars.ROLE_STATE_MANAGER)[matrix.env] }}
      environment: continuous-integration-${{ matrix.env }}
      env: ${{ matrix.env }}
      working-directory: environments/${{ matrix.env }}
      aws-region: ${{ fromJSON(vars.AWS_DEFAULT_REGION)[matrix.env] }}
      role-session-name: github-actions-${{ matrix.env }}
```

The checks are `terraform / Terraform Plan` and `plan (<env>) / Terraform Plan`, instead of `Terraform Plan` and
`Terraform Plan <env>`: a repository's required check is renamed when it switches.

### `terraform-root-cd.yml`

A Terraform root repository's CD, for a merged pull request: it applies exactly the plan
[`terraform-root-ci.yml`](#terraform-root-ciyml) stored for that pull request, then removes it. The job is named
`Terraform Apply`, and its own condition is `github.event.pull_request.merged`, besides the caller's.

The same runner, environment, checkout, role, Terraform and Python as CI, then:

1. `make bootstrap`;
2. `ih-plan --aws-assume-role-arn <state-manager-role-arn> download <key> tf.plan`, the key CI stored, after removing
   any `tf.plan` an earlier job left: without a stored plan the download fails and nothing is applied;
3. `terraform init -input=false`, `terraform validate -no-color`;
4. if the repository has `pre-apply`: the hook's artifacts from CI, restored into a fresh `hook-artifacts/`, then
   `make pre-apply ENV=<env>` with the same `HOOK_*` variables as CI's pre-plan;
5. `make apply`, with `TF_INPUT=false`;
6. `ih-plan … remove <key>`, and the hook artifacts' key too if the repository has `pre-plan` or `pre-apply`;
7. `make smoke ENV=<env>`, if the repository has `smoke`.

No step has the job's `GITHUB_TOKEN`. A service repository applies its environments in deploy orders, one caller job
per order, each `needs` the one before, so production is applied only after the environments before it succeeded.

**Permissions:** `id-token: write`, `contents: read`.

**Secrets:** none.

Its inputs are CI's, with the default `role-session-name` `terraform-cd` and `timeout-minutes` `120`; `environment`
is CD's deployment environment, such as `live`, `production` or `live-<env>`, and `role-arn` the role that applies.

A `terraform_aws` repository's `.github/workflows/terraform-CD.yml`:

```yaml
---
name: Terraform CD

on:  # yamllint disable-line rule:truthy
  pull_request:
    types:
      - closed

permissions:
  id-token: write
  contents: read

jobs:
  apply:
    if: github.event.pull_request.merged
    uses: infrahouse/workflows/.github/workflows/terraform-root-cd.yml@v1
    with:
      role-arn: "arn:aws:iam::<account>:role/ih-tf-<repository>-github"
      state-manager-role-arn: "arn:aws:iam::<state account>:role/ih-tf-<repository>-state-manager"
      environment: live
      role-session-name: github-action-<repository>-cd
```

A service repository's, staging, then production:

```yaml
---
name: "Terraform CD"

on:  # yamllint disable-line rule:truthy
  pull_request:
    types:
      - closed

permissions:
  id-token: write
  contents: read

concurrency:
  group: terraform
  cancel-in-progress: false

jobs:
  deploy-order-0:
    if: github.event.pull_request.merged
    strategy:
      fail-fast: false
      matrix:
        env: ["staging"]
    uses: infrahouse/workflows/.github/workflows/terraform-root-cd.yml@v1
    with:
      role-arn: ${{ fromJSON(vars.ROLE_GITHUB)[matrix.env] }}
      state-manager-role-arn: ${{ fromJSON(vars.ROLE_STATE_MANAGER)[matrix.env] }}
      environment: live-${{ matrix.env }}
      env: ${{ matrix.env }}
      working-directory: environments/${{ matrix.env }}
      aws-region: ${{ fromJSON(vars.AWS_DEFAULT_REGION)[matrix.env] }}
      role-session-name: github-actions-${{ matrix.env }}

  deploy-order-1:
    if: github.event.pull_request.merged
    needs: ["deploy-order-0"]
    strategy:
      fail-fast: false
      matrix:
        env: ["production"]
    uses: infrahouse/workflows/.github/workflows/terraform-root-cd.yml@v1
    with:
      role-arn: ${{ fromJSON(vars.ROLE_GITHUB)[matrix.env] }}
      state-manager-role-arn: ${{ fromJSON(vars.ROLE_STATE_MANAGER)[matrix.env] }}
      environment: live-${{ matrix.env }}
      env: ${{ matrix.env }}
      working-directory: environments/${{ matrix.env }}
      aws-region: ${{ fromJSON(vars.AWS_DEFAULT_REGION)[matrix.env] }}
      role-session-name: github-actions-${{ matrix.env }}
```

The checks are `apply / Terraform Apply` and `deploy-order-<n> (<env>) / Terraform Apply`. None is required.

### `vulnerability-scanner-public.yml`

OSV-Scanner on `ubuntu-latest`, for public repositories. It is the job of Google's reusable workflow
(`google/osv-scanner-action/.github/workflows/osv-scanner-reusable.yml`), which public repositories called by tag,
brought in with its actions pinned by SHA. It uploads no SARIF. The job is named `osv-scan`.

**Permissions:** `contents: read`.

**Secrets:** none.

| Input | Default | Description |
| --- | --- | --- |
| `scan-args` | `--config osv-scanner.toml` | Arguments to osv-scanner. |

The default is the arguments public repositories pass today, and it scans nothing, with or without a config file:

- without an `osv-scanner.toml`, as in most repositories: "Failed to read config file: open osv-scanner.toml: no such
  file or directory", exit 127;
- with one (infrahouse-toolkit, osv-scanner, terraform-aws-sqs-ecs): "No package sources found", exit 128, because
  the arguments name no path.

The scanner step may fail, as in Google's workflow; the reporter then finds no results and passes. To scan, pass
paths, for example `-r ./` (the self-test does).

```yaml
---
name: OSV-Scanner PR Scan

on:  # yamllint disable-line rule:truthy
  pull_request:
    branches: [main]

permissions:
  contents: read

jobs:
  vulnerability-check:
    uses: infrahouse/workflows/.github/workflows/vulnerability-scanner-public.yml@v1
```

The check is `vulnerability-check / osv-scan`, the same as today's.

### `vulnerability-scanner-private.yml`

`ih-github scan` on the self-hosted runners (`["self-hosted", "Linux", "noble"]`), for private repositories.
`ih-github` and `osv-scanner` come from the runner image. On a pull request, it posts the vulnerabilities it finds as a
comment. The job is named `osv-scan`.

**Permissions:** `contents: read`, `pull-requests: write`.

**Secrets:** none; it uses the job's `GITHUB_TOKEN`.

No inputs.

```yaml
---
name: OSV-Scanner PR Scan

on:  # yamllint disable-line rule:truthy
  pull_request:
    branches: [main]
  merge_group:
    branches: [main]

permissions:
  contents: read
  pull-requests: write

jobs:
  vulnerability-check:
    uses: infrahouse/workflows/.github/workflows/vulnerability-scanner-private.yml@v1
```

The check is `vulnerability-check / osv-scan`; today's private check is `vulnerability-check`.

### `secrets-scanner.yml`

TruffleHog over a pull request's or a merge group's commits, from its base commit to its head, reporting verified
secrets only, on the self-hosted noble runners. It replaces github-control's service-repo `secrets-scanner.yml`
template. The base and the head are commit SHAs, which TruffleHog's clone of the checkout resolves, where a branch
name may not; `--fail-on-scan-errors` fails the job when TruffleHog can't scan, instead of passing with nothing
scanned. The action runs TruffleHog's CLI image at the action's own release, by digest (see "Adding a workflow, an
action or a secret" for moving both). Call it on pull requests and merge groups. The job is named `TruffleHog`.

**Permissions:** `contents: read`.

**Secrets:** none. No inputs.

A service repository's `.github/workflows/secrets-scanner.yml`:

```yaml
---
name: Leaked Secrets Scan

on:  # yamllint disable-line rule:truthy
  pull_request:
  merge_group:
    branches: [main]

permissions:
  contents: read

jobs:
  secrets-scan:
    uses: infrahouse/workflows/.github/workflows/secrets-scanner.yml@v1
```

The check is `secrets-scan / TruffleHog`; the template's is `TruffleHog`.

### `vulnerability-scanner-service.yml`

The service repositories' scanner, which replaces github-control's service-repo `vuln-scanner-pr.yml` template: two
jobs on the self-hosted noble runners. `osv-scan` runs `ih-github scan`, which runs osv-scanner and, on a pull
request, comments the vulnerabilities it finds. `sast` runs `semgrep scan --error`, through `ih-github run` on a pull
request, which posts its output as a comment and updates it on the next run. In a merge group both run without
commenting. It differs from the private scanner in its tools, so it doesn't replace it.

Its tools are pinned here, infrahouse-toolkit 2.74.0 (the drift workflow's) and semgrep 1.189.0, and each job
installs its own in a virtualenv under `RUNNER_TEMP`: the runners are reused, and their tool cache is shared.
osv-scanner is the v2.2.4 release binary, checked against the SHA-256 its release lists, also under `RUNNER_TEMP`.

**Permissions:** `contents: read`, `pull-requests: write`.

**Secrets:** none; it uses the job's `GITHUB_TOKEN`. No inputs.

A service repository's `.github/workflows/vuln-scanner-pr.yml`:

```yaml
---
name: OSV-Scanner PR Scan

on:  # yamllint disable-line rule:truthy
  pull_request:
    branches: [main]
  merge_group:
    branches: [main]

permissions:
  contents: read
  pull-requests: write

jobs:
  vulnerability-check:
    uses: infrahouse/workflows/.github/workflows/vulnerability-scanner-service.yml@v1
```

The checks are `vulnerability-check / osv-scan` and `vulnerability-check / sast`; the template's are
`vulnerability-check` and `sast-check`.

### `checkov.yml`

Checkov over a module with its `.checkov.yml`, on `ubuntu-latest`: `bridgecrewio/checkov-action`, which runs Checkov's
image, as github-control's `checkov.yml` template ran it by tag. A module without a `.checkov.yml` fails, as it does
today. The job is named `Checkov`.

**Permissions:** `contents: read`. The template also granted `security-events: write`, which nothing used: no step
uploads the SARIF file.

**Secrets:** none.

| Input | Default | Description |
| --- | --- | --- |
| `working-directory` | `.` | The module's directory, with its `.checkov.yml`. A module's caller keeps the default. |

A module repository's `.github/workflows/checkov.yml`:

```yaml
---
name: Checkov Scan

on:  # yamllint disable-line rule:truthy
  pull_request:
    branches: [main]

permissions:
  contents: read

jobs:
  checkov:
    uses: infrahouse/workflows/.github/workflows/checkov.yml@v1
```

The check is `checkov / Checkov`; the template's was `checkov`. Neither is required.

### `docs.yml`

Builds a module's MkDocs site and deploys it to GitHub Pages, as github-control's `docs.yml` template did, in two
jobs: `Build Documentation` (Python 3.14, `make bootstrap`, `mkdocs build --strict`, the Pages artifact of `site/`) and
`Deploy to GitHub Pages`, in the `github-pages` environment. The deploy job never runs on a pull request.

**Permissions:** the build job `contents: read`, the deploy job `pages: write` and `id-token: write`; a caller grants
all three.

**Secrets:** none.

| Input | Default | Description |
| --- | --- | --- |
| `working-directory` | `.` | The directory with the `Makefile`, `mkdocs.yml` and `docs/`. A module's caller keeps it. |

A module repository's `.github/workflows/docs.yml`, which keeps the template's triggers and its one deployment at a
time:

```yaml
---
name: 'Deploy Documentation'

on:  # yamllint disable-line rule:truthy
  push:
    branches:
      - main
    paths:
      - 'docs/**'
      - 'mkdocs.yml'
      - '.github/workflows/docs.yml'
  workflow_dispatch:

permissions:
  contents: read
  pages: write
  id-token: write

concurrency:
  group: pages
  cancel-in-progress: false

jobs:
  docs:
    uses: infrahouse/workflows/.github/workflows/docs.yml@v1
```

### `release.yml`

Creates a module's GitHub release when a tag is pushed, with the tag's changelog from git-cliff and the repository's
`cliff.toml`, as github-control's `release.yml` template did in one job with `contents: write`. Here two jobs:
`Changelog`, with `contents: read`, runs git-cliff (`--current --strip header`); `Create Release`, with
`contents: write`, runs `softprops/action-gh-release` with that changelog as the body, as the latest release, on a tag
only.

Off a tag, as in the self-test, the changelog is the commits since the last tag (`--unreleased`: `--current` fails
without a tag at `HEAD`), and no release is created.

**Permissions:** the changelog job `contents: read`, the release job `contents: write`; a caller grants
`contents: write`.

**Secrets:** none; both jobs use their own `GITHUB_TOKEN`.

| Input | Default | Description |
| --- | --- | --- |
| `working-directory` | `.` | The directory with `cliff.toml`. A module's caller keeps the default. |

A module repository's `.github/workflows/release.yml`:

```yaml
---
name: Release

on:  # yamllint disable-line rule:truthy
  push:
    tags:
      - 'v[0-9]*'
      - '[0-9]*'

permissions:
  contents: write

jobs:
  release:
    uses: infrahouse/workflows/.github/workflows/release.yml@v1
```

### `terraform-module-review.yml`

A Claude Code review of a module's pull request. On a `/review` comment by the repository's owner, a member or a
collaborator, it runs the module's `terraform-module-reviewer` agent (`npx @anthropic-ai/claude-code`, model `opus`)
over the pull request's diff, and posts the review as one comment; the next `/review` updates it with a follow-up
review of what was fixed, what is still there and what is new. On any other comment or event the job is skipped. The
job is named `Terraform Module Review`, with 20 minutes.

The steps are github-control's `terraform-review.yml` template's, but the pull request's base ref reaches the shell
through `env`, and the checkout doesn't keep the job's token in git's config, where Claude Code could read it.

**Permissions:** `contents: read`, `pull-requests: write`.

**Secrets:**

| Secret | Required | Description |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | no | The key Claude Code reviews with. github-control gives it to every module repository. |

No inputs. A module repository's `.github/workflows/terraform-review.yml`, which keeps the template's concurrency (a new
comment on the pull request cancels a review in progress) and passes the one secret by name:

```yaml
---
name: Terraform Module Review

on:  # yamllint disable-line rule:truthy
  issue_comment:
    types: [created]

concurrency:
  group: terraform-review-${{ github.event.issue.number }}
  cancel-in-progress: true

permissions:
  contents: read
  pull-requests: write

jobs:
  review:
    uses: infrahouse/workflows/.github/workflows/terraform-module-review.yml@v1
    secrets:
      ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
```

### `notify-on-failure.yml`

Comments on each pull request of a failed workflow run, with the workflow's name and a link to the run, as
github-control's `notify-on-failure.yml` template did. The job, named `Notify`, runs only for a failed run whose event
is `pull_request`, and is skipped otherwise.

**Permissions:** `pull-requests: write`.

**Secrets:** none. No inputs.

A module repository's `.github/workflows/notify-on-failure.yml`. A `workflow_run` trigger names workflows of the
caller's own repository, so the caller keeps the template's list; the module callers keep these names:

```yaml
---
name: Notify on CI Failure

on:  # yamllint disable-line rule:truthy
  workflow_run:
    workflows:
      - "Checkov Scan"
      - "Deploy Documentation"
      - "OSV-Scanner PR Scan"
      - "Release"
      - "Terraform CI"
      - "Terraform CD"
      - "Terraform-CI"
      - "Terraform-CD"
      - "Terraform Module Review"
    types:
      - completed

permissions:
  pull-requests: write

jobs:
  notify:
    uses: infrahouse/workflows/.github/workflows/notify-on-failure.yml@v1
```

### `slack-notify-failure.yml`

A Slack message that a workflow run failed, with the workflow's name (`github.workflow`), the repository and a link to
the run, posted by `slackapi/slack-github-action` (v4.1.0, `chat.postMessage`) on the self-hosted noble runners. It
replaces the `notify_on_failure` job of github-control's drift wrapper template (the service repositories). The caller
decides when it runs, with `needs` and `if`. The job is named `Post to Slack`.

**Permissions:** none; it uses no GitHub token.

**Secrets:** `SLACK_BOT_TOKEN`, optional: the Slack app's bot token, with `chat:write`. It goes to the post step only.
Without it, or without a channel, Slack refuses the post and the job fails.

| Input | Type | Default | Description |
| --- | --- | --- | --- |
| `channel` | string | required | The Slack channel to post in, its ID or name. |

The job in a service repository's drift wrapper, after its `config-drift-check` job:

```yaml
notify_on_failure:
  name: "Notify #infra slack on failure"
  needs: ["config-drift-check"]
  if: ${{ failure() }}
  uses: infrahouse/workflows/.github/workflows/slack-notify-failure.yml@v1
  with:
    channel: ${{ vars.INFRA_NOTIFICATION_CHANNEL }}
  secrets:
    SLACK_BOT_TOKEN: ${{ secrets.SLACK_BOT_TOKEN }}
```

The check is `Notify #infra slack on failure / Post to Slack`; the template's is `Notify #infra slack on failure`.

### `trivy.yml`

Trivy's misconfiguration scan (`trivy config`) over a module, with the module's `trivy.yaml`, on `ubuntu-latest`:
`aquasecurity/trivy-action` v0.36.0, which installs Trivy v0.70.0, as the hand-written `trivy.yml` of
terraform-aws-bookstack, terraform-aws-kibana and terraform-aws-openvpn ran it by tag. A finding fails the job; a
`#trivy:ignore` comment next to a resource suppresses one. The job is named `Trivy`.

**Permissions:** `contents: read`.

**Secrets:** none.

| Input | Default | Description |
| --- | --- | --- |
| `working-directory` | `.` | The directory to scan, with its `trivy.yaml`. A module's caller keeps the default. |

A module repository's `.github/workflows/trivy.yml`:

```yaml
---
name: Trivy Scan

on:  # yamllint disable-line rule:truthy
  pull_request:
    branches: [main]

permissions:
  contents: read

jobs:
  trivy:
    uses: infrahouse/workflows/.github/workflows/trivy.yml@v1
```

The check is `trivy / Trivy`; the hand-written workflow's was `trivy`. Neither is required.

The three workflows differed only in the action's `skip-dirs`, which move into the repository's `trivy.yaml`. Trivy
reads it from the scanned directory, and the directories in it are relative to that one. Without a `trivy.yaml`,
Trivy runs with its defaults. terraform-aws-bookstack's and terraform-aws-kibana's:

```yaml
---
# test_data is a test fixture, site is generated MkDocs output and **/.terraform holds child modules owned by their
# own repositories.
scan:
  skip-dirs:
    - test_data
    - site
    - "**/.terraform"
```

terraform-aws-openvpn's skips `portal`, the Docker image's source, instead of `**/.terraform`.

### `python-ci.yml`

A Python library's CI on GitHub's runners, `ubuntu-24.04` by default: for each version in `python-versions`,
`actions/setup-python`, then `make bootstrap`, `make lint` and `make test` in the library's directory. With
`terraform-version` it sets up Terraform first (`hashicorp/setup-terraform`, without its wrapper). With `role-arn` it
assumes the role through the job's OIDC token after `make lint`, so only `make test` has AWS credentials; the session
is named `python-ci`. A version's failure doesn't cancel the others. The jobs are named `Python <version>`.

It replaces the `python-CI.yml` of infrahouse-core and pytest-infrahouse. pytest-infrahouse's ran `pip install -e .`,
`black --check` and `isort --check-only` inline, which its `make bootstrap` and `make lint` run, and assumed its role
before anything else. infrahouse-core's stopped every version at the first one's failure. Each keeps its runner:
infrahouse-core's `ubuntu-24.04` is the default, and pytest-infrahouse's caller passes `ubuntu-latest`, which is
Ubuntu 26.04 today.

**Permissions:** none of its own: its job has the caller's. A caller grants `contents: read`, and `id-token: write`
too when it passes `role-arn`.

**Secrets:** none.

| Input | Type | Default | Description |
| --- | --- | --- | --- |
| `python-versions` | string | required | The versions to test on, a JSON list: `'["3.12", "3.13"]'`. |
| `terraform-version` | string | `""` | A version, a constraint or `latest` for `setup-terraform`; `""` sets up none. |
| `role-arn` | string | `""` | A role for `make test`, assumed through the job's OIDC token; `""` assumes none. |
| `aws-region` | string | `""` | The role session's region, which a role needs. |
| `role-duration-seconds` | number | `3600` | The role session's duration, within the role's maximum. |
| `runs-on` | string | `'"ubuntu-24.04"'` | Runner labels as JSON, as in module CI: a string, or a list. |
| `working-directory` | string | `.` | The library's directory. A library's caller keeps the default. |

infrahouse-core's `.github/workflows/python-CI.yml`:

```yaml
---
name: Python Continuous Integration

on:  # yamllint disable-line rule:truthy
  pull_request:
    branches: [main]

permissions:
  contents: read

jobs:
  python:
    uses: infrahouse/workflows/.github/workflows/python-ci.yml@v1
    with:
      python-versions: '["3.11", "3.12", "3.13"]'
```

pytest-infrahouse's, with Terraform and its tester role for the tests, its runner and its concurrency group:

```yaml
---
name: Python Continuous Integration

on:  # yamllint disable-line rule:truthy
  pull_request:
    branches: [main]

permissions:
  contents: read
  id-token: write

concurrency:
  group: aws-control
  cancel-in-progress: false

jobs:
  python:
    uses: infrahouse/workflows/.github/workflows/python-ci.yml@v1
    with:
      python-versions: '["3.10", "3.11", "3.12", "3.13"]'
      terraform-version: latest
      role-arn: arn:aws:iam::303467602807:role/pytest-tester
      aws-region: us-west-2
      role-duration-seconds: 43200
      runs-on: '"ubuntu-latest"'
```

The checks are `python / Python <version>`; the hand-written workflows' were `check (<version>)` in infrahouse-core
and `test (<version>)` in pytest-infrahouse. None is required.

### `python-cd.yml`

A Python library's CD on GitHub's runners, `ubuntu-latest`: `actions/setup-python` with Python `3.x`, then
`python -m build` (build 1.6.1, pinned here) in the library's directory. The name and version come from the built
wheel's metadata. It publishes the distributions with `pypa/gh-action-pypi-publish` only when PyPI answers 404 for
that version: 200 skips the upload, and any other answer fails the job. The job is named `Publish to PyPI`.

It replaces the `python-CD.yml` of infrahouse-core and pytest-infrahouse, which differed only in how they found the
version (importing the library after `make bootstrap` or `pip install .`) and published when it differed from PyPI's
latest, a downgrade included. The build is isolated, so neither needs its dependencies installed. pytest-infrahouse's
tmate session on `workflow_dispatch` is gone. The publish action is `v1.14.3`'s commit, instead of two commits on
pypa's branches that no release has.

**Permissions:** `contents: read`. The token authenticates the upload.

**Secrets:** `PYPI_API_TOKEN`, optional, read only by the upload step. A version PyPI has needs none.

| Input | Type | Default | Description |
| --- | --- | --- | --- |
| `working-directory` | string | `.` | The library's directory. A library's caller keeps the default. |

infrahouse-core's and pytest-infrahouse's `.github/workflows/python-CD.yml`, the same file:

```yaml
---
name: Python Continuous Deployment

on:  # yamllint disable-line rule:truthy
  push:
    branches: ["main"]

permissions:
  contents: read

jobs:
  deploy:
    uses: infrahouse/workflows/.github/workflows/python-cd.yml@v1
    secrets:
      PYPI_API_TOKEN: ${{ secrets.PYPI_API_TOKEN }}
```

The check is `deploy / Publish to PyPI`, instead of `deploy`. It isn't required.

### `ecr-public-image.yml`

A container image, built on GitHub's runners (`ubuntu-latest`) from the Dockerfile in `context` and pushed to
`public.ecr.aws/infrahouse/<image>`. It is tagged `latest`, the commit's SHA, its short SHA and, when a git tag points
at the commit, that tag. The build runs without AWS credentials: the role is assumed after it, in `us-east-1` (ECR
Public's region), with the session name `ecr-public-image`, for `aws-actions/amazon-ecr-login` and the push only. An
empty `role-arn` builds without pushing. The job is named `Build and Push Image`, as before.

It replaces terraform-aws-github-backup's `container-CD.yml` and terraform-aws-openvpn's `portal-CD.yaml`. Both built
and pushed with the repository's registry role; openvpn's pushed `latest` only, and now pushes the same tags as
github-backup's.

**Permissions:** `id-token: write` and `contents: read`; a caller must grant both.

**Secrets:** none.

| Input | Type | Default | Description |
| --- | --- | --- | --- |
| `context` | string | required | The directory of the Dockerfile, the build's context. |
| `image` | string | required | The image's repository in ECR Public, under the `infrahouse` alias. |
| `role-arn` | string | required | The role that pushes; `""` builds without pushing. |

terraform-aws-github-backup's `.github/workflows/container-CD.yml`, on changes to `container/` only, as before:

```yaml
---
name: Build and Push Container Image to AWS ECR

on:  # yamllint disable-line rule:truthy
  push:
    branches:
      - main
    paths:
      - "container/**"

permissions:
  id-token: write
  contents: read

jobs:
  build-and-push-image:
    uses: infrahouse/workflows/.github/workflows/ecr-public-image.yml@v1
    with:
      context: container
      image: github-backup
      role-arn: arn:aws:iam::493370826424:role/ih-tf-terraform-aws-github-backup-github
```

terraform-aws-openvpn's `.github/workflows/portal-CD.yaml`:

```yaml
---
name: Build and Push Images to AWS ECR

on:  # yamllint disable-line rule:truthy
  push:
    branches:
      - main

permissions:
  id-token: write
  contents: read

jobs:
  build-and-push-image:
    uses: infrahouse/workflows/.github/workflows/ecr-public-image.yml@v1
    with:
      context: portal
      image: openvpn-portal
      role-arn: arn:aws:iam::493370826424:role/ih-tf-terraform-aws-openvpn-github
```

The checks are `build-and-push-image / Build and Push Image`, instead of `Build and Push Image`. Neither is required.

### `debian-package.yml`

A Debian package, built on `ubuntu-24.04` for each codename in `codenames` and published to the InfraHouse APT
repository. The repository's Makefile does the work: `sudo make install-infrahouse-repo`, `sudo make bootstrap`,
`sudo apt-get -y install infrahouse-toolkit reprepro gpg s3fs`, then `OS_VERSION=<codename> make package`. With
`publish`, it assumes `role-arn` last, with the session name `debian-package`, and runs `ih-s3-reprepro includedeb`
on every file `package` matches, into the bucket `infrahouse-release-<codename>` with the codename's packager key and
passphrase, in `aws-region`. No build step has AWS credentials. The jobs are named `Debian package (<codename>)`.

It replaces the CD of puppet-code, infrahouse-puppet-data and osv-scanner, and puppet-code's CI, which builds only.
How they differed:

- puppet-code and infrahouse-puppet-data ran `sudo bash support/install_deps.sh`, which installs the APT repository
  for `noble`, runs `make bootstrap` and installs the same four packages; osv-scanner ran the same Makefile targets
  as here, `make bootstrap` without `sudo` (it only echoes).
- puppet-code's `install_deps.sh` also installed `curl make gpg python-is-python3 sudo build-essential dpkg-dev`. The
  `ubuntu-24.04` image has all of them but `build-essential`, which `debuild` needs: puppet-code's `make bootstrap`
  installs it from its caller's pull request on, as infrahouse-puppet-data's does.
- infrahouse-puppet-data assumed its role before installing anything; puppet-code and osv-scanner after. Every role
  session had its own name.
- puppet-code's CI assumed the role and never used it: its caller now grants `contents: read` only.
- The region was each repository's `AWS_DEFAULT_REGION` secret. The release buckets and the packager secrets are in
  `us-west-1`, the default of `aws-region`.
- The tmate sessions on `workflow_dispatch` are gone.

**Permissions:** none of its own: its job has the caller's. A caller that publishes with a role grants
`id-token: write` and `contents: read`; a caller that only builds, `contents: read`.

**Secrets:** none.

| Input | Type | Default | Description |
| --- | --- | --- | --- |
| `package` | string | required | The built package: a glob relative to `working-directory`, `../puppet-code_*.deb`. |
| `codenames` | string | `'["noble"]'` | The codenames to build and publish for, a JSON list; one job each. |
| `publish` | boolean | `true` | Whether to publish; `false` builds only, without AWS. |
| `role-arn` | string | `""` | The role that publishes; `""` publishes without AWS credentials (the self-test). |
| `aws-region` | string | `us-west-1` | The role session's, the packager secrets' and the buckets' region. |
| `working-directory` | string | `.` | The Makefile's directory. A caller keeps the default. |

puppet-code's `.github/workflows/CI.yml`, which builds the package without publishing it:

```yaml
---
name: Puppet Code Continuous Integration

on:  # yamllint disable-line rule:truthy
  pull_request:
    branches: ["main"]

permissions:
  contents: read

jobs:
  test:
    uses: infrahouse/workflows/.github/workflows/debian-package.yml@v1
    with:
      package: ../puppet-code_*.deb
      publish: false
```

puppet-code's `.github/workflows/CD.yml`:

```yaml
---
name: Puppet Code Continuous Deployment

on:  # yamllint disable-line rule:truthy
  push:
    branches: ["main"]
  workflow_dispatch:

permissions:
  id-token: write
  contents: read

jobs:
  deploy:
    uses: infrahouse/workflows/.github/workflows/debian-package.yml@v1
    with:
      package: ../puppet-code_*.deb
      role-arn: arn:aws:iam::493370826424:role/ih-tf-puppet-code-github
```

infrahouse-puppet-data's `.github/workflows/CD.yml`:

```yaml
---
name: Puppet Data Continuous Deployment

on:  # yamllint disable-line rule:truthy
  push:
    branches: ["main"]
  workflow_dispatch:

permissions:
  id-token: write
  contents: read

jobs:
  deploy:
    uses: infrahouse/workflows/.github/workflows/debian-package.yml@v1
    with:
      package: ../infrahouse-puppet-data*.deb
      role-arn: arn:aws:iam::493370826424:role/ih-tf-infrahouse-puppet-data-github
```

osv-scanner's `.github/workflows/CD.yml`, for three codenames:

```yaml
---
name: Continuous Deployment

on:  # yamllint disable-line rule:truthy
  push:
    branches: ["main"]
  workflow_dispatch:

permissions:
  id-token: write
  contents: read

jobs:
  deploy:
    uses: infrahouse/workflows/.github/workflows/debian-package.yml@v1
    with:
      package: omnibus-osv-scanner/pkg/osv-scanner_*.deb
      codenames: '["jammy", "noble", "oracular"]'
      role-arn: arn:aws:iam::493370826424:role/ih-tf-osv-scanner-github
```

The checks are `<job> / Debian package (<codename>)`, instead of `<job> (<codename>)`.

### `workflow-reference-check.yml`

The workflow-reference check, on the self-hosted runners (`["self-hosted", "Linux", "noble"]`). It fails a pull
request whose workflows call a reusable workflow other than these two, exactly as written:

- one of the repository's own: `./.github/workflows/<file>`;
- a shared one here at `v1`: `infrahouse/workflows/.github/workflows/<file>@v1`.

The organization's allowlist and SHA requirement act when a job starts, and both let a job call the organization's
own reusable workflows at any ref. A caller changed to `@main`, to a branch or to another repository's workflow would
run that code when the pull request merges, with the caller's secrets and AWS role. Every repository's checks ruleset
requires this check (github-control), so such a pull request can't merge.

The job checks out the event's commit (a pull request's merge commit, or a merge group's) into `repository/`, and
[`scripts/check_workflow_references.py`](scripts/check_workflow_references.py) alone, from this workflow's own
commit (`job.workflow_repository` at `job.workflow_sha`), into `workflow-reference-check/` beside it, then runs the
script on `repository/`. The script is the code of the commit the caller's `v1` resolved to, or in the self-test the
commit under test, and nothing in the caller's repository can stand in for it. It reads the files GitHub runs, those
directly in `.github/workflows` whose names end in `.yml` or `.yaml` (in any case), as YAML, never as text: quoting,
folding, anchors and flow mappings resolve as they do for GitHub. Each job's own `uses:`, a reusable-workflow call,
must be one of the two forms above. A step's `uses:` is an action, which the allowlist and the SHA requirement cover:
the check ignores it. It fails, with one line for each, on:

- `infrahouse/workflows` at any other ref: `main`, a branch, a release tag such as `v1.9.0`, a SHA, `v1.0`,
  `refs/tags/v1`, `V1`, or `v1` with a space or a newline around it;
- any other repository's workflow, infrahouse's or anyone's, and `infrahouse/workflows` spelled in another case;
- a local path outside `./.github/workflows/<file>`, such as one with `..`, a subdirectory or a ref;
- a `uses:` that isn't a string;
- a file it can't read as a workflow: invalid YAML, a key written twice, a merge key (`<<`), more than one YAML
  document, a byte-order mark (U+FEFF) anywhere but as the first character (PyYAML and libyaml read the lines after
  it differently), a document, `jobs` or a job that isn't a mapping, a file that isn't UTF-8, a symbolic link;
- no workflow file at all, since the check's own caller is one.

A workflow file with no jobs passes. Keys are matched ignoring case, so `Uses:` and `Jobs:` are read too. Each
call is a line of the log, `allowed:` or an error annotation on its file, with the job and the reference quoted, so
a space or a newline shows:

```text
<file>: job "<job ID>": "<reference>": <reason>
```

For example, a call at `@main` ends `: infrahouse/workflows at "main", not v1`.

Before the script's checkout, a step prints `job.workflow_repository` and `job.workflow_sha` and fails unless they are
an `owner/repository` and a full commit SHA: an empty ref would check out the default branch's script instead. The
step that runs the script first checks that its checkout is at `job.workflow_sha`, and runs it with `python -I`.
Neither checkout keeps the token; the job's own token reads this public repository, a private caller's included.
PyYAML is installed in the job's virtualenv from its wheels' SHA-256. actionlint 1.7.12 doesn't know
`job.workflow_repository` and `job.workflow_sha` yet: [`.github/actionlint.yaml`](.github/actionlint.yaml) ignores
that one message, in this file only.

**Permissions:** `contents: read`.

**Secrets:** none. No AWS role either: a fork's pull request runs it too.

No inputs.

github-control pushes the caller into every active repository, as `.github/workflows/workflow-references.yml`, under
its managed header and the line saying the caller takes no inputs:

```yaml
---
name: Workflow references

on:  # yamllint disable-line rule:truthy
  pull_request:
  merge_group:

permissions:
  contents: read

jobs:
  workflow-references:
    uses: infrahouse/workflows/.github/workflows/workflow-reference-check.yml@v1
```

The check is `workflow-references / check`. The caller has no branch or path filter, so every pull request reports
it, and `merge_group` reports it in a merge queue.

What it can't stop: the check runs the caller as the pull request has it. A pull request that changes this caller
too, to call another ref, or that adds a job named `workflow-references / check`, can make the check report green.
Review of `.github/` changes is what catches that; the organization's runtime controls still apply.

## Self-tests

[`.github/workflows/self-test.yml`](.github/workflows/self-test.yml) runs on every pull request, Renovate's
included, and on every push to `main`. It calls each shared workflow by local path (`./.github/workflows/...`), so it
tests the commit under review. It uses no AWS role and no secrets.

| Check | What it runs |
| --- | --- |
| `module-ci-defaults / Terraform Test` | Module CI as modules call it, with `aws-credentials: false`, on the fixture. |
| `module-cd-defaults / Publish Module` | Module CD the same way, without the `production` environment. |
| `module-ci / Terraform Test` | Module CI on the fixture in `tests/fixtures/terraform-module`, v1.0's `role-arn: ""`. |
| `module-ci-google / Terraform Test` | Module CI with workload identity inputs, through a provider no pool has. |
| `module-cd / Publish Module` | Module CD on the fixture: no role, no environment, a stand-in `ih-registry`. |
| `drift-without-changes / Terraform Drift Detection` | The drift workflow on a configuration in sync with its state. |
| `drift-without-changes-output` | Checks that its `drift` is `false`. |
| `drift-with-changes / Terraform Drift Detection` | The drift workflow on a drifted state; on pull requests only. |
| `drift-with-changes-output` | Checks that its `drift` is `true`. |
| `drift-fetches-main / Terraform Drift Detection` | The drift workflow where `make plan` fetches `main` from origin. |
| `drift-version-at-root / Terraform Drift Detection` | The drift workflow with the root's `.terraform-version` only. |
| `scanner-public / osv-scan` | The public scanner with today's arguments. |
| `scanner-public-scan / osv-scan` | The public scanner with `-r ./`: it scans this repository's `requirements.txt`. |
| `scanner-private / osv-scan` | The private scanner on the self-hosted runners. |
| `scanner-service / osv-scan` | The service scanner's `ih-github scan`, with its own toolkit and osv-scanner. |
| `scanner-service / sast` | `semgrep scan --error` over this repository, through `ih-github run` on a pull request. |
| `secrets-scan / TruffleHog` | TruffleHog over the pull request's commits, with the pinned image; on pull requests. |
| `slack-notify` | Skipped: GitHub loads the Slack notification, which never runs here. |
| `checkov / Checkov` | Checkov on `tests/fixtures/checkov`, which passes only with its `.checkov.yml`. |
| `docs / Build Documentation` | The documentation build on `tests/fixtures/docs`; on pull requests only. |
| `release / Changelog` | git-cliff with the fixture module's `cliff.toml`: the commits since the last tag. |
| `module-templates-skipped` | Checks that docs' deploy, the release, the review and the notification were skipped. |
| `trivy / Trivy` | Trivy on `tests/fixtures/trivy`, which passes only with its `trivy.yaml`. |
| `trivy-without-config / Trivy` | Trivy on `tests/fixtures/trivy/scanned`, which has no `trivy.yaml`. |
| `python-ci / Python 3.12`, `python-ci / Python 3.13` | Python CI on `tests/fixtures/python-package`, with Terraform. |
| `python-cd / Publish to PyPI` | Python CD on `tests/fixtures/python-cd`, a version PyPI has: the upload is skipped. |
| `ecr-public-image / Build and Push Image` | The image of `tests/fixtures/ecr-public-image`, built and not pushed. |
| `debian-package / Debian package (noble)` | The package of `tests/fixtures/debian-package`, built and not published. |
| `debian-package-publish / Debian package (<codename>)` | Built for `jammy` and `noble`, and published to a stand-in. |
| `root-ci / Terraform Plan` | Terraform root CI on the fixture's `root-plain`, via a stand-in; on pull requests only. |
| `root-ci-env / Terraform Plan` | The same on `root-env`, with `env` and a pre-plan hook; on pull requests only. |
| `root-cd / Terraform Apply` | Skipped: CD applies only a merged pull request. |
| `root-cd-skipped` | Checks that `root-cd`'s apply was skipped. |
| `workflow-reference-check / check` | The workflow-reference check on this repository, at the commit under test. |
| `workflow-lint` | `make lint test`: yamllint, actionlint, the pin check, black, pylint, pytest. |

The module CI jobs check each step's variables: the fixture's targets run
[`ci_env.py`](tests/fixtures/terraform-module/ci_env.py) first, which fails when a step has a variable it shouldn't
or lacks one it should. It prints only names and whether each is unset or empty. In all three, `GITHUB_TOKEN` is in the
three `make` steps, `CI_TEST_TOKEN` and `OPENVPN_CLIENT_SECRET` in the test step only, empty, as no self-test passes a
secret. `GOOGLE_APPLICATION_CREDENTIALS` and `GOOGLE_PROJECT` are in `module-ci-google`'s test step only. In the
module CD jobs, whose bootstrap runs the same check, the bootstrap step has none of them.

No self-test can assume a module's role: this repository's name isn't `terraform-aws-<module>`, so every module job
turns AWS off, the two `-defaults` jobs with `aws-credentials: false` and the v1.1.0 jobs with an empty `role-arn`,
which must keep working. [`tests/test_module_zero_config.py`](tests/test_module_zero_config.py), in `workflow-lint`,
runs the `Choose the AWS role` step's script from both workflows, without AWS: the roles derived from several
repository names, the error for names that aren't `terraform-aws-<module>`, an ARN in `role-arn`, an empty one, and
`aws-credentials: false`. It also checks both workflows' inputs and defaults against the configuration every module
runs, and the self-tests' inputs.

`module-ci-google` calls Google nothing: no workload identity pool trusts this repository. Its `test-google` target
runs [`test_google_credentials.py`](tests/fixtures/terraform-module/tests/test_google_credentials.py) on the credential
configuration: its mode, owner and place, every field, `google.auth.default()` reading it as URL-sourced identity pool
credentials that impersonate the service account, and the subject token Google's library fetches from its source,
a GitHub OIDC token with the provider's default audience. The job's log shows its last step removing it.
[`tests/test_terraform_module_ci.py`](tests/test_terraform_module_ci.py), in `workflow-lint`, runs the Google steps'
scripts and the test step's from the workflow file: invalid inputs, a stale directory, and the removal after a failed
test step. What only a real pool can show (Google's STS accepting the token, the impersonation, Terraform's google
provider) isn't tested: no caller passes these inputs.

The CD self-test runs the workflow's real `ih-registry upload` step. The fixture's `make bootstrap` puts its `bin/`
first on the job's `PATH`, so the step runs `tests/fixtures/terraform-module/bin/ih-registry`, a stand-in that
publishes nothing and fails unless it is called with exactly `upload`.

The publishing self-tests publish nothing: none has a role or a token. `python-cd` builds a fixture that is
infrahouse-core 0.1.0 by its metadata, a version PyPI has, so the check skips the upload; `workflow-lint` runs the
check's script with a stand-in `curl` for PyPI's other answers ([`tests/test_python_cd.py`](tests/test_python_cd.py)).
`ecr-public-image` builds the fixture's image with an empty `role-arn`, which skips the login and the push;
[`tests/test_ecr_public_image.py`](tests/test_ecr_public_image.py) runs the build and push scripts with a stand-in
`docker` and `git`, with and without a tag at the commit. `debian-package-publish` runs the real publish step: the
fixture's `make package` puts its `bin/` first on the job's `PATH`, so the step runs a stand-in `ih-s3-reprepro`,
which fails unless it gets `us-west-1`, the codename's bucket and secrets, `includedeb` and the package built for that
codename, and no AWS credentials.

The Terraform root self-tests run on the drift fixture's configuration, in two more environments: `root-plain`, a
`terraform_aws` root without `env`, and `root-env`, a service environment with the pre-plan and pre-apply hooks and
a smoke test. Their `make bootstrap` puts [`stand-ins/ih-plan`](tests/fixtures/terraform-root/stand-ins/ih-plan)
first on the `PATH`, which fails unless CI publishes with the job's token, this repository and the pull request, and
uploads without the token or AWS credentials, with the self-tests' state manager role and this environment's key; it
stores nothing. Every make target fails if it has `GITHUB_TOKEN`. CI's self-tests run on pull requests only, as CI
plans pull requests; `root-cd` is called and skipped by CD's own condition, and `root-cd-skipped` checks it. No
self-test names a deployment environment. [`tests/test_terraform_root.py`](tests/test_terraform_root.py), in
`workflow-lint`, checks both workflows' inputs, permissions, steps and where the token goes, runs each step's script
with stand-ins, and runs the handoff end to end, with the Terraform `workflow-lint` installs and a fake `ih-plan`
whose store is a directory: CI's plan, pre-plan hook and upload of `root-env` and `root-plain`, then, in a fresh copy,
CD's download, pre-apply hook, apply, removal and smoke test. CD applies the bytes CI stored, under the pull request's
key, and with no stored plan it applies nothing.

The drift self-tests run against [`tests/fixtures/terraform-root`](tests/fixtures/terraform-root), which plans without
AWS: one configuration, a `terraform_data` resource (Terraform's own, no provider to download), linked from
environments laid out as a service repository's. `environments/in-sync` and `environments/drifted` differ only in
their committed `terraform.tfstate`, which `terraform plan` reads and never writes: `in-sync`'s matches the
configuration, `drifted`'s input was changed by hand. No job has a role or a CI environment. The fixture's
`make bootstrap` checks that it runs in the job's virtualenv and puts a decoy `ih-plan`, which fails, first on the
`PATH`, as a caller's bootstrap may install an older toolkit: the drift check passes only with its own.

A third environment, `fetches-main`, is in sync as `in-sync` is, and its `make plan` fetches `main` from origin first,
as LoopProof production's does. A private repository's fetch needs the token the checkout keeps for git; this one is
public and would fetch without it, so the target first checks that git has the token (the `http.<url>.extraheader`
that actions/checkout configures), without printing it. `drift-fetches-main` runs it on pull requests and on `main`.

A fourth, `version-at-root`, is in sync too, and has no `.terraform-version`, as aws-service-infrahouse-app's
environments: `drift-version-at-root` reads the repository root's. This repository's root
[`.terraform-version`](.terraform-version) is there for it, and is the fixture's one version: the fixture's
`.terraform-version` links to it, and the other environments link to the fixture's.

No drift self-test may reach `config-drift-pr`: it would create a `config-drift` environment here, unprotected. On a
pull request, whose ref isn't `main`, `config-drift-pr` is skipped by its own condition. On `main`, only the
environments in sync with their state run, and `drift` is `false`; `drift-with-changes` has
`if: github.ref != 'refs/heads/main'`.
[`tests/test_terraform_drift.py`](tests/test_terraform_drift.py), in `workflow-lint`, checks both, and runs the
workflow's step scripts with fakes of the commands they call: the Terraform version, the toolkit's virtualenv at 2.74.0,
`ih-plan has-changes`, `ih-github config-drift-pr`, the missing variables, and failures.

The module templates' self-tests run Checkov on [`tests/fixtures/checkov`](tests/fixtures/checkov), a log group that
passes two checks and fails a third, which its `.checkov.yml` skips: the job fails if Checkov doesn't read the file.
They also run the documentation build on [`tests/fixtures/docs`](tests/fixtures/docs), a one-page MkDocs project, and
the changelog with the fixture module's `cliff.toml`, github-control's as it renders for a module. What must never
run here is skipped by the shared workflows' own conditions: docs' deploy (it names the `github-pages` environment,
which GitHub would create here), the release (it would publish one), the review (it needs a `/review` comment and the
key) and the notification (it needs a failed run). The `docs` self-test runs on pull requests only, as the deploy job
would run on `main`, and no self-test runs on a tag. `module-templates-skipped` reads the run's jobs and fails unless
each of those four is there and skipped. [`tests/test_module_templates.py`](tests/test_module_templates.py), in
`workflow-lint`, checks the five workflows' inputs, permissions and conditions, that each caller above grants what its
workflow asks for, the notification's script with `node` against fakes of the GitHub API, and the assertion's step
with a stand-in `gh`. [`tests/test_terraform_module_review.py`](tests/test_terraform_module_review.py) runs the
review's steps from the workflow file: its github-script steps against the same fakes (the previous review read back
from the comment the last review posted, the comment updated or created, a long review truncated), and its shell steps
with a real git repository and a stand-in `npx` (the diff, the first review and the follow-up).

The service repositories' workflows run on this repository. `scanner-service` installs its own infrahouse-toolkit,
semgrep and osv-scanner and runs both jobs; on a pull request, `ih-github run` posts semgrep's output as a comment,
which the next run updates. `secrets-scan` runs TruffleHog over the pull request's commits, on pull requests only, as
the callers run it; its log's `finished scanning` line shows the bytes it read. The Slack notification can't post
here, as there is no token: `slack-notify` calls it with `if: github.repository != 'infrahouse/workflows'`, so GitHub
loads the workflow, its input and its secret on every run, and its job never runs.
[`tests/test_service_workflows.py`](tests/test_service_workflows.py), in `workflow-lint`, checks the three workflows'
inputs, secrets, runners and permissions, that the TruffleHog image is the action's own release, the scanners' step
scripts with stand-ins for `ih-github` and `semgrep`, the Slack payload as the action reads it, and that the token
goes to the post step only.

The modules' Trivy scan and the libraries' CI run on fixtures. `trivy` scans
[`tests/fixtures/trivy`](tests/fixtures/trivy), whose `trivy.yaml` skips `skipped/`, a log group without a KMS key,
which fails a check: the job fails if Trivy doesn't read the file. `trivy-without-config` scans `scanned/`, which has
no `trivy.yaml`, as a module without one. `python-ci` runs the make targets of
[`tests/fixtures/python-package`](tests/fixtures/python-package), a one-function library, on Python 3.12 and 3.13,
on the default runner, with the Terraform version of this repository's `.terraform-version`. Its targets run
[`step_env.py`](tests/fixtures/python-package/step_env.py) first, which fails a step that has AWS credentials or a
GitHub token, a checkout that kept its token, or another `python3` than setup-python's, and the test step if
`terraform` isn't that version. The role can't run here, as no role trusts this repository; it first runs in
pytest-infrahouse's caller pull request. [`tests/test_trivy.py`](tests/test_trivy.py) and
[`tests/test_python_ci.py`](tests/test_python_ci.py), in `workflow-lint`, check both workflows' inputs, permissions
and steps (the role only after `make lint`), the callers above, the fixtures, and `step_env.py` against stand-ins.

The pin check, [`scripts/check_action_pins.py`](scripts/check_action_pins.py), runs over `.github/` and fails on any
`uses:` that isn't local (`./...`, without `..`) or a full commit SHA with a `# vX.Y.Z` comment. It skips
`.github/workflows/vuln-scanner-pr.yml` and `.github/workflows/workflow-references.yml`, which github-control pushes
here, callers at `@v1`.

`workflow-reference-check` runs the workflow-reference check on this repository: every call in `self-test.yml` is
local, and github-control's scanner calls `@v1`. Its job isn't named `workflow-references`, as the callers' is, so
once github-control pushes the caller here too, each check keeps a name of its own.
[`tests/test_check_workflow_references.py`](tests/test_check_workflow_references.py), in `workflow-lint`, runs the
script on fixture workflow files for every form a call can take, allowed and refused, runs the workflow's own steps
against a git commit of the script (a commit that isn't a full SHA, a script at another commit), and checks the two
checkouts, the README's caller and this self-test.

On a workstation, in a virtualenv:

```bash
make bootstrap
make lint test
make test-fixture
```

`make lint` needs `actionlint` and `make test` `node`; `make test-fixture` needs `terraform` and Python 3.10 or later as
`python3`.

## Adding a workflow, an action or a secret

- Pin a new action to the full SHA of its release tag's commit, resolved in the action's own repository
  (dereference an annotated tag), with the full version in a comment. Once the organization allows only listed
  third-party actions (SEC-46 slice 6), a new action also needs an allowlist entry in github-control.
- A composite action's own `uses:` count too, and the pin check doesn't see them: read the action's `action.yml` at the
  pinned commit when it is added or updated, Renovate's monthly pull request included, and take a release that pins
  its steps by SHA.
- TruffleHog's image in `secrets-scanner.yml` moves with the action. When the action's pin moves to `vX.Y.Z`, set the
  step's `version:` to `X.Y.Z@<digest>`, with the digest the registry serves for that tag:

  ```bash
  version=X.Y.Z
  token=$(curl -fsS "https://ghcr.io/token?scope=repository:trufflesecurity/trufflehog:pull" | jq -r .token)
  curl -fsSI -H "Authorization: Bearer $token" \
    -H "Accept: application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json" \
    "https://ghcr.io/v2/trufflesecurity/trufflehog/manifests/$version" | grep -i docker-content-digest
  ```

  `tests/test_service_workflows.py` fails until both are the same release, so Renovate's update of the action stays
  red at `workflow-lint` until `version:` moves too.
- Add a self-test that calls the new workflow by local path.
- A test secret for module CI is a new optional entry under `on.workflow_call.secrets` in `terraform-module-ci.yml`,
  mapped by name into the test step's `env` only, with `tests/test_terraform_module_ci.py` and the fixture's
  `ci_env.py` updated. Never a pass-through of the caller's secrets.
- Don't add an input for one module repository: module CI and CD take none from their callers, and a module that
  differs is changed to fit (see [CLAUDE.md](CLAUDE.md)).
- A new workflow, a new optional input or a new optional secret is a minor release; see [RELEASING.md](RELEASING.md).
