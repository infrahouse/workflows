"""
Tests of python-ci.yml, which replaces the python-CI.yml of infrahouse-core and pytest-infrahouse, its two callers in
README.md, its self-test, and the self-test fixture's step check.

The self-test runs the fixture library's make targets on two Python versions with Terraform, and its step_env.py fails
a step that has AWS credentials or a token. What a green run can't show is checked here: the interface, that the
workflow asks for no permissions of its own, the order of the steps (the role only after `make lint`), what the role
step would get, and that step_env.py catches what it is there to catch.
"""

import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from typing import Dict, List

import pytest
import yaml

from test_module_templates import README, ROOT, WORKFLOWS, WORKING_DIRECTORY, Workflow

PYTHON_CI = "python-ci.yml"
FIXTURE = ROOT / "tests" / "fixtures" / "python-package"
STEP_ENV = FIXTURE / "step_env.py"
TERRAFORM_VERSION = (ROOT / ".terraform-version").read_text(encoding="utf-8").strip()
STEPS = [
    "Checkout",
    "Set up Python ${{ matrix.python-version }}",
    "Set up Terraform",
    "Install dependencies",
    "Lint",
    "Configure AWS credentials",
    "Test",
]


def readme_callers() -> List[dict]:
    """
    The callers in the workflow's README section: every YAML block in it, parsed.

    :return: infrahouse-core's caller, then pytest-infrahouse's.
    """
    text = README.read_text(encoding="utf-8")
    section = re.split(r"\n##+ ", text[text.index(f"### `{PYTHON_CI}`") :])[0]
    return [yaml.safe_load(block) for block in re.findall(r"```yaml\n(.*?)```", section, re.DOTALL)]


# --- The workflow ---


def test_is_a_reusable_workflow_only():
    """It runs only when a repository calls it."""
    assert list(Workflow.shared(PYTHON_CI).triggers) == ["workflow_call"]


def test_inputs():
    """The versions, required; Terraform and the role, off by default; the directory, for the self-test."""
    assert Workflow.shared(PYTHON_CI).inputs == {
        "python-versions": {"description": None, "type": "string", "required": True},
        "terraform-version": {"description": None, "type": "string", "default": ""},
        "role-arn": {"description": None, "type": "string", "default": ""},
        "aws-region": {"description": None, "type": "string", "default": ""},
        "role-duration-seconds": {"description": None, "type": "number", "default": 3600},
        "working-directory": WORKING_DIRECTORY,
    }


def test_reads_no_secret():
    """No declared secret, and no secret anywhere in the workflow: the role comes from the job's OIDC token."""
    assert "secrets" not in (Workflow.shared(PYTHON_CI).triggers["workflow_call"] or {})
    assert "secrets." not in (WORKFLOWS / PYTHON_CI).read_text(encoding="utf-8")


def test_asks_for_no_permissions():
    """
    Neither the workflow nor its job: the job has the caller's. infrahouse-core grants `contents: read`, and only
    pytest-infrahouse, which passes a role, grants `id-token: write` too.
    """
    workflow = Workflow.shared(PYTHON_CI)
    assert "permissions" not in workflow.document
    assert workflow.permissions("test") is None


def test_job():
    """One job per version, named by it, on GitHub's Ubuntu 24.04 runners, every version to the end."""
    job = Workflow.shared(PYTHON_CI).jobs["test"]
    assert list(Workflow.shared(PYTHON_CI).jobs) == ["test"]
    assert job["name"] == "Python ${{ matrix.python-version }}"
    assert job["runs-on"] == "ubuntu-24.04"
    assert job["strategy"] == {
        "fail-fast": False,
        "matrix": {"python-version": "${{ fromJSON(inputs.python-versions) }}"},
    }
    assert job["defaults"] == {"run": {"working-directory": "${{ inputs.working-directory }}"}}
    assert "env" not in job


def test_steps_in_order():
    """Terraform before the make targets; the role after `make lint`, so only `make test` has AWS credentials."""
    assert [step["name"] for step in Workflow.shared(PYTHON_CI).jobs["test"]["steps"]] == STEPS


@pytest.mark.parametrize(
    "name, command", [("Install dependencies", "make bootstrap"), ("Lint", "make lint"), ("Test", "make test")]
)
def test_make_steps(name: str, command: str):
    """Each runs one make target, with no expression in its script and no variables of its own."""
    assert Workflow.shared(PYTHON_CI).step("test", name) == {"name": name, "run": command}


