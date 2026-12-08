"""
Tests of .github/workflows/terraform-drift.yml, the drift workflow of every Terraform root repository, and of its
self-tests in self-test.yml.

The scripts of the workflow's steps are taken from the workflow file and run with GitHub's bash command line, as the
runner runs them, with the values GitHub would substitute for their ``env`` expressions and fakes of the commands
they call. The live self-tests (the ``drift-*`` jobs in self-test.yml) run the workflow itself against the fixture
in tests/fixtures/terraform-root; these tests cover what a green run can't show: the interface callers rely on, a
failing command, a missing variable or token, and that nothing here can reach the job that names the config-drift
environment.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Mapping

import pytest
import yaml

ROOT = Path(__file__).parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "terraform-drift.yml"
SELF_TEST = ROOT / ".github" / "workflows" / "self-test.yml"
FIXTURE = ROOT / "tests" / "fixtures" / "terraform-root"
FETCHES_MAIN = FIXTURE / "environments" / "fetches-main"
# The self-test jobs that call the drift workflow, and the fixture environment each plans.
DRIFT_SELF_TESTS = {
    "drift-without-changes": "in-sync",
    "drift-with-changes": "drifted",
    "drift-fetches-main": "fetches-main",
    "drift-version-at-root": "version-at-root",
}
# A service repository's environment, relative to the repository's root.
ENVIRONMENT = Path("environments") / "production"

DRIFT_JOB = "terraform-drift"
PR_JOB = "config-drift-pr"
TOOLKIT_VERSION = "2.74.0"
TOOLKIT_DIRECTORY = "terraform-drift-toolkit"
# The App infrahouse-config-drift (IH-211). Not a secret.
APP_ID = "6078277"

READ_VERSION = "Read the Terraform version"
INSTALL_TOOLKIT = "Install infrahouse-toolkit"
JOB_VIRTUALENV = "Create the job's virtualenv"
BOOTSTRAP = "Setup Python Environment"
PLAN = "Terraform Plan"
CHECK_DRIFT = "Check for drift"
CHECK_VARIABLES = "Check the config-drift variables"
ASSUME_ROLE = "Assume the role that may sign as the App"
EXPLAIN_ROLE = "Explain a refused role"
OPEN_PR = "Open or update the drift pull request"

EXPRESSION = re.compile(r"\$\{\{.*?\}\}", re.DOTALL)
EXPECTED_INPUTS = {
    "env": {"type": "string", "required": True},
    "ci-environment": {"type": "string", "required": True},
    "role-arn": {"type": "string", "required": True},
    "working-directory": {"type": "string", "default": "."},
    "aws-region": {"type": "string", "default": "us-west-1"},
    "role-session-name": {"type": "string", "default": "terraform-drift"},
    "runs-on": {"type": "string", "default": '["self-hosted", "Linux", "noble"]'},
    "timeout-minutes": {"type": "number", "default": 15},
    "python-version": {"type": "string", "default": "3.14"},
}


class WorkflowFile:
    """A workflow file, parsed, whose step scripts run as the runner runs them."""

    # GitHub's command line for a `shell: bash` step, followed by the script's file.
    BASH = ("bash", "--noprofile", "--norc", "-eo", "pipefail")

    def __init__(self, path: Path):
        self._text = path.read_text(encoding="utf-8")
        self._workflow = yaml.safe_load(self._text)

    # --- Public properties ---

    @property
    def call(self) -> dict:
        """The ``on.workflow_call`` mapping. PyYAML reads the key ``on`` as ``True``."""
        return self._workflow[True]["workflow_call"]

    @property
    def document(self) -> dict:
        """The whole workflow."""
        return self._workflow

    @property
    def jobs(self) -> Dict[str, dict]:
        """The workflow's jobs, by ID."""
        return self._workflow["jobs"]

    @property
    def text(self) -> str:
        """The workflow file's text."""
        return self._text

    # --- Public methods ---

    def run(self, job: str, name: str, env: Mapping[str, str], directory: Path) -> subprocess.CompletedProcess:
        """
        Run a step's script as the runner does, with ``bash --noprofile --norc -eo pipefail <file>``.

        :param job: The job's ID.
        :param name: The step's name.
        :param env: The step's environment, besides ``HOME``; ``PATH`` defaults to the test's.
        :param directory: The script's working directory. The script file is written beside it.
        :return: The finished process, its output captured.
        """
        script = directory.parent / f"{directory.name}-step-{len(list(directory.parent.glob('*-step-*')))}.sh"
        script.write_text(self.step(job, name)["run"], encoding="utf-8")
        command = [*self.BASH, str(script)]
        environment = {"PATH": os.environ["PATH"], "HOME": str(directory), **env}
        return subprocess.run(command, cwd=directory, env=environment, capture_output=True, text=True, check=False)

    def step(self, job: str, name: str) -> dict:
        """
        A job's step, by its name.

        :param job: The job's ID.
        :param name: The step's name.
        :return: The step's mapping.
        :raises KeyError: If the job has no step of that name.
        """
        matches = [step for step in self.steps(job) if step.get("name") == name]
        if not matches:
            raise KeyError(f"{job}: {name}")
        return matches[0]

    def steps(self, job: str) -> List[dict]:
        """
        A job's steps, in order.

        :param job: The job's ID.
        :return: Its steps.
        """
        return self.jobs[job]["steps"]


