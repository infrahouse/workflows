"""
Tests of the workflows that replace github-control's service-repo templates: secrets-scanner.yml,
vulnerability-scanner-service.yml and slack-notify-failure.yml, their callers in README.md, and their self-tests.

The self-tests run TruffleHog and both scanner jobs on this repository, and load the Slack notification without
running it: there is no token here. What a green run can't show is checked here: each workflow's interface, runners
and permissions, that the TruffleHog image is the action's release, the scanners' step scripts (with stand-ins for
``ih-github`` and ``semgrep``), the Slack payload as the action reads it, and that the Slack token goes to the post
step only.
"""

import os
import re
import stat
import subprocess
from pathlib import Path
from typing import Dict, Iterator, List

import pytest
import yaml

from test_module_templates import README, SELF_TEST, WORKFLOWS, Workflow

SECRETS_SCANNER = "secrets-scanner.yml"
SERVICE_SCANNER = "vulnerability-scanner-service.yml"
SLACK = "slack-notify-failure.yml"
SERVICE_WORKFLOWS = [SECRETS_SCANNER, SERVICE_SCANNER, SLACK]
# Each self-test job that calls one of them.
SELF_TESTS = {"secrets-scan": SECRETS_SCANNER, "scanner-service": SERVICE_SCANNER, "slack-notify": SLACK}
NOBLE = ["self-hosted", "Linux", "noble"]
PULL_REQUEST_AND_MERGE_GROUP = {"pull_request": {"branches": ["main"]}, "merge_group": {"branches": ["main"]}}


def strings(value) -> Iterator[str]:
    """
    Every string in a parsed YAML value, keys included.

    :param value: A mapping, a list or a scalar.
    :return: The strings, depth first.
    """
    if isinstance(value, dict):
        for key, item in value.items():
            yield from strings(key)
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)
    elif isinstance(value, str):
        yield value


def pinned_version(name: str, action: str) -> str:
    """
    The version in the comment of an action's pin.

    :param name: The workflow's file name.
    :param action: The action, ``owner/repo``.
    :return: The version, without its ``v``.
    """
    text = (WORKFLOWS / name).read_text(encoding="utf-8")
    return re.search(rf"uses: {re.escape(action)}@[0-9a-f]{{40}}  # v(\S+)$", text, re.MULTILINE).group(1)


def run_step(script: str, directory: Path, env: Dict[str, str]) -> List[str]:
    """
    Run a step's script as the runner does, with stand-ins for ``ih-github`` and ``semgrep`` that log their arguments.

    :param script: The step's ``run``.
    :param directory: The test's directory.
    :param env: The step's variables.
    :return: The stand-ins' calls, one line each: the command, then its arguments.
    """
    bin_directory = directory / "bin"
    bin_directory.mkdir()
    log = directory / "calls.log"
    for command in ["ih-github", "semgrep"]:
        stand_in = bin_directory / command
        stand_in.write_text(f'#!/usr/bin/env bash\necho "{command} $*" >> "{log}"\n', encoding="utf-8")
        stand_in.chmod(stand_in.stat().st_mode | stat.S_IXUSR)
    step = directory / "step.sh"
    step.write_text(script, encoding="utf-8")
    subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", str(step)],
        cwd=directory,
        env={"PATH": f"{bin_directory}:{os.environ['PATH']}", "HOME": str(directory), **env},
        check=True,
    )
    return log.read_text(encoding="utf-8").splitlines()


# --- The workflows ---


@pytest.mark.parametrize("name", SERVICE_WORKFLOWS)
def test_is_a_reusable_workflow_only(name: str):
    """Each runs only when a repository calls it."""
    assert list(Workflow.shared(name).triggers) == ["workflow_call"]


@pytest.mark.parametrize(
    "name, expected",
    [
        (SECRETS_SCANNER, {}),
        (SERVICE_SCANNER, {}),
        (SLACK, {"channel": {"description": None, "type": "string", "required": True}}),
    ],
)
def test_inputs(name: str, expected: dict):
    """The scanners take none; the notification, its channel, which the caller always passes."""
    assert Workflow.shared(name).inputs == expected


