"""
Tests of what lets a module repository call terraform-module-ci.yml and terraform-module-cd.yml with no inputs: the
AWS role each workflow derives from the caller's repository name, the ``aws-credentials`` switch that turns AWS off,
and the defaults, which are the configuration every module runs.

The "Choose the AWS role" step's script is taken from each workflow file and run with GitHub's bash command line, as
the runner runs it, with the values GitHub would substitute for its ``env`` expressions. Nothing calls AWS. The live
self-tests ``module-ci-defaults`` and ``module-cd-defaults`` in self-test.yml run both workflows with AWS off.
"""

import os
import re
import subprocess
from pathlib import Path
from typing import Dict, List, Optional

import pytest
import yaml

ROOT = Path(__file__).parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
SELF_TEST = WORKFLOWS / "self-test.yml"

CHOOSE_ROLE = "Choose the AWS role"
CONFIGURE_AWS = "Configure AWS Credentials"
CHOOSE_ROLE_ID = "aws-role"
FIXTURE = "tests/fixtures/terraform-module"

# The role conventions (SEC-46 slice 6): a module's tester role in the CI account, after aws-control-303467602807's
# tester_roles, and its registry role in the registry account, as every module CD's role is today.
CI_ROLE_FORMAT = "arn:aws:iam::303467602807:role/<module>-tester"
CD_ROLE_FORMAT = "arn:aws:iam::493370826424:role/ih-tf-<repository>-github"
NOBLE = '["self-hosted", "Linux", "noble"]'
# The module tester roles' maximum session duration, 12 hours (max_session_duration = 12 * 3600 in
# aws-control-303467602807's aws_iam_role.tester.tf), also AWS's maximum. AWS refuses a longer session.
TESTER_ROLE_MAX_SESSION_SECONDS = 12 * 3600

# The decided configuration: what a caller with no `with:` block runs. One Python, 3.13; one runner set; module CI's
# timeout and role session; no CI environment, production for CD; Terraform latest, no matrix.
EXPECTED_CI_INPUTS = {
    "role-arn": ("string", "derived"),
    "aws-credentials": ("boolean", True),
    "aws-region": ("string", "us-west-1"),
    "role-duration-seconds": ("number", 28800),
    "role-session-name": ("string", "terraform-ci"),
    "timeout-minutes": ("number", 240),
    "runs-on": ("string", NOBLE),
    "environment": ("string", ""),
    "python-version": ("string", "3.13"),
    "terraform-version": ("string", "latest"),
    "lint-target": ("string", "lint"),
    "test-target": ("string", "test"),
    "working-directory": ("string", "."),
    "gcp-workload-identity-provider": ("string", ""),
    "gcp-service-account": ("string", ""),
    "gcp-project": ("string", ""),
}
EXPECTED_CD_INPUTS = {
    "role-arn": ("string", "derived"),
    "aws-credentials": ("boolean", True),
    "aws-region": ("string", "us-west-1"),
    "role-session-name": ("string", "github-actions"),
    "timeout-minutes": ("number", 60),
    "runs-on": ("string", NOBLE),
    "environment": ("string", "production"),
    "python-version": ("string", "3.13"),
    "working-directory": ("string", "."),
}