class FakeCommand:
    """
    An executable that records each call (its program, arguments, environment and working directory) in a file shared
    by every copy of it, prints a chosen text, and exits with a chosen code.

    As ``python``, it also fakes ``python -m venv <directory>``: it creates the directory's ``bin/`` with copies of
    itself as ``python``, ``ih-plan`` and ``ih-github``.
    """

    def __init__(self, path: Path, record: Path, stdout: str = "", exit_code: int = 0):
        self._path = path
        self._record = record
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            f"#!{sys.executable}\n"
            "import json, os, shutil, sys\n"
            f"with open({str(record)!r}, 'a', encoding='utf-8') as record:\n"
            "    call = {'program': sys.argv[0], 'argv': sys.argv[1:], 'env': dict(os.environ), 'cwd': os.getcwd()}\n"
            "    record.write(json.dumps(call) + '\\n')\n"
            "if sys.argv[1:3] == ['-m', 'venv']:\n"
            "    bin_directory = os.path.join(sys.argv[3], 'bin')\n"
            "    os.makedirs(bin_directory)\n"
            "    for name in ('python', 'ih-plan', 'ih-github'):\n"
            "        shutil.copy(sys.argv[0], os.path.join(bin_directory, name))\n"
            "    sys.exit(0)\n"
            f"sys.stdout.write({stdout!r})\n"
            f"sys.exit({exit_code})\n",
            encoding="utf-8",
        )
        path.chmod(0o755)

    # --- Public properties ---

    @property
    def calls(self) -> List[dict]:
        """Every call of this command or of a copy of it, in order."""
        if not self._record.exists():
            return []
        return [json.loads(line) for line in self._record.read_text(encoding="utf-8").splitlines()]

    @property
    def directory(self) -> Path:
        """The directory the command is in."""
        return self._path.parent


class DriftFixture:
    """The drift self-tests' root configuration, tests/fixtures/terraform-root, and its environments."""

    @staticmethod
    def deployed(environment: str) -> str:
        """
        The input an environment's state holds, as terraform plan reads it.

        :param environment: The environment's directory name, under the fixture's environments/.
        :return: terraform_data.this's input in its terraform.tfstate.
        """
        state = json.loads((FIXTURE / "environments" / environment / "terraform.tfstate").read_text(encoding="utf-8"))
        (resource,) = state["resources"]
        return resource["instances"][0]["attributes"]["input"]["value"]

    @classmethod
    def in_sync(cls, environment: str) -> bool:
        """
        Whether an environment's state matches the configuration, so that its plan has no changes.

        :param environment: The environment's directory name, under the fixture's environments/.
        :return: True if its state holds the input main.tf configures.
        """
        configured = re.search(r'input\s*=\s*"([^"]+)"', (FIXTURE / "main.tf").read_text(encoding="utf-8")).group(1)
        return cls.deployed(environment) == configured


class GitRepository:
    """A git repository in a test's directory. git reads no system or global configuration: only the repository's."""

    def __init__(self, path: Path):
        self._path = path

    # --- Public properties ---

    @property
    def environment(self) -> Dict[str, str]:
        """git's environment, without the workstation's or the runner's configuration."""
        return {
            "PATH": os.environ["PATH"],
            "HOME": str(self._path.parent),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
        }

    @property
    def path(self) -> Path:
        """The repository's working tree."""
        return self._path

    # --- Public methods ---

    def commit(self, message: str) -> str:
        """
        Commit nothing, with a message.

        :param message: The commit's message.
        :return: The new HEAD's SHA.
        """
        author = ("-c", "user.name=Self Test", "-c", "user.email=self-test@example.com")
        self.git(*author, "commit", "--allow-empty", "--quiet", "--message", message)
        return self.git("rev-parse", "HEAD")

    def git(self, *args: str) -> str:
        """
        Run git in the repository.

        :param args: git's arguments.
        :return: What it printed, stripped.
        :raises subprocess.CalledProcessError: If git fails.
        """
        command = ["git", "-C", str(self._path), *args]
        return subprocess.run(command, env=self.environment, capture_output=True, text=True, check=True).stdout.strip()

    def make(self, directory: Path, *targets: str) -> subprocess.CompletedProcess:
        """
        Run make targets in a directory, with git acting on this repository (GIT_DIR) wherever they run it.

        :param directory: Where make runs.
        :param targets: The targets.
        :return: The finished process, its output captured.
        """
        environment = {**self.environment, "GIT_DIR": str(self._path / ".git")}
        command = ["make", "--no-print-directory", *targets]
        return subprocess.run(command, cwd=directory, env=environment, capture_output=True, text=True, check=False)


@pytest.fixture(name="workflow")
def fixture_workflow() -> WorkflowFile:
    """terraform-drift.yml."""
    return WorkflowFile(WORKFLOW)


@pytest.fixture(name="self_test")
def fixture_self_test() -> WorkflowFile:
    """self-test.yml."""
    return WorkflowFile(SELF_TEST)


@pytest.fixture(name="runner_temp")
def fixture_runner_temp(tmp_path: Path) -> Path:
    """A stand-in for the runner's RUNNER_TEMP."""
    path = tmp_path / "runner-temp"
    path.mkdir()
    return path


@pytest.fixture(name="workspace")
def fixture_workspace(tmp_path: Path) -> Path:
    """A stand-in for the caller's working directory."""
    path = tmp_path / "workspace"
    path.mkdir()
    return path


@pytest.fixture(name="repository")
def fixture_repository(tmp_path: Path) -> Path:
    """A stand-in for the caller's checkout, GITHUB_WORKSPACE, with an environment's directory in it."""
    path = tmp_path / "repository"
    (path / ENVIRONMENT).mkdir(parents=True)
    return path


@pytest.fixture(name="origin")
def fixture_origin(tmp_path: Path) -> GitRepository:
    """A repository whose main has one commit, the clone's origin."""
    origin = GitRepository(tmp_path / "origin")
    origin.path.mkdir()
    origin.git("init", "--quiet", "--initial-branch", "main")
    origin.commit("main")
    return origin


@pytest.fixture(name="clone")
def fixture_clone(origin: GitRepository) -> GitRepository:
    """A clone of origin, as a checkout leaves the caller's repository."""
    clone = GitRepository(origin.path.parent / "clone")
    origin.git("clone", "--quiet", str(origin.path), str(clone.path))
    return clone