@pytest.mark.parametrize("name", [SECRETS_SCANNER, SERVICE_SCANNER])
def test_scanners_read_no_secret_but_the_jobs_token(name: str):
    """No declared secret, and no secret in the jobs but the job's own GITHUB_TOKEN."""
    workflow = Workflow.shared(name)
    assert "secrets" not in (workflow.triggers["workflow_call"] or {})
    found = {match for text in strings(workflow.jobs) for match in re.findall(r"secrets\.(\w+)", text)}
    assert found <= {"GITHUB_TOKEN"}


def test_slack_token_is_an_optional_secret():
    """Declared by name, optional: without it the post fails, as the template's job does."""
    declared = Workflow.shared(SLACK).triggers["workflow_call"]["secrets"]
    assert list(declared) == ["SLACK_BOT_TOKEN"]
    assert declared["SLACK_BOT_TOKEN"]["required"] is False


def test_slack_token_goes_to_the_post_step_only():
    """The one place in the jobs that names a secret is the post step's token."""
    workflow = Workflow.shared(SLACK)
    assert [text for text in strings(workflow.jobs) if "secrets." in text] == ["${{ secrets.SLACK_BOT_TOKEN }}"]
    assert workflow.step("notify", "Post to Slack")["with"]["token"] == "${{ secrets.SLACK_BOT_TOKEN }}"
    assert "env" not in workflow.jobs["notify"]


@pytest.mark.parametrize(
    "name, job, expected",
    [
        (SECRETS_SCANNER, "TruffleHog", {"contents": "read"}),
        (SERVICE_SCANNER, "osv-scan", {"contents": "read", "pull-requests": "write"}),
        (SERVICE_SCANNER, "sast", {"contents": "read", "pull-requests": "write"}),
        (SLACK, "notify", {}),
    ],
)
def test_permissions(name: str, job: str, expected: dict):
    """The scanners read, and ih-github comments; the notification needs no GitHub token at all."""
    assert Workflow.shared(name).permissions(job) == expected


@pytest.mark.parametrize(
    "name, expected",
    [
        (SECRETS_SCANNER, {"TruffleHog": "TruffleHog"}),
        (SERVICE_SCANNER, {"osv-scan": "osv-scan", "sast": "sast"}),
        (SLACK, {"notify": "Post to Slack"}),
    ],
)
def test_job_names(name: str, expected: dict):
    """The names in the checks, `<caller job> / <name>`, which the callers' required checks use."""
    assert {job: value.get("name", job) for job, value in Workflow.shared(name).jobs.items()} == expected


@pytest.mark.parametrize("name", SERVICE_WORKFLOWS)
def test_runs_on_the_noble_runners(name: str):
    """The templates' runners: the organization's self-hosted noble runners."""
    assert {job: value["runs-on"] for job, value in Workflow.shared(name).jobs.items()} == {
        job: NOBLE for job in Workflow.shared(name).jobs
    }


@pytest.mark.parametrize("name", [SECRETS_SCANNER, SERVICE_SCANNER])
def test_checkouts_keep_no_token(name: str):
    """No step after a checkout needs the job's token in git's config."""
    for job in Workflow.shared(name).jobs.values():
        for step in job["steps"]:
            if step.get("uses", "").startswith("actions/checkout@"):
                assert step["with"]["persist-credentials"] is False


def test_trufflehog_scans_as_the_template():
    """Every commit from the default branch to HEAD, verified secrets only."""
    workflow = Workflow.shared(SECRETS_SCANNER)
    assert workflow.step("TruffleHog", "Checkout code")["with"]["fetch-depth"] == 0
    scan = workflow.step("TruffleHog", "TruffleHog OSS")["with"]
    assert {key: value for key, value in scan.items() if key != "version"} == {
        "path": "./",
        "base": "${{ github.event.repository.default_branch }}",
        "head": "HEAD",
        "extra_args": "--only-verified",
    }


def test_trufflehog_image_is_the_actions_release_by_digest():
    """The CLI image of the action's own release, by digest: Renovate moves the pin, and this fails until both move."""
    version = Workflow.shared(SECRETS_SCANNER).step("TruffleHog", "TruffleHog OSS")["with"]["version"]
    assert re.fullmatch(r"[0-9.]+@sha256:[0-9a-f]{64}", version)
    assert version.split("@")[0] == pinned_version(SECRETS_SCANNER, "trufflesecurity/trufflehog")