def test_checkout_keeps_no_token():
    """Nothing after the checkout needs the job's token in git's configuration."""
    assert Workflow.shared(PYTHON_CI).step("test", "Checkout")["with"] == {"persist-credentials": False}


def test_python_is_the_matrix_version():
    """setup-python installs the job's version, which the make targets' python3 is."""
    step = Workflow.shared(PYTHON_CI).step("test", "Set up Python ${{ matrix.python-version }}")
    assert step["uses"].startswith("actions/setup-python@")
    assert step["with"] == {"python-version": "${{ matrix.python-version }}"}


def test_terraform_only_with_a_version():
    """Set up only when the caller passes a version, without the wrapper, as pytest-infrahouse's CI set it up."""
    step = Workflow.shared(PYTHON_CI).step("test", "Set up Terraform")
    assert step["if"] == "inputs.terraform-version != ''"
    assert step["uses"].startswith("hashicorp/setup-terraform@")
    assert step["with"] == {"terraform_version": "${{ inputs.terraform-version }}", "terraform_wrapper": False}


def test_role_only_with_an_arn():
    """Assumed only when the caller passes a role, with the workflow's name as the session's."""
    step = Workflow.shared(PYTHON_CI).step("test", "Configure AWS credentials")
    assert step["if"] == "inputs.role-arn != ''"
    assert step["uses"].startswith("aws-actions/configure-aws-credentials@")
    assert step["with"] == {
        "role-to-assume": "${{ inputs.role-arn }}",
        "role-session-name": "python-ci",
        "aws-region": "${{ inputs.aws-region }}",
        "role-duration-seconds": "${{ inputs.role-duration-seconds }}",
    }


# --- The callers in README.md ---


def test_readme_has_both_callers():
    """infrahouse-core's, then pytest-infrahouse's."""
    assert len(readme_callers()) == 2


@pytest.mark.parametrize("caller", readme_callers(), ids=["infrahouse-core", "pytest-infrahouse"])
def test_readme_caller_triggers_and_versions(caller: dict):
    """On pull requests to main, one job that calls the workflow at v1, its versions a JSON list of strings."""
    assert caller[True] == {"pull_request": {"branches": ["main"]}}
    assert list(caller["jobs"]) == ["python"]
    job = caller["jobs"]["python"]
    assert job["uses"] == f"infrahouse/workflows/.github/workflows/{PYTHON_CI}@v1"
    assert "secrets" not in job
    versions = json.loads(job["with"]["python-versions"])
    assert versions and all(re.fullmatch(r"3\.\d+", version) for version in versions)


def test_readme_infrahouse_core_caller():
    """Its versions only, reading the repository: no role, so no OIDC token, and no Terraform."""
    caller = readme_callers()[0]
    assert caller["permissions"] == {"contents": "read"}
    assert caller["jobs"]["python"]["with"] == {"python-versions": '["3.11", "3.12", "3.13"]'}
    assert "concurrency" not in caller


def test_readme_pytest_infrahouse_caller():
    """Its tester role, region and session, Terraform, its versions, and its concurrency group, as today."""
    caller = readme_callers()[1]
    assert caller["permissions"] == {"contents": "read", "id-token": "write"}
    assert caller["concurrency"] == {"group": "aws-control", "cancel-in-progress": False}
    assert caller["jobs"]["python"]["with"] == {
        "python-versions": '["3.10", "3.11", "3.12", "3.13"]',
        "terraform-version": "latest",
        "role-arn": "arn:aws:iam::303467602807:role/pytest-tester",
        "aws-region": "us-west-2",
        "role-duration-seconds": 43200,
    }


def test_readme_lists_the_workflow():
    """It has a row in the README's table of workflows."""
    assert f"| [`{PYTHON_CI}`](#" in README.read_text(encoding="utf-8")


# --- The self-test ---


def test_self_test(self_test: Workflow):
    """At the commit under test, on the fixture, two versions, the Terraform version the fixture expects, no role."""
    self_test.assert_calls("python-ci", PYTHON_CI)
    assert self_test.jobs["python-ci"]["permissions"] == {"contents": "read"}
    assert self_test.jobs["python-ci"]["with"] == {
        "python-versions": '["3.12", "3.13"]',
        "terraform-version": TERRAFORM_VERSION,
        "working-directory": "tests/fixtures/python-package",
    }