def toolkit_command(runner_temp: Path, name: str, stdout: str = "", exit_code: int = 0) -> FakeCommand:
    """
    A fake command of the workflow's own infrahouse-toolkit, in its virtualenv under RUNNER_TEMP.

    :param runner_temp: RUNNER_TEMP.
    :param name: ``ih-plan`` or ``ih-github``.
    :param stdout: What it prints.
    :param exit_code: Its exit code.
    :return: The fake.
    """
    path = runner_temp / TOOLKIT_DIRECTORY / "bin" / name
    return FakeCommand(path, runner_temp.parent / f"{name}.calls", stdout, exit_code)


def decoy_path(tmp_path: Path) -> str:
    """
    A ``PATH`` whose ``ih-plan`` and ``ih-github`` are a caller's own, which fail: as when the caller's
    ``make bootstrap`` installs an older infrahouse-toolkit. The workflow must run its own.
    """
    for name in ("ih-plan", "ih-github"):
        FakeCommand(tmp_path / "caller-bin" / name, tmp_path / "decoy.calls", "", 99)
    return f"{tmp_path / 'caller-bin'}{os.pathsep}{os.environ['PATH']}"


def normalized(expression: str) -> str:
    """An expression with its whitespace collapsed, as GitHub reads it."""
    return " ".join(str(expression).split())


# --- The interface callers rely on ---


def test_inputs(workflow: WorkflowFile):
    """The inputs are the documented ones: their types, which are required, and the others' defaults."""
    inputs = {
        name: {key: value for key, value in spec.items() if key != "description"}
        for name, spec in workflow.call["inputs"].items()
    }
    assert inputs == EXPECTED_INPUTS
    for name, spec in workflow.call["inputs"].items():
        assert spec["description"].strip(), name


def test_drift_output(workflow: WorkflowFile):
    """The workflow's output drift is the drift check's, which is the has-changes step's."""
    assert workflow.call["outputs"]["drift"]["value"] == "${{ jobs.terraform-drift.outputs.drift }}"
    assert workflow.jobs[DRIFT_JOB]["outputs"] == {"drift": "${{ steps.drift.outputs.drift }}"}
    assert workflow.step(DRIFT_JOB, CHECK_DRIFT)["id"] == "drift"


def test_permissions(workflow: WorkflowFile):
    """The workflow's GITHUB_TOKEN reads the repository and asks for OIDC tokens, nothing more, in both jobs."""
    assert workflow.document["permissions"] == {"contents": "read", "id-token": "write"}
    for job in workflow.jobs.values():
        assert "permissions" not in job


def test_two_jobs(workflow: WorkflowFile):
    """The drift check, then the drift pull request."""
    assert list(workflow.jobs) == [DRIFT_JOB, PR_JOB]


def test_reads_no_secret(workflow: WorkflowFile):
    """The workflow declares no secret and reads none: the drift pull request's token is minted by the toolkit."""
    assert "secrets" not in workflow.call
    assert "secrets" not in workflow.text
    assert "tojson" not in workflow.text.lower()


def test_scripts_take_inputs_from_env(workflow: WorkflowFile):
    """No expression is pasted into a script: inputs and variables reach the scripts through ``env`` only."""
    for job in workflow.jobs:
        for step in workflow.steps(job):
            if "run" in step:
                assert "${{" not in step["run"], f"{job}: {step['name']}"


def test_concurrency_stays_in_the_caller(workflow: WorkflowFile):
    """The caller sets concurrency, so that it can share a group with its CI and CD."""
    assert "concurrency" not in workflow.document
    for job in workflow.jobs.values():
        assert "concurrency" not in job


# --- The drift check ---


def test_drift_check_runs_in_the_ci_environment(workflow: WorkflowFile):
    """The plan runs in the caller's CI environment, the one CI's role trusts, and in the caller's directory."""
    job = workflow.jobs[DRIFT_JOB]
    assert job["environment"] == "${{ inputs.ci-environment }}"
    assert job["defaults"]["run"] == {"shell": "bash", "working-directory": "${{ inputs.working-directory }}"}
    assert job["timeout-minutes"] == "${{ inputs.timeout-minutes }}"


def test_checkout_keeps_the_token_for_git(workflow: WorkflowFile):
    """
    The checkout keeps the job's GITHUB_TOKEN for git, as the callers' CI checkouts do: a caller's make plan may fetch
    from origin, as LoopProof production's does, and a private repository's fetch needs the token. The checkout has
    actions/checkout's defaults, persist-credentials true among them.
    """
    checkout = workflow.steps(DRIFT_JOB)[0]
    assert checkout["uses"].startswith("actions/checkout@")
    assert "with" not in checkout


def test_drift_check_writes_nothing(workflow: WorkflowFile):
    """The token the checkout keeps only reads (test_permissions), and no step pushes or calls ih-github."""
    scripts = " ".join(step.get("run", "") for step in workflow.steps(DRIFT_JOB))
    assert "ih-github" not in scripts
    assert "git " not in scripts


def test_drift_check_steps_in_order(workflow: WorkflowFile):
    """The plan's steps, in the order the caller's CI runs them, then the drift check."""
    names = [step["name"] for step in workflow.steps(DRIFT_JOB)]
    assert names == [
        "Checkout",
        "Configure AWS Credentials",
        READ_VERSION,
        "Setup Terraform",
        "Set up Python",
        INSTALL_TOOLKIT,
        JOB_VIRTUALENV,
        BOOTSTRAP,
        PLAN,
        CHECK_DRIFT,
    ]