# Repository names and the roles each workflow derives from them.
DERIVED_ROLES = [
    (
        "infrahouse/terraform-aws-state-bucket",
        "arn:aws:iam::303467602807:role/state-bucket-tester",
        "arn:aws:iam::493370826424:role/ih-tf-terraform-aws-state-bucket-github",
    ),
    (
        "infrahouse/terraform-aws-ecs",
        "arn:aws:iam::303467602807:role/ecs-tester",
        "arn:aws:iam::493370826424:role/ih-tf-terraform-aws-ecs-github",
    ),
    (
        "infrahouse/terraform-aws-iso27001",
        "arn:aws:iam::303467602807:role/iso27001-tester",
        "arn:aws:iam::493370826424:role/ih-tf-terraform-aws-iso27001-github",
    ),
    (
        "infrahouse/terraform-aws-gh-identity-provider",
        "arn:aws:iam::303467602807:role/gh-identity-provider-tester",
        "arn:aws:iam::493370826424:role/ih-tf-terraform-aws-gh-identity-provider-github",
    ),
    (
        "infrahouse/terraform-aws-guardduty-configuration",
        "arn:aws:iam::303467602807:role/guardduty-configuration-tester",
        "arn:aws:iam::493370826424:role/ih-tf-terraform-aws-guardduty-configuration-github",
    ),
]
# Repository names no role is derived from.
NOT_MODULES = [
    "infrahouse/workflows",
    "infrahouse/aws-control-303467602807",
    "infrahouse/terraform-google-network",
    "infrahouse/terraform-aws-",
    "infrahouse/terraform-aws-State-Bucket",
    "infrahouse/terraform-aws-state_bucket",
    "infrahouse/terraform-aws--state-bucket",
    "infrahouse/terraform-aws-state-bucket-",
    "infrahouse/terraform-aws-state.bucket",
    "infrahouse/my-terraform-aws-state-bucket",
    "",
]
OTHER_ROLE = "arn:aws:iam::990466748045:role/org-governance-tester"


class ModuleWorkflow:
    """terraform-module-ci.yml or terraform-module-cd.yml, parsed."""

    def __init__(self, path: Path):
        self._workflow = yaml.safe_load(path.read_text(encoding="utf-8"))

    # --- Public properties ---

    @property
    def inputs(self) -> Dict[str, dict]:
        """The ``on.workflow_call.inputs`` mapping. PyYAML reads the key ``on`` as ``True``."""
        return self._workflow[True]["workflow_call"]["inputs"]

    @property
    def input_specs(self) -> Dict[str, tuple]:
        """Each input's type and default."""
        return {name: (spec["type"], spec.get("default")) for name, spec in self.inputs.items()}

    @property
    def job(self) -> dict:
        """The workflow's one job."""
        (job,) = self._workflow["jobs"].values()
        return job

    @property
    def steps(self) -> List[dict]:
        """The job's steps, in order."""
        return self.job["steps"]

    # --- Public methods ---

    def step(self, name: str) -> dict:
        """
        The step named ``name``.

        :param name: The step's name.
        :return: The step's mapping.
        :raises KeyError: If no step, or more than one, has that name.
        """
        matches = [step for step in self.steps if step.get("name") == name]
        if len(matches) != 1:
            raise KeyError(name)
        return matches[0]


class SelfTest:
    """self-test.yml, parsed."""

    MODULE_WORKFLOW = re.compile(r"\./\.github/workflows/terraform-module-c[id]\.yml")

    def __init__(self, path: Path = SELF_TEST):
        self._workflow = yaml.safe_load(path.read_text(encoding="utf-8"))

    # --- Public properties ---

    @property
    def module_jobs(self) -> Dict[str, dict]:
        """The self-test jobs that call module CI or CD, by ID."""
        return {name: job for name, job in self._workflow["jobs"].items() if self._calls_a_module_workflow(job)}

    # --- Public methods ---

    def job(self, name: str) -> dict:
        """
        A self-test job that calls module CI or CD.

        :param name: The job's ID.
        :return: The job's mapping.
        :raises KeyError: If no such job calls module CI or CD.
        """
        return self.module_jobs[name]

    # --- Private methods ---

    def _calls_a_module_workflow(self, job: dict) -> bool:
        return self.MODULE_WORKFLOW.fullmatch(job.get("uses", "")) is not None


