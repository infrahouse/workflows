"""
Tests of .github/workflows/terraform-module-ci.yml: which steps get which secrets, and the Google credential steps.

The scripts of the Google steps and of the test step are taken from the workflow file and run with GitHub's bash
command line, as the runner runs them, with the values GitHub would substitute for their ``env`` expressions. The live
self-tests (``module-ci`` and ``module-ci-google`` in self-test.yml) run the workflow itself; these tests cover what a
green run can't show: invalid inputs, a stale directory, and the removal after a failed test step.
"""

import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Mapping

import pytest
import yaml

WORKFLOW = Path(__file__).parent.parent / ".github" / "workflows" / "terraform-module-ci.yml"
CONFIGURE = "Configure Google Cloud credentials"
TESTS = "Terraform Tests"
REMOVE = "Remove Google Cloud credentials"

PROVIDER = "projects/145076599640/locations/global/workloadIdentityPools/github/providers/github-oidc"
SERVICE_ACCOUNT = "openvpn-tester@openvpn-427715.iam.gserviceaccount.com"
PROJECT = "openvpn-427715"
REQUEST_URL = "https://pipelines.example.invalid/00000000/idtoken?api-version=2.0"
REQUEST_TOKEN = "not-a-real-request-token"
# What google-github-actions/auth v2.1.13 writes for the same inputs (src/client/workload_identity_federation.ts).
EXPECTED_CONFIGURATION = {
    "type": "external_account",
    "audience": f"//iam.googleapis.com/{PROVIDER}",
    "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",
    "token_url": "https://sts.googleapis.com/v1/token",
    "credential_source": {
        "url": (
            "https://pipelines.example.invalid/00000000/idtoken?api-version=2.0&audience="
            "https%3A%2F%2Fiam.googleapis.com%2Fprojects%2F145076599640%2Flocations%2Fglobal"
            "%2FworkloadIdentityPools%2Fgithub%2Fproviders%2Fgithub-oidc"
        ),
        "headers": {"Authorization": f"Bearer {REQUEST_TOKEN}"},
        "format": {"type": "json", "subject_token_field_name": "value"},
    },
    "service_account_impersonation_url": (
        "https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/" f"{SERVICE_ACCOUNT}:generateAccessToken"
    ),
}
EXPRESSION = re.compile(r"\$\{\{.*?\}\}", re.DOTALL)
SECRET_EXPRESSION = re.compile(r"\$\{\{ secrets\.(\w+) \}\}")