def test_aws_credentials_from_inputs(workflow: WorkflowFile):
    """CI's role, assumed through OIDC; an empty role-arn skips the step."""
    step = workflow.step(DRIFT_JOB, "Configure AWS Credentials")
    assert step["if"] == "inputs.role-arn != ''"
    assert step["uses"].startswith("aws-actions/configure-aws-credentials@")
    assert step["with"] == {
        "role-to-assume": "${{ inputs.role-arn }}",
        "role-session-name": "${{ inputs.role-session-name }}",
        "aws-region": "${{ inputs.aws-region }}",
    }


def test_terraform_from_terraform_version(workflow: WorkflowFile):
    """Terraform is the version in .terraform-version, without setup-terraform's wrapper."""
    step = workflow.step(DRIFT_JOB, "Setup Terraform")
    assert step["uses"].startswith("hashicorp/setup-terraform@")
    assert step["with"] == {
        "terraform_version": "${{ steps.terraform-version.outputs.version }}",
        "terraform_wrapper": False,
    }
    assert workflow.step(DRIFT_JOB, READ_VERSION)["id"] == "terraform-version"


def test_reads_the_terraform_version(workflow: WorkflowFile, repository: Path, runner_temp: Path):
    """The working directory's .terraform-version becomes the step's output; the root has none."""
    (repository / ENVIRONMENT / ".terraform-version").write_text("1.16.4\n", encoding="utf-8")
    env = {"GITHUB_OUTPUT": str(runner_temp / "github-output"), "GITHUB_WORKSPACE": str(repository)}
    result = workflow.run(DRIFT_JOB, READ_VERSION, env, repository / ENVIRONMENT)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (runner_temp / "github-output").read_text(encoding="utf-8") == "version=1.16.4\n"


def test_reads_the_terraform_version_through_a_link(workflow: WorkflowFile, repository: Path, runner_temp: Path):
    """A service repository's environment may link .terraform-version to the repository's, as LoopProof's do."""
    (repository / ".terraform-version").write_text("1.17.3\n", encoding="utf-8")
    (repository / ENVIRONMENT / ".terraform-version").symlink_to("../../.terraform-version")
    env = {"GITHUB_OUTPUT": str(runner_temp / "github-output"), "GITHUB_WORKSPACE": str(repository)}
    result = workflow.run(DRIFT_JOB, READ_VERSION, env, repository / ENVIRONMENT)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (runner_temp / "github-output").read_text(encoding="utf-8") == "version=1.17.3\n"


def test_reads_the_repository_roots_terraform_version(workflow: WorkflowFile, repository: Path, runner_temp: Path):
    """
    Without .terraform-version in the working directory, the repository root's is read, as the service repositories'
    CI reads it: aws-service-infrahouse-app's environments have none.
    """
    (repository / ".terraform-version").write_text("1.17.3\n", encoding="utf-8")
    env = {"GITHUB_OUTPUT": str(runner_temp / "github-output"), "GITHUB_WORKSPACE": str(repository)}
    result = workflow.run(DRIFT_JOB, READ_VERSION, env, repository / ENVIRONMENT)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (runner_temp / "github-output").read_text(encoding="utf-8") == "version=1.17.3\n"


def test_the_working_directorys_terraform_version_wins(workflow: WorkflowFile, repository: Path, runner_temp: Path):
    """With a .terraform-version in both places, the working directory's is read, not the root's."""
    (repository / ".terraform-version").write_text("1.17.3\n", encoding="utf-8")
    (repository / ENVIRONMENT / ".terraform-version").write_text("1.16.4\n", encoding="utf-8")
    env = {"GITHUB_OUTPUT": str(runner_temp / "github-output"), "GITHUB_WORKSPACE": str(repository)}
    result = workflow.run(DRIFT_JOB, READ_VERSION, env, repository / ENVIRONMENT)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (runner_temp / "github-output").read_text(encoding="utf-8") == "version=1.16.4\n"


def test_a_broken_link_doesnt_fall_back_to_the_root(workflow: WorkflowFile, repository: Path, runner_temp: Path):
    """
    A .terraform-version link in the working directory that leads nowhere fails: the environment has its own, broken,
    and the root's may be another version.
    """
    (repository / ".terraform-version").write_text("1.17.3\n", encoding="utf-8")
    (repository / ENVIRONMENT / ".terraform-version").symlink_to("../../missing/.terraform-version")
    env = {"GITHUB_OUTPUT": str(runner_temp / "github-output"), "GITHUB_WORKSPACE": str(repository)}
    result = workflow.run(DRIFT_JOB, READ_VERSION, env, repository / ENVIRONMENT)
    assert result.returncode == 1
    assert result.stdout.startswith("::error::")
    assert f"{(repository / ENVIRONMENT).resolve()}/.terraform-version" in result.stdout
    assert not (runner_temp / "github-output").exists()


@pytest.mark.parametrize("place", ["working-directory", "root"])
@pytest.mark.parametrize("content", ["", "latest\n", "~> 1.16\n", "1.16\n", "1.16.4\n1.17.3\n", " 1.16.4 x\n"])
def test_refuses_a_terraform_version_that_isnt_exact(
    workflow: WorkflowFile, repository: Path, runner_temp: Path, content: str, place: str
):  # pylint: disable=too-many-arguments,too-many-positional-arguments
    """
    Anything but one exact version fails, wherever it was read, and the error names the file: setup-terraform would
    install the latest for an empty one.
    """
    directory = (repository / ENVIRONMENT).resolve() if place == "working-directory" else repository
    (directory / ".terraform-version").write_text(content, encoding="utf-8")
    env = {"GITHUB_OUTPUT": str(runner_temp / "github-output"), "GITHUB_WORKSPACE": str(repository)}
    result = workflow.run(DRIFT_JOB, READ_VERSION, env, repository / ENVIRONMENT)
    assert result.returncode == 1
    assert result.stdout.startswith(f"::error::{directory}/.terraform-version must hold one exact Terraform version")
    assert not (runner_temp / "github-output").exists()


