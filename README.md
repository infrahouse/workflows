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
only to a tested release, and a change that breaks callers goes to `v2`.

The design is "Design: pinning GitHub Actions in one place (SEC-46 slice 6)", attached to the Linear ticket SEC-46.

## Workflows

| Workflow | Replaces |
| --- | --- |
| [`terraform-module-ci.yml`](#terraform-module-ciyml) | a module's `terraform-CI.yml` |
| [`terraform-module-cd.yml`](#terraform-module-cdyml) | a module's `terraform-CD.yml` |
| [`vulnerability-scanner-public.yml`](#vulnerability-scanner-publicyml) | `vuln-scanner-pr-public.yml` |
| [`vulnerability-scanner-private.yml`](#vulnerability-scanner-privateyml) | `vuln-scanner-pr-private.yml` |

The two scanners replace the templates of the same names in github-control's `modules/plain-repo/files/`.

Only module CI reads secrets: an explicit list of optional ones, each given to the steps that need it by name. A caller
passes them with `secrets: inherit`. A caller must grant at least the permissions a workflow lists; the workflow can't
use more than the caller grants. Concurrency stays in the caller.

A job in a called workflow reports its check as `<caller job> / <called job>`, for example
`terraform / Terraform Test`. A repository's required checks change when it starts calling a shared workflow.

### `terraform-module-ci.yml`

Lints and tests a Terraform module: checkout, AWS credentials from an OIDC role, Terraform, Python, then
`make bootstrap`, `make lint` and `make test`, the last with Google Cloud credentials when the caller asks for
[workload identity](#google-cloud-workload-identity). The job is named `Terraform Test`.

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

| Input | Default | Description |
| --- | --- | --- |
| `role-arn` | required | The tester role, assumed through OIDC. `""` skips the AWS step. |
| `aws-region` | `us-west-1` | Region of the role's session. |
| `role-duration-seconds` | `7200` | Duration of the role's session. |
| `role-session-name` | `terraform-ci` | Session name, as CloudTrail records it. |
| `timeout-minutes` | `120` | Job timeout. |
| `runs-on` | `'["self-hosted", "Linux", "noble"]'` | Runner labels as JSON: a list, or a string, `'"ubuntu-latest"'`. |
| `environment` | `""` | Deployment environment of the job. `""` runs it without one. |
| `python-version` | `"3.13"` | Python for `actions/setup-python`. `""` skips the step. |
| `terraform-version` | `latest` | Terraform for `hashicorp/setup-terraform`. |
| `lint-target` | `lint` | Make target(s) of the code style check, separated by spaces. |
| `test-target` | `test` | Make target(s) of the tests, separated by spaces. |
| `working-directory` | `.` | Where the make targets run, relative to the repository root. |
| `gcp-workload-identity-provider` | `""` | Google workload identity provider's resource name. `""` skips Google. |
| `gcp-service-account` | `""` | Service account the tests impersonate. Required with the provider. |
| `gcp-project` | `""` | Google Cloud project ID, the tests' `GOOGLE_PROJECT`. Required with the provider. |

A caller that names its role session differently writes the name in `with:`, expressions included, for example
`role-session-name: ${{ github.event.repository.name }}-${{ github.run_id }}`. A caller's `env` context isn't available
in `with:`, so a name kept in `env.SESSION_NAME` today is written out inline.

This is terraform-aws-state-bucket's CI, whose other values are all the defaults:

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
    with:
      role-arn: "arn:aws:iam::303467602807:role/state-bucket-tester"
    secrets: inherit
```

A module whose tests read a test secret passes `secrets: inherit`, as every caller does. terraform-aws-actions-runner's
CI, whose `make test` passes `$(CI_TEST_TOKEN)` to pytest, becomes:

```yaml
jobs:
  terraform:
    uses: infrahouse/workflows/.github/workflows/terraform-module-ci.yml@v1
    with:
      role-arn: "arn:aws:iam::303467602807:role/actions-runner-tester"
      role-duration-seconds: 28800
      role-session-name: >-
        ${{ github.repository_owner }}-${{ github.event.repository.name }}-${{ github.workflow }}-${{ github.run_id }}
      timeout-minutes: 240
    secrets: inherit
```

A module with a Terraform version matrix keeps the matrix in the caller:

```yaml
jobs:
  terraform:
    strategy:
      fail-fast: false
      matrix:
        terraform: ["1.5.7", "latest"]
    uses: infrahouse/workflows/.github/workflows/terraform-module-ci.yml@v1
    with:
      role-arn: "arn:aws:iam::303467602807:role/pypiserver-tester"
      aws-region: us-west-2
      terraform-version: ${{ matrix.terraform }}
    secrets: inherit
```

#### Google Cloud workload identity

With `gcp-workload-identity-provider` set, the test step gets Google Cloud credentials through workload identity
federation, as terraform-aws-openvpn's tests need. No third-party action is involved:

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

terraform-aws-openvpn's CI becomes, with its other values at the defaults:

```yaml
jobs:
  terraform:
    uses: infrahouse/workflows/.github/workflows/terraform-module-ci.yml@v1
    with:
      role-arn: "arn:aws:iam::303467602807:role/openvpn-tester"
      python-version: "3.14"
      gcp-workload-identity-provider: >-
        projects/145076599640/locations/global/workloadIdentityPools/github/providers/github-oidc
      gcp-service-account: "openvpn-tester@openvpn-427715.iam.gserviceaccount.com"
      gcp-project: "openvpn-427715"
    secrets: inherit
```

`secrets: inherit` passes `OPENVPN_CLIENT_SECRET` and `GH_TOKEN`. Its separate checkov step moves into its own
`make lint`, in terraform-aws-openvpn.

### `terraform-module-cd.yml`

Publishes a module to registry.infrahouse.com when a tag is pushed: checkout, the module's registry role, Python,
`make bootstrap`, then `ih-registry upload`, in the `production` environment. The job is named `Publish Module`.

**Permissions:** `id-token: write`, `contents: read`.

**Secrets:** none. The caller needs no `secrets: inherit`.

| Input | Default | Description |
| --- | --- | --- |
| `role-arn` | required | The registry role, `ih-tf-<repository>-github`. `""` skips the AWS step. |
| `aws-region` | `us-west-1` | Region of the role's session. |
| `role-session-name` | `github-actions` | Session name, as CloudTrail records it. |
| `timeout-minutes` | `60` | Job timeout. |
| `runs-on` | `'["self-hosted", "Linux", "noble"]'` | Runner labels as JSON. |
| `environment` | `production` | Deployment environment. The registry role trusts `production` only. |
| `python-version` | `"3.14"` | Python for `actions/setup-python`. `""` skips the step. |
| `working-directory` | `.` | Where `make bootstrap` and the upload run. |

`ih-registry` is infrahouse-toolkit's: the self-hosted runners have it, and a module whose requirements list
infrahouse-toolkit installs it in `make bootstrap`.

This is terraform-aws-s3-bucket's CD, whose values are all the defaults:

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
    with:
      role-arn: "arn:aws:iam::493370826424:role/ih-tf-terraform-aws-s3-bucket-github"
```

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

`ih-github scan` on the self-hosted runners (`["self-hosted", "Linux"]`), for private repositories. `ih-github` and
`osv-scanner` come from the runner image. On a pull request, it posts the vulnerabilities it finds as a comment. The
job is named `osv-scan`.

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

## Self-tests

[`.github/workflows/self-test.yml`](.github/workflows/self-test.yml) runs on every pull request, Renovate's
included, and on every push to `main`. It calls each shared workflow by local path (`./.github/workflows/...`), so it
tests the commit under review. It uses no AWS role and no secrets.

| Check | What it runs |
| --- | --- |
| `module-ci / Terraform Test` | Module CI on the fixture in `tests/fixtures/terraform-module`, `role-arn: ""`. |
| `module-ci-google / Terraform Test` | Module CI with workload identity inputs, through a provider no pool has. |
| `module-cd / Publish Module` | Module CD on the fixture: no role, no environment, a stand-in `ih-registry`. |
| `scanner-public / osv-scan` | The public scanner with today's arguments. |
| `scanner-public-scan / osv-scan` | The public scanner with `-r ./`: it scans this repository's `requirements.txt`. |
| `scanner-private / osv-scan` | The private scanner on the self-hosted runners. |
| `workflow-lint` | `make lint test`: yamllint, actionlint, the pin check, black, pylint, pytest. |

Both module CI jobs check each step's variables: the fixture's targets run
[`ci_env.py`](tests/fixtures/terraform-module/ci_env.py) first, which fails when a step has a variable it shouldn't
or lacks one it should. It prints only names and whether each is unset or empty. In both, `GITHUB_TOKEN` is in the
three `make` steps, `CI_TEST_TOKEN` and `OPENVPN_CLIENT_SECRET` in the test step only, empty, as no self-test passes a
secret. `GOOGLE_APPLICATION_CREDENTIALS` and `GOOGLE_PROJECT` are in `module-ci-google`'s test step only. In
`module-cd`, whose bootstrap runs the same check, the bootstrap step has none of them.

`module-ci-google` calls Google nothing: no workload identity pool trusts this repository. Its `test-google` target
runs [`test_google_credentials.py`](tests/fixtures/terraform-module/tests/test_google_credentials.py) on the credential
configuration: its mode, owner and place, every field, `google.auth.default()` reading it as URL-sourced identity pool
credentials that impersonate the service account, and the subject token Google's library fetches from its source,
a GitHub OIDC token with the provider's default audience. The job's log shows its last step removing it.
[`tests/test_terraform_module_ci.py`](tests/test_terraform_module_ci.py), in `workflow-lint`, runs the Google steps'
scripts and the test step's from the workflow file: invalid inputs, a stale directory, and the removal after a failed
test step. What only a real pool can show (Google's STS accepting the token, the impersonation, Terraform's google
provider) is tested when terraform-aws-openvpn calls the workflow.

The CD self-test runs the workflow's real `ih-registry upload` step. The fixture's `make bootstrap` puts its `bin/`
first on the job's `PATH`, so the step runs `tests/fixtures/terraform-module/bin/ih-registry`, a stand-in that
publishes nothing and fails unless it is called with exactly `upload`.

The pin check, [`scripts/check_action_pins.py`](scripts/check_action_pins.py), runs over `.github/` and fails on any
`uses:` that isn't local (`./...`, without `..`) or a full commit SHA with a `# vX.Y.Z` comment. It skips
`.github/workflows/vuln-scanner-pr.yml`, which github-control pushes here and pins itself.

On a workstation, in a virtualenv:

```bash
make bootstrap
make lint test
make test-fixture
```

`make lint` needs `actionlint`; `make test-fixture` needs `terraform`.

## Adding a workflow, an action or a secret

- Pin a new action to the full SHA of its release tag's commit, resolved in the action's own repository
  (dereference an annotated tag), with the full version in a comment. Once the organization allows only listed
  third-party actions (SEC-46 slice 6), a new action also needs an allowlist entry in github-control.
- Add a self-test that calls the new workflow by local path.
- A test secret for module CI is a new optional entry under `on.workflow_call.secrets` in `terraform-module-ci.yml`,
  mapped by name into the test step's `env` only, with `tests/test_terraform_module_ci.py` and the fixture's
  `ci_env.py` updated. Never a pass-through of the caller's secrets.
- A new workflow, a new optional input or a new optional secret is a minor release; see [RELEASING.md](RELEASING.md).