class RoleStep:
    """
    A workflow's "Choose the AWS role" step, whose script runs as the runner runs it, with
    ``bash --noprofile --norc -eo pipefail <file>`` and the values GitHub would substitute for its ``env``.
    """

    def __init__(self, workflow: ModuleWorkflow, directory: Path):
        self._workflow = workflow
        self._directory = directory
        self._output = directory / "github-output"

    # --- Public methods ---

    def run(
        self, repository: str, role_arn: str = "derived", aws_credentials: str = "true"
    ) -> subprocess.CompletedProcess:
        """
        Run the step.

        :param repository: ``github.repository``, the caller's ``owner/name``.
        :param role_arn: The ``role-arn`` input.
        :param aws_credentials: The ``aws-credentials`` input, as GitHub renders a boolean: ``true`` or ``false``.
        :return: The finished process, its output captured.
        """
        step = self._workflow.step(CHOOSE_ROLE)
        env = {
            "PATH": os.environ["PATH"],
            "HOME": str(self._directory),
            "AWS_CREDENTIALS": aws_credentials,
            "ROLE_ARN": role_arn,
            "REPOSITORY": repository,
            "ROLE_ARN_FORMAT": step["env"]["ROLE_ARN_FORMAT"],
            "GITHUB_OUTPUT": str(self._output),
        }
        script = self._directory / "choose-the-aws-role.sh"
        script.write_text(step["run"], encoding="utf-8")
        # GitHub's command line for a `shell: bash` step.
        command = ["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)]
        return subprocess.run(command, cwd=self._directory, env=env, capture_output=True, text=True, check=False)

    def written(self) -> Optional[str]:
        """
        The step's output file, if the step wrote one.

        :return: The file's text, or None when the step wrote nothing.
        """
        return self._output.read_text(encoding="utf-8") if self._output.exists() else None


@pytest.fixture(name="ci")
def fixture_ci() -> ModuleWorkflow:
    """terraform-module-ci.yml."""
    return ModuleWorkflow(WORKFLOWS / "terraform-module-ci.yml")


@pytest.fixture(name="cd")
def fixture_cd() -> ModuleWorkflow:
    """terraform-module-cd.yml."""
    return ModuleWorkflow(WORKFLOWS / "terraform-module-cd.yml")


@pytest.fixture(name="workflow", params=["terraform-module-ci.yml", "terraform-module-cd.yml"])
def fixture_workflow(request: pytest.FixtureRequest) -> ModuleWorkflow:
    """Each of the two module workflows."""
    return ModuleWorkflow(WORKFLOWS / request.param)


@pytest.fixture(name="self_test")
def fixture_self_test() -> SelfTest:
    """self-test.yml."""
    return SelfTest()


# --- The defaults: a caller with no inputs runs the decided configuration ---


def test_module_ci_defaults(ci: ModuleWorkflow):
    """Module CI's inputs and their defaults are the decided configuration."""
    assert ci.input_specs == EXPECTED_CI_INPUTS


def test_module_cd_defaults(cd: ModuleWorkflow):
    """Module CD's inputs and their defaults are the decided configuration; its Python is module CI's."""
    assert cd.input_specs == EXPECTED_CD_INPUTS


def test_module_ci_role_session_outlasts_the_job(ci: ModuleWorkflow):
    """
    Module CI's default role session lasts longer than its default timeout, so the credentials don't expire while the
    job runs, and no longer than the tester roles allow, or assuming the role fails.
    """
    timeout_minutes = ci.input_specs["timeout-minutes"][1]
    session_seconds = ci.input_specs["role-duration-seconds"][1]
    assert timeout_minutes * 60 < session_seconds <= TESTER_ROLE_MAX_SESSION_SECONDS


def test_no_input_is_required(workflow: ModuleWorkflow):
    """A caller may omit every input."""
    assert [name for name, spec in workflow.inputs.items() if spec.get("required", False)] == []


# --- The role step, as declared ---


def test_role_formats(ci: ModuleWorkflow, cd: ModuleWorkflow):
    """CI derives the tester role, CD the registry role."""
    assert ci.step(CHOOSE_ROLE)["env"]["ROLE_ARN_FORMAT"] == CI_ROLE_FORMAT
    assert cd.step(CHOOSE_ROLE)["env"]["ROLE_ARN_FORMAT"] == CD_ROLE_FORMAT


def test_role_step_is_the_same_in_both(ci: ModuleWorkflow, cd: ModuleWorkflow):
    """Both workflows run the same script, with the same variables except the role's format."""
    ci_step, cd_step = ci.step(CHOOSE_ROLE), cd.step(CHOOSE_ROLE)
    assert ci_step["run"] == cd_step["run"]
    assert {**ci_step["env"], "ROLE_ARN_FORMAT": None} == {**cd_step["env"], "ROLE_ARN_FORMAT": None}


def test_role_step_takes_inputs_from_env(workflow: ModuleWorkflow):
    """The inputs and the repository reach the script through ``env``; no expression is pasted into it."""
    step = workflow.step(CHOOSE_ROLE)
    assert step["id"] == CHOOSE_ROLE_ID
    assert "${{" not in step["run"]
    assert {name: value for name, value in step["env"].items() if name != "ROLE_ARN_FORMAT"} == {
        "AWS_CREDENTIALS": "${{ inputs.aws-credentials }}",
        "ROLE_ARN": "${{ inputs.role-arn }}",
        "REPOSITORY": "${{ github.repository }}",
    }


def test_credentials_come_from_the_role_step(workflow: ModuleWorkflow):
    """The role is chosen right after the checkout, and the AWS credentials step assumes it, or is skipped."""
    names = [step["name"] for step in workflow.steps]
    assert names[:3] == ["Checkout", CHOOSE_ROLE, CONFIGURE_AWS]
    configure = workflow.step(CONFIGURE_AWS)
    assert configure["if"] == f"steps.{CHOOSE_ROLE_ID}.outputs.arn != ''"
    assert configure["with"]["role-to-assume"] == f"${{{{ steps.{CHOOSE_ROLE_ID}.outputs.arn }}}}"


def test_no_other_step_reads_role_arn(workflow: ModuleWorkflow):
    """Only the role step reads the role inputs; everything else takes the role it chose."""
    for step in workflow.steps:
        if step["name"] == CHOOSE_ROLE:
            continue
        text = yaml.safe_dump(step)
        assert "inputs.role-arn" not in text, step["name"]
        assert "inputs.aws-credentials" not in text, step["name"]


# --- Deriving the role ---


@pytest.mark.parametrize(
    "workflow_file, repository, expected",
    [("terraform-module-ci.yml", repository, ci_role) for repository, ci_role, _ in DERIVED_ROLES]
    + [("terraform-module-cd.yml", repository, cd_role) for repository, _, cd_role in DERIVED_ROLES],
)
def test_derives_the_role(tmp_path: Path, workflow_file: str, repository: str, expected: str):
    """With role-arn's default, each workflow derives its role from the repository's name."""
    step = RoleStep(ModuleWorkflow(WORKFLOWS / workflow_file), tmp_path)
    result = step.run(repository)
    assert result.returncode == 0, result.stdout + result.stderr
    assert step.written() == f"arn={expected}\n"
    assert f"derived from the repository's name, {repository.split('/')[1]}: {expected}" in result.stdout


@pytest.mark.parametrize("repository", NOT_MODULES)
def test_refuses_a_repository_not_named_terraform_aws(workflow: ModuleWorkflow, tmp_path: Path, repository: str):
    """A repository that isn't terraform-aws-<module> fails with an error annotation, and no role is chosen."""
    step = RoleStep(workflow, tmp_path)
    result = step.run(repository)
    assert result.returncode == 1
    assert f"::error::Can't derive the AWS role: the repository's name, '{repository.partition('/')[2]}'," in (
        result.stdout
    )
    assert "terraform-aws-<module>" in result.stdout
    assert step.written() is None


# --- Another role, and no role ---


@pytest.mark.parametrize("repository", ["infrahouse/terraform-aws-org-governance", "infrahouse/workflows"])
def test_role_arn_names_another_role(workflow: ModuleWorkflow, tmp_path: Path, repository: str):
    """A caller that passes role-arn keeps its role, whatever the repository's name."""
    step = RoleStep(workflow, tmp_path)
    result = step.run(repository, role_arn=OTHER_ROLE)
    assert result.returncode == 0, result.stdout + result.stderr
    assert step.written() == f"arn={OTHER_ROLE}\n"


@pytest.mark.parametrize("repository", ["infrahouse/terraform-aws-state-bucket", "infrahouse/workflows"])
def test_empty_role_arn_skips_aws(workflow: ModuleWorkflow, tmp_path: Path, repository: str):
    """An empty role-arn still skips AWS, as on v1.0 and v1.1: no role, no derivation."""
    step = RoleStep(workflow, tmp_path)
    result = step.run(repository, role_arn="")
    assert result.returncode == 0, result.stdout + result.stderr
    assert step.written() == "arn=\n"
    assert "No AWS role: role-arn is empty" in result.stdout


@pytest.mark.parametrize("role_arn", ["derived", ""])
@pytest.mark.parametrize("repository", ["infrahouse/terraform-aws-state-bucket", "infrahouse/workflows"])
def test_aws_credentials_false_skips_aws(workflow: ModuleWorkflow, tmp_path: Path, repository: str, role_arn: str):
    """aws-credentials false chooses no role and derives none, so any repository may use it."""
    step = RoleStep(workflow, tmp_path)
    result = step.run(repository, role_arn=role_arn, aws_credentials="false")
    assert result.returncode == 0, result.stdout + result.stderr
    assert step.written() == "arn=\n"
    assert "No AWS role: aws-credentials is false" in result.stdout


def test_aws_credentials_false_with_a_role_fails(workflow: ModuleWorkflow, tmp_path: Path):
    """A role with aws-credentials false is a contradiction: the step fails instead of picking one."""
    step = RoleStep(workflow, tmp_path)
    result = step.run("infrahouse/terraform-aws-state-bucket", role_arn=OTHER_ROLE, aws_credentials="false")
    assert result.returncode == 1
    assert f"::error::aws-credentials is false, but role-arn is {OTHER_ROLE}" in result.stdout
    assert step.written() is None


# --- The self-tests ---


def test_defaults_self_tests_pass_no_other_input(self_test: SelfTest):
    """The no-input self-tests pass only what a self-test can't do without: AWS off, the fixture, no environment."""
    ci_job, cd_job = self_test.job("module-ci-defaults"), self_test.job("module-cd-defaults")
    assert ci_job["uses"] == "./.github/workflows/terraform-module-ci.yml"
    assert ci_job["with"] == {"aws-credentials": False, "working-directory": FIXTURE}
    assert cd_job["uses"] == "./.github/workflows/terraform-module-cd.yml"
    assert cd_job["with"] == {
        "aws-credentials": False,
        "environment": "",
        "working-directory": FIXTURE,
    }


def test_v1_1_self_tests_keep_the_empty_role_arn(self_test: SelfTest):
    """v1.1.0's module self-tests still skip AWS with an empty role-arn, so that way keeps working."""
    for name in ("module-ci", "module-ci-google", "module-cd"):
        assert self_test.job(name)["with"]["role-arn"] == "", name
        assert "aws-credentials" not in self_test.job(name)["with"], name


def test_no_self_test_assumes_a_role(self_test: SelfTest):
    """Every module self-test turns AWS off, one way or the other, and none passes secrets."""
    jobs = self_test.module_jobs
    assert len(jobs) == 5
    for name, job in jobs.items():
        with_ = job["with"]
        assert with_.get("aws-credentials") is False or with_.get("role-arn") == "", name
        assert "secrets" not in job, name