def test_refuses_a_missing_terraform_version(workflow: WorkflowFile, repository: Path, runner_temp: Path):
    """Without .terraform-version in the working directory or at the root, the step fails, and names both paths."""
    env = {"GITHUB_OUTPUT": str(runner_temp / "github-output"), "GITHUB_WORKSPACE": str(repository)}
    result = workflow.run(DRIFT_JOB, READ_VERSION, env, repository / ENVIRONMENT)
    assert result.returncode == 1
    assert result.stdout.startswith("::error::")
    assert f"{(repository / ENVIRONMENT).resolve()}/.terraform-version" in result.stdout
    assert f"{repository}/.terraform-version" in result.stdout
    assert not (runner_temp / "github-output").exists()


def test_python_from_inputs(workflow: WorkflowFile):
    """Python is the workflow's own, the input's version, in both jobs."""
    for job in workflow.jobs:
        step = workflow.step(job, "Set up Python")
        assert step["uses"].startswith("actions/setup-python@")
        assert step["with"] == {"python-version": "${{ inputs.python-version }}"}


def test_job_virtualenv(workflow: WorkflowFile, workspace: Path, runner_temp: Path, tmp_path: Path):
    """The caller's make targets run in a virtualenv of the job's, under RUNNER_TEMP, first on the PATH."""
    python = FakeCommand(tmp_path / "bin" / "python", tmp_path / "python.calls")
    env = {
        "RUNNER_TEMP": str(runner_temp),
        "GITHUB_ENV": str(runner_temp / "github-env"),
        "GITHUB_PATH": str(runner_temp / "github-path"),
        "PATH": f"{python.directory}{os.pathsep}{os.environ['PATH']}",
    }
    result = workflow.run(DRIFT_JOB, JOB_VIRTUALENV, env, workspace)
    assert result.returncode == 0, result.stdout + result.stderr
    assert [call["argv"] for call in python.calls] == [["-m", "venv", f"{runner_temp}/venv"]]
    assert (runner_temp / "github-env").read_text(encoding="utf-8") == f"VIRTUAL_ENV={runner_temp}/venv\n"
    assert (runner_temp / "github-path").read_text(encoding="utf-8") == f"{runner_temp}/venv/bin\n"


def test_bootstrap_and_plan_are_the_callers_make_targets(workflow: WorkflowFile):
    """make bootstrap, then make plan, which must not wait for input."""
    assert workflow.step(DRIFT_JOB, BOOTSTRAP)["run"].strip() == "make bootstrap"
    assert workflow.step(DRIFT_JOB, PLAN)["env"] == {"TF_INPUT": "false"}


def test_plan_removes_a_stale_plan(workflow: WorkflowFile, workspace: Path, tmp_path: Path):
    """A tf.plan that an earlier job left on the reused runner is removed before make plan runs."""
    (workspace / "tf.plan").write_text("stale", encoding="utf-8")
    make = FakeCommand(tmp_path / "bin" / "make", tmp_path / "make.calls")
    env = {"TF_INPUT": "false", "PATH": f"{make.directory}{os.pathsep}{os.environ['PATH']}"}
    result = workflow.run(DRIFT_JOB, PLAN, env, workspace)
    assert result.returncode == 0, result.stdout + result.stderr
    assert [call["argv"] for call in make.calls] == [["plan"]]
    assert make.calls[0]["env"]["TF_INPUT"] == "false"
    assert not (workspace / "tf.plan").exists()


def test_failed_plan_fails_the_step(workflow: WorkflowFile, workspace: Path, tmp_path: Path):
    """A failing make plan fails the step, and the drift check doesn't run."""
    make = FakeCommand(tmp_path / "bin" / "make", tmp_path / "make.calls", exit_code=2)
    env = {"TF_INPUT": "false", "PATH": f"{make.directory}{os.pathsep}{os.environ['PATH']}"}
    assert workflow.run(DRIFT_JOB, PLAN, env, workspace).returncode == 2


@pytest.mark.parametrize("answer", ["true", "false"])
def test_drift_from_has_changes(workflow: WorkflowFile, workspace: Path, runner_temp: Path, answer: str):
    """drift is what the workflow's own ih-plan has-changes says about tf.plan, never a caller's ih-plan."""
    ih_plan = toolkit_command(runner_temp, "ih-plan", f"{answer}\n")
    env = {
        "RUNNER_TEMP": str(runner_temp),
        "GITHUB_OUTPUT": str(runner_temp / "github-output"),
        "PATH": decoy_path(runner_temp.parent),
    }
    result = workflow.run(DRIFT_JOB, CHECK_DRIFT, env, workspace)
    assert result.returncode == 0, result.stdout + result.stderr
    assert [call["argv"] for call in ih_plan.calls] == [["has-changes", "tf.plan"]]
    assert ih_plan.calls[0]["cwd"] == str(workspace)
    assert (runner_temp / "github-output").read_text(encoding="utf-8") == f"drift={answer}\n"
    assert not (runner_temp.parent / "decoy.calls").exists()


def test_failed_has_changes_fails_the_step(workflow: WorkflowFile, workspace: Path, runner_temp: Path):
    """When ih-plan has-changes fails, the step fails and sets no drift: config-drift-pr then doesn't run."""
    toolkit_command(runner_temp, "ih-plan", "", 1)
    env = {"RUNNER_TEMP": str(runner_temp), "GITHUB_OUTPUT": str(runner_temp / "github-output")}
    result = workflow.run(DRIFT_JOB, CHECK_DRIFT, env, workspace)
    assert result.returncode == 1
    assert not (runner_temp / "github-output").exists()


# --- infrahouse-toolkit, the workflow's own ---