def test_service_scanner_pins_its_tools():
    """Exact versions, and osv-scanner's SHA-256; the template installed `~=` ranges from requirements.txt."""
    env = Workflow.shared(SERVICE_SCANNER).document["env"]
    assert env == {
        "INFRAHOUSE_TOOLKIT_VERSION": env["INFRAHOUSE_TOOLKIT_VERSION"],
        "SEMGREP_VERSION": env["SEMGREP_VERSION"],
        "OSV_SCANNER_VERSION": "2.2.4",
        "OSV_SCANNER_SHA256": env["OSV_SCANNER_SHA256"],
    }
    assert re.fullmatch(r"2\.\d+\.\d+", env["INFRAHOUSE_TOOLKIT_VERSION"])
    assert re.fullmatch(r"1\.\d+\.\d+", env["SEMGREP_VERSION"])
    assert re.fullmatch(r"[0-9a-f]{64}", env["OSV_SCANNER_SHA256"])


def test_service_scanner_toolkit_is_the_drift_workflows():
    """One infrahouse-toolkit version in this repository."""
    assert (
        Workflow.shared(SERVICE_SCANNER).document["env"]["INFRAHOUSE_TOOLKIT_VERSION"]
        == Workflow.shared("terraform-drift.yml").document["env"]["INFRAHOUSE_TOOLKIT_VERSION"]
    )


@pytest.mark.parametrize(
    "job, step",
    [
        ("osv-scan", "Install infrahouse-toolkit"),
        ("osv-scan", "Install osv-scanner"),
        ("sast", "Install infrahouse-toolkit and semgrep"),
    ],
)
def test_service_scanner_installs_under_runner_temp(job: str, step: str):
    """Into the job's RUNNER_TEMP, never the runner's tool cache or /usr/local, by exact version."""
    script = Workflow.shared(SERVICE_SCANNER).step(job, step)["run"]
    assert '"$RUNNER_TEMP/' in script
    assert "/usr/local" not in script
    assert "sudo" not in script
    if "pip install" in script:
        assert "==$INFRAHOUSE_TOOLKIT_VERSION" in script
        assert "--only-binary :all:" in script


def test_osv_scanner_is_checked_before_it_runs():
    """The binary is checked against its SHA-256 before it is made executable."""
    script = Workflow.shared(SERVICE_SCANNER).step("osv-scan", "Install osv-scanner")["run"]
    assert script.index("sha256sum --check --strict") < script.index("chmod +x")


@pytest.mark.parametrize(
    "job, step, pull_request, expected",
    [
        (
            "osv-scan",
            "Detect vulnerabilities",
            "42",
            ["ih-github scan --repo infrahouse/aws-service-example --pull-request 42"],
        ),
        ("osv-scan", "Detect vulnerabilities", "", ["ih-github scan"]),
        (
            "sast",
            "SAST",
            "42",
            ["ih-github run infrahouse/aws-service-example 42 semgrep scan --error"],
        ),
        ("sast", "SAST", "", ["semgrep scan --error"]),
    ],
)
def test_service_scanner_steps(tmp_path: Path, job: str, step: str, pull_request: str, expected: List[str]):
    """On a pull request, ih-github comments on it; in a merge group, the tool runs without a comment."""
    workflow_step = Workflow.shared(SERVICE_SCANNER).step(job, step)
    assert workflow_step["env"] == {
        "GITHUB_TOKEN": "${{ secrets.GITHUB_TOKEN }}",
        "PULL_REQUEST": "${{ github.event.pull_request.number }}",
        "REPOSITORY": "${{ github.repository }}",
    }
    assert "${{" not in workflow_step["run"]
    env = {"GITHUB_TOKEN": "token", "PULL_REQUEST": pull_request, "REPOSITORY": "infrahouse/aws-service-example"}
    assert run_step(workflow_step["run"], tmp_path, env) == expected