class ModuleCiWorkflow:
    """terraform-module-ci.yml, parsed, whose step scripts run as the runner runs them."""

    def __init__(self, path: Path = WORKFLOW):
        self._text = path.read_text(encoding="utf-8")
        self._workflow = yaml.safe_load(self._text)

    # --- Public properties ---

    @property
    def call(self) -> dict:
        """The ``on.workflow_call`` mapping. PyYAML reads the key ``on`` as ``True``."""
        return self._workflow[True]["workflow_call"]

    @property
    def job(self) -> dict:
        """The workflow's one job."""
        return self._workflow["jobs"]["terraform"]

    @property
    def permissions(self) -> dict:
        """The workflow's permissions."""
        return self._workflow["permissions"]

    @property
    def steps(self) -> List[dict]:
        """The job's steps, in order."""
        return self.job["steps"]

    @property
    def text(self) -> str:
        """The workflow file's text."""
        return self._text

    # --- Public methods ---

    def run(self, name: str, env: Mapping[str, str], directory: Path) -> subprocess.CompletedProcess:
        """
        Run a step's script as the runner does, with ``bash --noprofile --norc -eo pipefail <file>``.

        :param name: The step's name.
        :param env: The step's environment, besides ``PATH`` and ``HOME``.
        :param directory: Where to write the script file, and the script's working directory.
        :return: The finished process, its output captured.
        """
        script = directory / f"step-{len(list(directory.glob('step-*')))}.sh"
        script.write_text(self.step(name)["run"], encoding="utf-8")
        environment = {"PATH": os.environ["PATH"], "HOME": str(directory), **env}
        return subprocess.run(
            ["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)],
            cwd=directory,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

    def step(self, name: str) -> dict:
        """
        The step named ``name``.

        :param name: The step's name.
        :return: The step's mapping.
        :raises KeyError: If no step has that name.
        """
        for step in self.steps:
            if step.get("name") == name:
                return step
        raise KeyError(name)


class FakeMake:
    """A ``make`` on the ``PATH`` that records its arguments and environment, and exits with a chosen code."""

    def __init__(self, directory: Path, exit_code: int = 0):
        self._bin = directory / "fake-make-bin"
        self._record = directory / "make.json"
        self._bin.mkdir()
        make = self._bin / "make"
        make.write_text(
            f"#!{sys.executable}\n"
            "import json, os, sys\n"
            f"json.dump({{'argv': sys.argv[1:], 'env': dict(os.environ)}}, open({str(self._record)!r}, 'w'))\n"
            f"sys.exit({exit_code})\n",
            encoding="utf-8",
        )
        make.chmod(0o755)

    # --- Public properties ---

    @property
    def argv(self) -> List[str]:
        """The arguments make was called with."""
        return self._recorded["argv"]

    @property
    def env(self) -> Dict[str, str]:
        """The environment make was called with."""
        return self._recorded["env"]

    @property
    def path(self) -> str:
        """A ``PATH`` with this make first."""
        return f"{self._bin}{os.pathsep}{os.environ['PATH']}"

    # --- Private properties ---

    @property
    def _recorded(self) -> dict:
        return json.loads(self._record.read_text(encoding="utf-8"))


@pytest.fixture(name="workflow")
def fixture_workflow() -> ModuleCiWorkflow:
    """terraform-module-ci.yml."""
    return ModuleCiWorkflow()


@pytest.fixture(name="runner_temp")
def fixture_runner_temp(tmp_path: Path) -> Path:
    """A stand-in for the runner's RUNNER_TEMP."""
    path = tmp_path / "runner-temp"
    path.mkdir()
    return path


def configure_env(runner_temp: Path, **overrides: str) -> Dict[str, str]:
    """The environment of the Configure step, with valid inputs unless overridden."""
    env = {
        "RUNNER_TEMP": str(runner_temp),
        "GITHUB_OUTPUT": str(runner_temp / "github-output"),
        "ACTIONS_ID_TOKEN_REQUEST_URL": REQUEST_URL,
        "ACTIONS_ID_TOKEN_REQUEST_TOKEN": REQUEST_TOKEN,
        "WORKLOAD_IDENTITY_PROVIDER": PROVIDER,
        "SERVICE_ACCOUNT": SERVICE_ACCOUNT,
        "PROJECT": PROJECT,
    }
    env.update(overrides)
    return {name: value for name, value in env.items() if value is not None}


def terraform_tests_env(**overrides: str) -> Dict[str, str]:
    """The environment of the test step, as GitHub fills its ``env`` for a caller without secrets."""
    env = {
        "GITHUB_TOKEN": "",
        "CI_TEST_TOKEN": "",
        "OPENVPN_CLIENT_SECRET": "",
        "TARGETS": "test",
        "GCP_CREDENTIALS_FILE": "",
        "GCP_PROJECT_ID": "",
    }
    env.update(overrides)
    return env


# --- The secrets ---


def test_declares_each_secret_optional(workflow: ModuleCiWorkflow):
    """The secrets are an explicit list of three, none required."""
    declared = {name: spec["required"] for name, spec in workflow.call["secrets"].items()}
    assert declared == {"GH_TOKEN": False, "CI_TEST_TOKEN": False, "OPENVPN_CLIENT_SECRET": False}


def test_secrets_reach_only_their_steps(workflow: ModuleCiWorkflow):
    """GH_TOKEN reaches the three make steps; the test secrets the test step only, each by its own name."""
    reached = {}
    for step in workflow.steps:
        for variable, value in step.get("env", {}).items():
            match = SECRET_EXPRESSION.fullmatch(str(value))
            if match:
                reached.setdefault(step["name"], {})[variable] = match.group(1)
    assert reached == {
        "Setup Python Environment": {"GITHUB_TOKEN": "GH_TOKEN"},
        "Code Style Check": {"GITHUB_TOKEN": "GH_TOKEN"},
        TESTS: {
            "GITHUB_TOKEN": "GH_TOKEN",
            "CI_TEST_TOKEN": "CI_TEST_TOKEN",
            "OPENVPN_CLIENT_SECRET": "OPENVPN_CLIENT_SECRET",
        },
    }


def test_no_other_use_of_secrets(workflow: ModuleCiWorkflow):
    """Every expression that names ``secrets`` is one of the five env mappings: no pass-through, no toJSON."""
    uses = [expression for expression in EXPRESSION.findall(workflow.text) if "secrets" in expression]
    assert len(uses) == 5
    assert all(SECRET_EXPRESSION.fullmatch(expression) for expression in uses), uses
    assert "tojson" not in workflow.text.lower()
    assert "env" not in workflow.job


def test_permissions_unchanged(workflow: ModuleCiWorkflow):
    """The workflow asks for the same permissions as v1.0.0, and its job for none of its own."""
    assert workflow.permissions == {"id-token": "write", "contents": "read"}
    assert "permissions" not in workflow.job


# --- The Google steps, as declared ---


@pytest.mark.parametrize("name", ["gcp-workload-identity-provider", "gcp-service-account", "gcp-project"])
def test_google_inputs_default_to_empty(workflow: ModuleCiWorkflow, name: str):
    """Each Google input is an optional string, empty by default."""
    spec = workflow.call["inputs"][name]
    assert spec["type"] == "string"
    assert spec["default"] == ""
    assert not spec.get("required", False)


def test_google_steps_frame_the_test_step(workflow: ModuleCiWorkflow):
    """The credentials are written after the lint step, just before the tests, and removed by the last step."""
    names = [step["name"] for step in workflow.steps]
    assert names[-4:] == ["Code Style Check", CONFIGURE, TESTS, REMOVE]


def test_removal_runs_always_when_configuration_ran(workflow: ModuleCiWorkflow):
    """The removal runs whatever happened before it, whenever the Configure step could have run."""
    configure_condition = " ".join(workflow.step(CONFIGURE)["if"].split())
    remove_condition = " ".join(workflow.step(REMOVE)["if"].split())
    assert remove_condition == f"always() && ({configure_condition})"


@pytest.mark.parametrize("name", [CONFIGURE, TESTS, REMOVE])
def test_scripts_take_inputs_from_env(workflow: ModuleCiWorkflow, name: str):
    """No expression is pasted into these scripts: inputs reach them through ``env`` only."""
    assert "${{" not in workflow.step(name)["run"]


# --- Writing the credential configuration ---


def test_writes_the_credential_configuration(workflow: ModuleCiWorkflow, runner_temp: Path):
    """The Configure step writes google-github-actions/auth's configuration, 0600 in a 0700 directory."""
    result = workflow.run(CONFIGURE, configure_env(runner_temp), runner_temp)
    assert result.returncode == 0, result.stdout + result.stderr

    directory = runner_temp / "terraform-module-ci-google"
    credentials = directory / "credentials.json"
    assert (runner_temp / "github-output").read_text(encoding="utf-8") == f"file={credentials}\n"
    assert json.loads(credentials.read_text(encoding="utf-8")) == EXPECTED_CONFIGURATION
    assert stat.S_ISREG(credentials.lstat().st_mode)
    assert stat.S_IMODE(credentials.lstat().st_mode) == 0o600
    assert stat.S_IMODE(directory.lstat().st_mode) == 0o700
    assert [path.name for path in directory.iterdir()] == ["credentials.json"]
    assert REQUEST_TOKEN not in result.stdout + result.stderr


def test_replaces_an_audience_in_the_request_url(workflow: ModuleCiWorkflow, runner_temp: Path):
    """The OIDC token's audience is always the provider's default audience."""
    env = configure_env(runner_temp, ACTIONS_ID_TOKEN_REQUEST_URL=f"{REQUEST_URL}&audience=sts.amazonaws.com")
    assert workflow.run(CONFIGURE, env, runner_temp).returncode == 0
    credentials = runner_temp / "terraform-module-ci-google" / "credentials.json"
    configuration = json.loads(credentials.read_text(encoding="utf-8"))
    assert configuration["credential_source"]["url"] == EXPECTED_CONFIGURATION["credential_source"]["url"]


def test_replaces_a_stale_directory(workflow: ModuleCiWorkflow, runner_temp: Path):
    """A directory left by an earlier job is replaced, not reused."""
    stale = runner_temp / "terraform-module-ci-google"
    stale.mkdir(mode=0o755)
    (stale / "credentials.json").write_text("stale", encoding="utf-8")
    (stale / "other").write_text("stale", encoding="utf-8")

    assert workflow.run(CONFIGURE, configure_env(runner_temp), runner_temp).returncode == 0
    assert stat.S_IMODE(stale.lstat().st_mode) == 0o700
    assert [path.name for path in stale.iterdir()] == ["credentials.json"]
    assert json.loads((stale / "credentials.json").read_text(encoding="utf-8")) == EXPECTED_CONFIGURATION


def test_replaces_a_link_in_its_place(workflow: ModuleCiWorkflow, runner_temp: Path, tmp_path: Path):
    """A symbolic link where the directory should be is replaced by a new directory; nothing is written through it."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (runner_temp / "terraform-module-ci-google").symlink_to(elsewhere)

    assert workflow.run(CONFIGURE, configure_env(runner_temp), runner_temp).returncode == 0
    directory = runner_temp / "terraform-module-ci-google"
    assert not directory.is_symlink()
    assert stat.S_IMODE(directory.lstat().st_mode) == 0o700
    assert not list(elsewhere.iterdir())


@pytest.mark.parametrize(
    "overrides, error",
    [
        ({"WORKLOAD_IDENTITY_PROVIDER": "github-oidc"}, "gcp-workload-identity-provider must be"),
        ({"WORKLOAD_IDENTITY_PROVIDER": f"//iam.googleapis.com/{PROVIDER}"}, "gcp-workload-identity-provider must be"),
        ({"WORKLOAD_IDENTITY_PROVIDER": f"{PROVIDER}/extra"}, "gcp-workload-identity-provider must be"),
        ({"WORKLOAD_IDENTITY_PROVIDER": ""}, "gcp-workload-identity-provider must be"),
        ({"SERVICE_ACCOUNT": ""}, "gcp-service-account must be"),
        ({"SERVICE_ACCOUNT": "openvpn-tester"}, "gcp-service-account must be"),
        ({"SERVICE_ACCOUNT": "openvpn-tester@example.com"}, "gcp-service-account must be"),
        ({"PROJECT": ""}, "gcp-project must be"),
        ({"PROJECT": "OpenVPN"}, "gcp-project must be"),
        ({"ACTIONS_ID_TOKEN_REQUEST_URL": None}, "No OIDC token request URL"),
        ({"ACTIONS_ID_TOKEN_REQUEST_TOKEN": None}, "No OIDC token request URL"),
    ],
)
def test_refuses_invalid_inputs(workflow: ModuleCiWorkflow, runner_temp: Path, overrides: dict, error: str):
    """Invalid or missing inputs fail the step with an error annotation, before anything is written."""
    result = workflow.run(CONFIGURE, configure_env(runner_temp, **overrides), runner_temp)
    assert result.returncode == 1
    assert f"::error::{error}" in result.stdout.replace("\n", " ")
    assert not (runner_temp / "terraform-module-ci-google").exists()
    assert not (runner_temp / "github-output").exists()


def test_service_account_without_provider_fails(workflow: ModuleCiWorkflow, runner_temp: Path):
    """A service account and project without a provider fail, instead of silently running without Google."""
    result = workflow.run(CONFIGURE, configure_env(runner_temp, WORKLOAD_IDENTITY_PROVIDER=""), runner_temp)
    assert result.returncode == 1
    assert result.stdout.count("::error::") == 1


# --- The test step ---


def test_test_step_without_google(workflow: ModuleCiWorkflow, tmp_path: Path):
    """Without workload identity, make gets the secrets, empty, and no Google variable, as on v1.0.0."""
    make = FakeMake(tmp_path)
    result = workflow.run(TESTS, {**terraform_tests_env(), "PATH": make.path}, tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert make.argv == ["test"]
    assert {name: make.env.get(name) for name in ("GITHUB_TOKEN", "CI_TEST_TOKEN", "OPENVPN_CLIENT_SECRET")} == {
        "GITHUB_TOKEN": "",
        "CI_TEST_TOKEN": "",
        "OPENVPN_CLIENT_SECRET": "",
    }
    for name in ("GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_PROJECT", "GCP_CREDENTIALS_FILE", "GCP_PROJECT_ID"):
        assert name not in make.env


def test_test_step_with_google(workflow: ModuleCiWorkflow, tmp_path: Path):
    """With workload identity, make also gets GOOGLE_APPLICATION_CREDENTIALS and GOOGLE_PROJECT."""
    make = FakeMake(tmp_path)
    env = terraform_tests_env(
        CI_TEST_TOKEN="a-test-token",
        TARGETS="test-floor test",
        GCP_CREDENTIALS_FILE="/runner/_temp/terraform-module-ci-google/credentials.json",
        GCP_PROJECT_ID=PROJECT,
    )
    result = workflow.run(TESTS, {**env, "PATH": make.path}, tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert make.argv == ["test-floor", "test"]
    assert make.env["CI_TEST_TOKEN"] == "a-test-token"
    assert make.env["GOOGLE_APPLICATION_CREDENTIALS"] == "/runner/_temp/terraform-module-ci-google/credentials.json"
    assert make.env["GOOGLE_PROJECT"] == PROJECT
    assert "GCP_CREDENTIALS_FILE" not in make.env
    assert "GCP_PROJECT_ID" not in make.env


def test_test_step_env_is_what_the_tests_assume(workflow: ModuleCiWorkflow):
    """The test step's ``env`` has the names terraform_tests_env() fills, and the expressions behind them."""
    assert set(workflow.step(TESTS)["env"]) == set(terraform_tests_env())
    assert workflow.step(TESTS)["env"]["GCP_CREDENTIALS_FILE"] == "${{ steps.google-credentials.outputs.file }}"
    assert workflow.step(CONFIGURE)["id"] == "google-credentials"
    assert workflow.step(TESTS)["env"]["GCP_PROJECT_ID"] == "${{ inputs.gcp-project }}"


# --- Removing the credential configuration ---


def test_removes_the_credential_configuration(workflow: ModuleCiWorkflow, runner_temp: Path):
    """The last step removes the directory and what is in it."""
    assert workflow.run(CONFIGURE, configure_env(runner_temp), runner_temp).returncode == 0
    result = workflow.run(REMOVE, {"RUNNER_TEMP": str(runner_temp)}, runner_temp)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (runner_temp / "terraform-module-ci-google").exists()
    assert result.stdout == f"Removed {runner_temp}/terraform-module-ci-google\n"


def test_removes_it_after_a_failed_test_step(workflow: ModuleCiWorkflow, runner_temp: Path, tmp_path: Path):
    """The job's sequence with failing tests: the credentials are written, make fails, the last step removes them."""
    assert workflow.run(CONFIGURE, configure_env(runner_temp), runner_temp).returncode == 0
    credentials = (runner_temp / "github-output").read_text(encoding="utf-8").strip().removeprefix("file=")

    make = FakeMake(tmp_path, exit_code=2)
    env = terraform_tests_env(GCP_CREDENTIALS_FILE=credentials, GCP_PROJECT_ID=PROJECT)
    assert workflow.run(TESTS, {**env, "PATH": make.path}, tmp_path).returncode == 2
    assert make.env["GOOGLE_APPLICATION_CREDENTIALS"] == credentials

    result = workflow.run(REMOVE, {"RUNNER_TEMP": str(runner_temp)}, runner_temp)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.startswith("Removed ")
    assert not (runner_temp / "terraform-module-ci-google").exists()


def test_removes_a_link_in_its_place(workflow: ModuleCiWorkflow, runner_temp: Path, tmp_path: Path):
    """A symbolic link where the directory should be is removed, and what it points to is left alone."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "keep").write_text("keep", encoding="utf-8")
    (runner_temp / "terraform-module-ci-google").symlink_to(elsewhere)
    result = workflow.run(REMOVE, {"RUNNER_TEMP": str(runner_temp)}, runner_temp)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (runner_temp / "terraform-module-ci-google").is_symlink()
    assert (elsewhere / "keep").exists()


def test_removal_without_credentials_passes(workflow: ModuleCiWorkflow, runner_temp: Path):
    """When the Configure step failed before writing anything, the last step has nothing to remove, and passes."""
    result = workflow.run(REMOVE, {"RUNNER_TEMP": str(runner_temp)}, runner_temp)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.startswith("Nothing to remove: ")