def test_toolkit_version_is_exact(workflow: WorkflowFile):
    """Both commands come from infrahouse-toolkit at exactly this version, whatever the caller installs."""
    assert workflow.document["env"] == {"INFRAHOUSE_TOOLKIT_VERSION": TOOLKIT_VERSION}


def test_both_jobs_install_the_toolkit_the_same_way(workflow: WorkflowFile):
    """The drift check and the drift pull request install the toolkit with the same step."""
    assert workflow.step(DRIFT_JOB, INSTALL_TOOLKIT) == workflow.step(PR_JOB, INSTALL_TOOLKIT)


def test_installs_the_toolkit_in_its_own_virtualenv(
    workflow: WorkflowFile, workspace: Path, runner_temp: Path, tmp_path: Path
):
    """The toolkit goes in a virtualenv of its own, from wheels only, at the exact version, and says its version."""
    python = FakeCommand(tmp_path / "bin" / "python", tmp_path / "python.calls")
    env = {
        "RUNNER_TEMP": str(runner_temp),
        "INFRAHOUSE_TOOLKIT_VERSION": TOOLKIT_VERSION,
        "PATH": f"{python.directory}{os.pathsep}{os.environ['PATH']}",
    }
    result = workflow.run(DRIFT_JOB, INSTALL_TOOLKIT, env, workspace)
    assert result.returncode == 0, result.stdout + result.stderr
    toolkit_bin = f"{runner_temp}/{TOOLKIT_DIRECTORY}/bin"
    assert [(call["program"], call["argv"]) for call in python.calls] == [
        (str(python.directory / "python"), ["-m", "venv", f"{runner_temp}/{TOOLKIT_DIRECTORY}"]),
        (
            f"{toolkit_bin}/python",
            [
                "-I",
                "-m",
                "pip",
                "install",
                "--quiet",
                "--disable-pip-version-check",
                "--no-input",
                "--only-binary",
                ":all:",
                f"infrahouse-toolkit=={TOOLKIT_VERSION}",
            ],
        ),
        (f"{toolkit_bin}/ih-plan", ["--version"]),
    ]


def test_failed_install_fails_the_step(workflow: WorkflowFile, workspace: Path, runner_temp: Path, tmp_path: Path):
    """If the toolkit can't be installed, the step fails."""
    FakeCommand(tmp_path / "bin" / "python", tmp_path / "python.calls", exit_code=1)
    env = {
        "RUNNER_TEMP": str(runner_temp),
        "INFRAHOUSE_TOOLKIT_VERSION": TOOLKIT_VERSION,
        "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}",
    }
    assert workflow.run(DRIFT_JOB, INSTALL_TOOLKIT, env, workspace).returncode == 1


# --- The drift pull request ---


def test_config_drift_pr_runs_only_on_main_with_drift(workflow: WorkflowFile):
    """Only a run of main whose plan has changes opens or updates the drift pull request."""
    job = workflow.jobs[PR_JOB]
    assert job["needs"] == DRIFT_JOB
    assert normalized(job["if"]) == ("github.ref == 'refs/heads/main' && needs.terraform-drift.outputs.drift == 'true'")


def test_only_config_drift_pr_names_config_drift(workflow: WorkflowFile):
    """config-drift-pr is in the caller's config-drift environment, and no other job names it."""
    assert workflow.jobs[PR_JOB]["environment"] == "config-drift"
    assert [job_id for job_id, job in workflow.jobs.items() if "config-drift" == job.get("environment")] == [PR_JOB]
    assert "config-drift" not in workflow.jobs[DRIFT_JOB]["environment"]


def test_config_drift_pr_runs_no_caller_code(workflow: WorkflowFile):
    """The job whose role may sign as the App checks nothing out and runs no make target: only the toolkit."""
    for step in workflow.steps(PR_JOB):
        assert not step.get("uses", "").startswith("actions/checkout@"), step["name"]
        assert "make" not in step.get("run", "").split(), step["name"]


def test_config_drift_pr_steps_in_order(workflow: WorkflowFile):
    """Its variables first, then the toolkit, the role, and the command."""
    names = [step["name"] for step in workflow.steps(PR_JOB)]
    assert names == [CHECK_VARIABLES, "Set up Python", INSTALL_TOOLKIT, ASSUME_ROLE, EXPLAIN_ROLE, OPEN_PR]


def test_config_drift_pr_assumes_the_environments_role(workflow: WorkflowFile):
    """The role is the config-drift environment's CONFIG_DRIFT_ROLE_ARN, which trusts that environment only."""
    step = workflow.step(PR_JOB, ASSUME_ROLE)
    assert step["id"] == "aws"
    assert step["uses"].startswith("aws-actions/configure-aws-credentials@")
    assert step["with"] == {
        "role-to-assume": "${{ vars.CONFIG_DRIFT_ROLE_ARN }}",
        "role-session-name": "config-drift-${{ inputs.env }}",
        "aws-region": "${{ inputs.aws-region }}",
    }
    assert normalized(workflow.step(PR_JOB, EXPLAIN_ROLE)["if"]) == "failure() && steps.aws.outcome == 'failure'"