@pytest.mark.parametrize(
    "workflow_name",
    ["[Meta] Terraform Drift Detection", 'A "quoted": name', "plain"],
)
def test_slack_payload(workflow_name: str):
    """The action reads the payload as YAML: the channel, and the message naming the caller's workflow and its run."""
    step = Workflow.shared(SLACK).step("notify", "Post to Slack")
    assert step["with"]["method"] == "chat.postMessage"
    rendered = (
        step["with"]["payload"]
        .replace("${{ inputs.channel }}", "C0123456789")
        .replace("${{ github.workflow }}", workflow_name)
        .replace("${{ github.repository }}", "infrahouse/aws-service-example")
        .replace("${{ github.server_url }}", "https://github.com")
        .replace("${{ github.run_id }}", "123")
    )
    assert "${{" not in rendered
    assert yaml.safe_load(rendered) == {
        "channel": "C0123456789",
        "text": f"❌ {workflow_name} failed for infrahouse/aws-service-example. Check the workflow run for more "
        "details: https://github.com/infrahouse/aws-service-example/actions/runs/123.",
    }


# --- The callers in README.md ---


@pytest.mark.parametrize(
    "name, job, triggers",
    [
        (SECRETS_SCANNER, "secrets-scan", {"pull_request": None, "merge_group": {"branches": ["main"]}}),
        (SERVICE_SCANNER, "vulnerability-check", PULL_REQUEST_AND_MERGE_GROUP),
    ],
)
def test_readme_scanner_caller(name: str, job: str, triggers: dict):
    """The template's triggers and one job that calls the workflow at v1, with no inputs and no secrets."""
    caller = Workflow.shared(name).readme_caller
    assert caller[True] == triggers
    assert list(caller["jobs"]) == [job]
    assert caller["jobs"][job] == {"uses": f"infrahouse/workflows/.github/workflows/{name}@v1"}


@pytest.mark.parametrize("name", [SECRETS_SCANNER, SERVICE_SCANNER])
def test_readme_caller_grants_what_the_workflow_asks(name: str):
    """A caller must grant at least each called job's permissions, or GitHub refuses the call."""
    caller = Workflow.shared(name).readme_caller
    workflow = Workflow.shared(name)
    for job in workflow.jobs:
        assert Workflow.grants(caller["permissions"], workflow.permissions(job)), job


def test_readme_slack_caller():
    """The drift wrapper's job: after the drift check, on its failure, the channel variable and the token by name."""
    caller = Workflow.shared(SLACK).readme_caller
    assert caller == {
        "notify_on_failure": {
            "name": "Notify #infra slack on failure",
            "needs": ["config-drift-check"],
            "if": "${{ failure() }}",
            "uses": f"infrahouse/workflows/.github/workflows/{SLACK}@v1",
            "with": {"channel": "${{ vars.INFRA_NOTIFICATION_CHANNEL }}"},
            "secrets": {"SLACK_BOT_TOKEN": "${{ secrets.SLACK_BOT_TOKEN }}"},
        }
    }


def test_readme_lists_the_workflows():
    """Each has a row in the README's table of workflows."""
    text = README.read_text(encoding="utf-8")
    for name in SERVICE_WORKFLOWS:
        assert f"| [`{name}`](#" in text, name


# --- The self-tests ---


@pytest.fixture(name="self_test")
def fixture_self_test() -> Workflow:
    """self-test.yml, parsed."""
    return Workflow(SELF_TEST)


@pytest.mark.parametrize("job, name", SELF_TESTS.items())
def test_self_test_calls_the_local_workflow(self_test: Workflow, job: str, name: str):
    """By local path, at the commit under test, granting what the workflow asks, with no secret."""
    caller = self_test.jobs[job]
    assert caller["uses"] == f"./.github/workflows/{name}"
    assert "secrets" not in caller
    for called in Workflow.shared(name).jobs:
        assert Workflow.grants(caller["permissions"], Workflow.shared(name).permissions(called)), called


def test_secrets_scan_self_test_on_pull_requests_only(self_test: Workflow):
    """On main the base and the head are one commit, which TruffleHog refuses."""
    assert self_test.jobs["secrets-scan"]["if"] == "github.event_name == 'pull_request'"


def test_scanner_service_self_test_runs_everywhere(self_test: Workflow):
    """On pull requests, with ih-github's comments, and on main, without."""
    assert "if" not in self_test.jobs["scanner-service"]
    assert "with" not in self_test.jobs["scanner-service"]


def test_slack_self_test_never_runs_here(self_test: Workflow):
    """GitHub loads the called workflow, but its job never runs in this repository, which has no token."""
    job = self_test.jobs["slack-notify"]
    assert job["if"] == "github.repository != 'infrahouse/workflows'"
    assert job["with"] == {"channel": "self-test"}
    assert job["permissions"] == {}