class StepEnv:
    """The fixture's step_env.py, run as a job's make step runs it, in a directory of its own."""

    def __init__(self, directory: Path):
        self._directory = directory
        self._bin = directory / "bin"
        self._bin.mkdir()

    # --- Public methods ---

    def stand_in_terraform(self, version: str):
        """
        Put a terraform on the PATH that reports a version, as ``terraform version -json`` does.

        :param version: The version it reports.
        """
        terraform = self._bin / "terraform"
        output = json.dumps({"terraform_version": version})
        terraform.write_text(f"#!/usr/bin/env bash\necho '{output}'\n", encoding="utf-8")
        terraform.chmod(terraform.stat().st_mode | stat.S_IXUSR)

    def run(self, arguments: List[str], env: Dict[str, str]) -> subprocess.CompletedProcess:
        """
        Run step_env.py in a job, with this Python as setup-python's, git's configuration empty, and more variables.

        :param arguments: Its arguments.
        :param env: Variables besides the job's.
        :return: The finished process.
        """
        environ = {
            "PATH": f"{self._bin}:{os.environ['PATH']}",
            "HOME": str(self._directory),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GITHUB_ACTIONS": "true",
            "pythonLocation": sys.prefix,
            **env,
        }
        return subprocess.run(
            [sys.executable, str(STEP_ENV), *arguments],
            cwd=self._directory,
            env=environ,
            capture_output=True,
            text=True,
            check=False,
        )


@pytest.fixture(name="step_env")
def fixture_step_env(tmp_path: Path) -> StepEnv:
    """step_env.py, in the test's directory."""
    return StepEnv(tmp_path)


@pytest.mark.parametrize("step", ["bootstrap", "lint", "test"])
def test_step_env_passes_a_clean_step(step_env: StepEnv, step: str):
    """No AWS credentials, no token, setup-python's python3."""
    result = step_env.run([step], {})
    assert result.returncode == 0, result.stdout


def test_step_env_checks_terraform(step_env: StepEnv):
    """The test step's terraform must be the version the self-test passes."""
    step_env.stand_in_terraform(TERRAFORM_VERSION)
    assert step_env.run(["test", "--terraform-version", TERRAFORM_VERSION], {}).returncode == 0
    result = step_env.run(["test", "--terraform-version", "0.0.1"], {})
    assert result.returncode == 1
    assert f"terraform is {TERRAFORM_VERSION}, not 0.0.1" in result.stdout


@pytest.mark.parametrize(
    "name", ["AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "GITHUB_TOKEN", "GH_TOKEN"]
)
def test_step_env_fails_a_step_with_credentials(step_env: StepEnv, name: str):
    """It names the variable, never its value."""
    result = step_env.run(["lint"], {name: "secret-value"})
    assert result.returncode == 1
    assert f"{name} is set" in result.stdout
    assert "secret-value" not in result.stdout + result.stderr


def test_step_env_fails_a_kept_checkout_token(step_env: StepEnv, tmp_path: Path):
    """A checkout that persisted its credentials leaves an extraheader in git's configuration."""
    (tmp_path / ".gitconfig").write_text(
        '[http "https://github.com/"]\n\textraheader = AUTHORIZATION: basic secret-value\n', encoding="utf-8"
    )
    result = step_env.run(["bootstrap"], {})
    assert result.returncode == 1
    assert "the checkout kept its token" in result.stdout
    assert "secret-value" not in result.stdout


def test_step_env_fails_another_python(step_env: StepEnv):
    """The step's python3 must be setup-python's."""
    result = step_env.run(["bootstrap"], {"pythonLocation": "/opt/hostedtoolcache/Python/3.0.0/x64"})
    assert result.returncode == 1
    assert "not setup-python's" in result.stdout


def test_step_env_checks_nothing_outside_a_job(step_env: StepEnv):
    """On a workstation, `make -C tests/fixtures/python-package bootstrap lint test` runs without the checks."""
    assert step_env.run(["lint"], {"GITHUB_ACTIONS": "", "GH_TOKEN": "secret-value"}).returncode == 0