@pytest.mark.parametrize(
    "role_arn, alias_arn",
    [
        ("", "arn:aws:kms:us-west-1:000000000000:alias/github-app-infrahouse-config-drift"),
        ("arn:aws:iam::000000000000:role/ih-tf-config-drift-example", ""),
        ("", ""),
    ],
)
def test_refuses_missing_variables(
    workflow: WorkflowFile, workspace: Path, role_arn: str, alias_arn: str
):  # pylint: disable=too-many-arguments,too-many-positional-arguments
    """Without either variable of the config-drift environment, the job stops before it assumes anything."""
    step = workflow.step(PR_JOB, CHECK_VARIABLES)
    assert step["env"] == {
        "CONFIG_DRIFT_ROLE_ARN": "${{ vars.CONFIG_DRIFT_ROLE_ARN }}",
        "CONFIG_DRIFT_KMS_ALIAS_ARN": "${{ vars.CONFIG_DRIFT_KMS_ALIAS_ARN }}",
    }
    env = {
        "CONFIG_DRIFT_ROLE_ARN": role_arn,
        "CONFIG_DRIFT_KMS_ALIAS_ARN": alias_arn,
        "GITHUB_REPOSITORY": "infrahouse/example",
    }
    result = workflow.run(PR_JOB, CHECK_VARIABLES, env, workspace)
    assert result.returncode == 1
    assert "::error::" in result.stdout
    assert "infrahouse/example" in result.stdout


def test_accepts_both_variables(workflow: WorkflowFile, workspace: Path):
    """With both variables set, the check passes."""
    env = {
        "CONFIG_DRIFT_ROLE_ARN": "arn:aws:iam::000000000000:role/ih-tf-config-drift-example",
        "CONFIG_DRIFT_KMS_ALIAS_ARN": "arn:aws:kms:us-west-1:000000000000:alias/github-app-infrahouse-config-drift",
        "GITHUB_REPOSITORY": "infrahouse/example",
    }
    result = workflow.run(PR_JOB, CHECK_VARIABLES, env, workspace)
    assert result.returncode == 0, result.stdout + result.stderr


def test_explains_a_refused_role(workflow: WorkflowFile, workspace: Path):
    """A refused role fails with what it trusts."""
    env = {
        "CONFIG_DRIFT_ROLE_ARN": "arn:aws:iam::000000000000:role/ih-tf-config-drift-example",
        "GITHUB_REPOSITORY": "infrahouse/example",
    }
    assert workflow.step(PR_JOB, EXPLAIN_ROLE)["env"] == {"CONFIG_DRIFT_ROLE_ARN": "${{ vars.CONFIG_DRIFT_ROLE_ARN }}"}
    result = workflow.run(PR_JOB, EXPLAIN_ROLE, env, workspace)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.startswith(
        "::error::Couldn't assume arn:aws:iam::000000000000:role/ih-tf-config-drift-example"
    )
    assert "config-drift environment" in result.stdout


def test_opens_the_drift_pull_request(workflow: WorkflowFile, workspace: Path, runner_temp: Path):
    """The workflow's own ih-github config-drift-pr, with the environment's branch and name, as the App."""
    job = workflow.jobs[PR_JOB]
    assert job["env"] == {"CONFIG_DRIFT_APP_ID": APP_ID}
    step = workflow.step(PR_JOB, OPEN_PR)
    assert step["env"] == {
        "CONFIG_DRIFT_KMS_ALIAS_ARN": "${{ vars.CONFIG_DRIFT_KMS_ALIAS_ARN }}",
        "DRIFT_ENV": "${{ inputs.env }}",
    }

    ih_github = toolkit_command(runner_temp, "ih-github", "Opened https://github.com/infrahouse/example/pull/7\n")
    env = {
        "RUNNER_TEMP": str(runner_temp),
        "GITHUB_STEP_SUMMARY": str(runner_temp / "step-summary"),
        "CONFIG_DRIFT_APP_ID": APP_ID,
        "CONFIG_DRIFT_KMS_ALIAS_ARN": "arn:aws:kms:us-west-1:000000000000:alias/github-app-infrahouse-config-drift",
        "DRIFT_ENV": "production",
        "PATH": decoy_path(runner_temp.parent),
    }
    result = workflow.run(PR_JOB, OPEN_PR, env, workspace)
    assert result.returncode == 0, result.stdout + result.stderr
    assert [call["argv"] for call in ih_github.calls] == [
        ["config-drift-pr", "--branch", "config-drift/production", "--environment", "production"]
    ]
    assert ih_github.calls[0]["env"]["CONFIG_DRIFT_APP_ID"] == APP_ID
    assert ih_github.calls[0]["env"]["CONFIG_DRIFT_KMS_ALIAS_ARN"] == env["CONFIG_DRIFT_KMS_ALIAS_ARN"]
    assert result.stdout == "Opened https://github.com/infrahouse/example/pull/7\n"
    assert (runner_temp / "step-summary").read_text(encoding="utf-8") == result.stdout
    assert not (runner_temp.parent / "decoy.calls").exists()


def test_failed_pull_request_fails_the_step(workflow: WorkflowFile, workspace: Path, runner_temp: Path):
    """A failing ih-github config-drift-pr fails the step, although its output goes through tee."""
    toolkit_command(runner_temp, "ih-github", "", 1)
    env = {
        "RUNNER_TEMP": str(runner_temp),
        "GITHUB_STEP_SUMMARY": str(runner_temp / "step-summary"),
        "DRIFT_ENV": "production",
    }
    assert workflow.run(PR_JOB, OPEN_PR, env, workspace).returncode == 1


# --- The self-tests ---


def drift_self_tests(self_test: WorkflowFile) -> Dict[str, dict]:
    """The self-test jobs that call the drift workflow, by ID."""
    return {
        job_id: job for job_id, job in self_test.jobs.items() if job.get("uses", "").endswith("/terraform-drift.yml")
    }


def test_self_tests_call_the_drift_workflow_by_local_path(self_test: WorkflowFile):
    """By local path, without a role, a CI environment or a secret, each against one of the fixture's environments."""
    jobs = drift_self_tests(self_test)
    assert {job_id: job["with"]["working-directory"] for job_id, job in jobs.items()} == {
        job_id: f"{FIXTURE.relative_to(ROOT)}/environments/{environment}"
        for job_id, environment in DRIFT_SELF_TESTS.items()
    }
    for job_id, job in jobs.items():
        assert job["uses"] == "./.github/workflows/terraform-drift.yml", job_id
        assert "secrets" not in job, job_id
        assert job["permissions"] == {"contents": "read", "id-token": "write"}, job_id
        assert job["with"]["role-arn"] == "", job_id
        assert job["with"]["ci-environment"] == "", job_id


def test_self_tests_never_reach_config_drift_pr(self_test: WorkflowFile):
    """
    config-drift-pr runs on main with drift, and would create an unprotected config-drift environment here. The
    fixture with changes never runs on main; every self-test that does plans an environment in sync with its state,
    where only drift keeps config-drift-pr from running.
    """
    jobs = drift_self_tests(self_test)
    assert normalized(jobs["drift-with-changes"]["if"]) == "github.ref != 'refs/heads/main'"
    for job_id, job in jobs.items():
        if "if" in job:
            assert normalized(job["if"]) == "github.ref != 'refs/heads/main'", job_id
        else:
            assert DriftFixture.in_sync(DRIFT_SELF_TESTS[job_id]), job_id
    for job_id, job in self_test.jobs.items():
        assert "environment" not in job, job_id
        assert job.get("with", {}).get("environment", "") == "", job_id


@pytest.mark.parametrize(
    "check, caller, expected",
    [
        ("drift-without-changes-output", "drift-without-changes", "false"),
        ("drift-with-changes-output", "drift-with-changes", "true"),
    ],
)
def test_self_tests_check_the_drift_output(self_test: WorkflowFile, check: str, caller: str, expected: str):
    """Each drift self-test is followed by a job that checks the workflow's drift output."""
    job = self_test.jobs[check]
    assert job["needs"] == caller
    assert job["steps"][0]["env"] == {"DRIFT": f"${{{{ needs.{caller}.outputs.drift }}}}", "EXPECTED": expected}


@pytest.mark.parametrize(
    "drift, expected, exit_code",
    [("true", "true", 0), ("false", "false", 0), ("false", "true", 1), ("true", "false", 1), ("", "false", 1)],
)
def test_drift_output_check(self_test: WorkflowFile, workspace: Path, drift: str, expected: str, exit_code: int):
    """The check passes on the expected drift only; an empty output fails it."""
    step = self_test.jobs["drift-with-changes-output"]["steps"][0]
    assert step["run"] == self_test.jobs["drift-without-changes-output"]["steps"][0]["run"]
    result = self_test.run("drift-with-changes-output", step["name"], {"DRIFT": drift, "EXPECTED": expected}, workspace)
    assert result.returncode == exit_code, result.stdout + result.stderr


# --- The fixture ---


@pytest.mark.parametrize(
    "environment, expected", [("in-sync", True), ("drifted", False), ("fetches-main", True), ("version-at-root", True)]
)
def test_fixture_state(environment: str, expected: bool):
    """The environments share the configuration. drifted's state was changed by hand; the others' match it."""
    assert os.readlink(FIXTURE / "environments" / environment / "main.tf") == "../../main.tf"
    assert DriftFixture.in_sync(environment) is expected


def test_fixture_terraform_version():
    """
    The repository root's .terraform-version holds the one exact version. The fixture's links to it, and every
    environment but version-at-root links to the fixture's. version-at-root has none: the drift check reads the root's.
    """
    assert re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+\n", (ROOT / ".terraform-version").read_text(encoding="utf-8"))
    assert os.readlink(FIXTURE / ".terraform-version") == "../../../.terraform-version"
    for environment in set(DRIFT_SELF_TESTS.values()) - {"version-at-root"}:
        assert os.readlink(FIXTURE / "environments" / environment / ".terraform-version") == "../../.terraform-version"
    version_at_root = FIXTURE / "environments" / "version-at-root" / ".terraform-version"
    assert not version_at_root.exists() and not version_at_root.is_symlink()


def test_fixture_plan_fetches_main_first():
    """fetches-main's make plan checks git's token and fetches main from origin before it plans."""
    result = subprocess.run(
        ["make", "--no-print-directory", "-n", "plan"], cwd=FETCHES_MAIN, capture_output=True, text=True, check=True
    )
    commands = result.stdout
    fetch = commands.index("git fetch --no-tags origin +refs/heads/main:refs/remotes/origin/main")
    assert commands.index("git config --get-regexp") < fetch < commands.index("terraform plan")


def test_fixture_fetch_main_needs_the_checkouts_token(origin: GitRepository, clone: GitRepository):
    """
    Without the token that actions/checkout keeps for git, fetch-main fails before it fetches: this repository is
    public, so the fetch alone would pass here where a private caller's fails.
    """
    newer = origin.commit("Newer main")
    result = clone.make(FETCHES_MAIN, "fetch-main")
    assert result.returncode != 0, result.stdout + result.stderr
    assert "no token from the checkout" in result.stderr
    assert clone.git("rev-parse", "refs/remotes/origin/main") != newer


def test_fixture_fetch_main_fetches_with_the_checkouts_token(origin: GitRepository, clone: GitRepository):
    """With the token's extraheader in the clone's config, as actions/checkout leaves it, fetch-main fetches main."""
    clone.git("config", "http.https://github.com/.extraheader", "AUTHORIZATION: basic c2VsZi10ZXN0OmZha2U=")
    newer = origin.commit("Newer main")
    result = clone.make(FETCHES_MAIN, "fetch-main")
    assert result.returncode == 0, result.stdout + result.stderr
    assert clone.git("rev-parse", "refs/remotes/origin/main") == newer


def test_fixture_decoy_ih_plan_fails(tmp_path: Path):
    """The fixture's ih-plan, which its make bootstrap puts first on the PATH, fails if the workflow runs it."""
    result = subprocess.run(
        [str(FIXTURE / "bin" / "ih-plan"), "has-changes", "tf.plan"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "the caller's ih-plan" in result.stderr
