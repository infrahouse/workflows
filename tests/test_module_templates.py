"""
Tests of the workflows that replace github-control's module templates: checkov.yml, docs.yml, release.yml,
terraform-module-review.yml and notify-on-failure.yml, their callers in README.md, and their self-tests.

The self-tests run Checkov, the documentation build and the changelog on fixtures, and call the rest on events their
conditions skip. What a green run can't show is checked here: each workflow's interface and conditions, that every
caller in the README grants what its workflow asks for, the notification's script (with ``node``, against fakes of
the GitHub API) and the self-test step that asserts the skipped jobs (with a stand-in ``gh``). The review's steps are
in tests/test_terraform_module_review.py.
"""

import os
import re
import stat
import subprocess
from pathlib import Path
from typing import Dict, List, Mapping

import pytest
import yaml

from github_script import context, run_github_script

ROOT = Path(__file__).parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
README = ROOT / "README.md"
SELF_TEST = WORKFLOWS / "self-test.yml"

CHECKOV = "checkov.yml"
DOCS = "docs.yml"
RELEASE = "release.yml"
REVIEW = "terraform-module-review.yml"
NOTIFY = "notify-on-failure.yml"
TEMPLATES = [CHECKOV, DOCS, RELEASE, REVIEW, NOTIFY]
# Each self-test job that calls one of them.
SELF_TESTS = {"checkov": CHECKOV, "docs": DOCS, "release": RELEASE, "review": REVIEW, "notify": NOTIFY}
SKIPPED_JOB = "module-templates-skipped"
SKIPPED_STEP = "Check that the jobs that must not run here were skipped"
WORKING_DIRECTORY = {"description": None, "type": "string", "default": "."}
ACCESS = {"none": 0, "read": 1, "write": 2}


class Workflow:
    """A workflow file, parsed."""

    def __init__(self, path: Path):
        self._workflow = yaml.safe_load(path.read_text(encoding="utf-8"))

    # --- Public properties ---

    @property
    def document(self) -> dict:
        """The whole workflow."""
        return self._workflow

    @property
    def jobs(self) -> Dict[str, dict]:
        """The workflow's jobs, by ID."""
        return self._workflow["jobs"]

    @property
    def triggers(self) -> dict:
        """The ``on`` mapping. PyYAML reads the key ``on`` as ``True``."""
        return self._workflow[True]

    # --- Public methods ---

    def permissions(self, job: str) -> Dict[str, str]:
        """
        What a job's token may do: its own ``permissions``, or the workflow's.

        :param job: The job's ID.
        :return: The permissions, by scope.
        """
        return self.jobs[job].get("permissions", self._workflow.get("permissions"))

    def step(self, job: str, name: str) -> dict:
        """
        A step, by name.

        :param job: The job's ID.
        :param name: The step's name.
        :return: The step.
        """
        return next(step for step in self.jobs[job]["steps"] if step.get("name") == name)


def shared(name: str) -> Workflow:
    """
    A shared workflow, by file name.

    :param name: The file's name in .github/workflows.
    :return: The workflow.
    """
    return Workflow(WORKFLOWS / name)


def readme_caller(name: str) -> dict:
    """
    The caller in a workflow's README section: the first YAML block after the section's heading.

    :param name: The workflow's file name.
    :return: The caller, parsed.
    """
    text = README.read_text(encoding="utf-8")
    section = text[text.index(f"### `{name}`") :]
    block = re.search(r"```yaml\n(.*?)```", section, re.DOTALL)
    return yaml.safe_load(block.group(1))


def inputs(name: str) -> Dict[str, dict]:
    """
    A shared workflow's inputs, without their descriptions.

    :param name: The workflow's file name.
    :return: Each input's type and default, by name.
    """
    declared = shared(name).triggers["workflow_call"] or {}
    return {key: {**value, "description": None} for key, value in (declared.get("inputs") or {}).items()}


def condition(text: str) -> str:
    """
    A condition with its whitespace collapsed.

    :param text: The ``if:`` text.
    :return: The condition on one line.
    """
    return " ".join(text.split())


def grants(caller: Mapping[str, str], asked: Mapping[str, str]) -> bool:
    """
    Whether a caller's permissions cover what a called job asks for.

    :param caller: The caller's permissions.
    :param asked: The called job's permissions.
    :return: True if every scope is granted at least as asked.
    """
    return all(ACCESS[caller.get(scope, "none")] >= ACCESS[access] for scope, access in asked.items())


# --- The workflows ---


@pytest.mark.parametrize("name", TEMPLATES)
def test_is_a_reusable_workflow_only(name: str):
    """Each runs only when a repository calls it."""
    assert list(shared(name).triggers) == ["workflow_call"]


@pytest.mark.parametrize(
    "name, expected",
    [
        (CHECKOV, {"working-directory": WORKING_DIRECTORY}),
        (DOCS, {"working-directory": WORKING_DIRECTORY}),
        (RELEASE, {"working-directory": WORKING_DIRECTORY}),
        (REVIEW, {}),
        (NOTIFY, {}),
    ],
)
def test_inputs(name: str, expected: dict):
    """No input a module repository must pass: only the fixture's directory, for the self-tests, defaulting to '.'."""
    assert inputs(name) == expected


@pytest.mark.parametrize("name", [CHECKOV, DOCS, RELEASE, NOTIFY])
def test_reads_no_secret_but_the_jobs_token(name: str):
    """Only the review declares a secret; the others read none but the job's own GITHUB_TOKEN."""
    workflow = shared(name)
    assert "secrets" not in (workflow.triggers["workflow_call"] or {})
    text = (WORKFLOWS / name).read_text(encoding="utf-8")
    assert set(re.findall(r"secrets\.(\w+)", text)) <= {"GITHUB_TOKEN"}


@pytest.mark.parametrize(
    "name, job, expected",
    [
        (CHECKOV, "checkov", {"contents": "read", "security-events": "write"}),
        (DOCS, "build", {"contents": "read"}),
        (DOCS, "deploy", {"pages": "write", "id-token": "write"}),
        (RELEASE, "changelog", {"contents": "read"}),
        (RELEASE, "release", {"contents": "write"}),
        (REVIEW, "review", {"contents": "read", "pull-requests": "write"}),
        (NOTIFY, "notify", {"pull-requests": "write"}),
    ],
)
def test_permissions(name: str, job: str, expected: dict):
    """Each job asks for what its steps use; the write tokens go only to the jobs that write."""
    assert shared(name).permissions(job) == expected


@pytest.mark.parametrize(
    "name, expected",
    [
        (CHECKOV, {"checkov": "Checkov"}),
        (DOCS, {"build": "Build Documentation", "deploy": "Deploy to GitHub Pages"}),
        (RELEASE, {"changelog": "Changelog", "release": "Create Release"}),
        (REVIEW, {"review": "Terraform Module Review"}),
        (NOTIFY, {"notify": "Notify"}),
    ],
)
def test_job_names(name: str, expected: dict):
    """The names in the checks, `<caller job> / <name>`, which the self-tests' required checks and assertion use."""
    assert {job: value["name"] for job, value in shared(name).jobs.items()} == expected


def test_checkov_scans_the_working_directory_with_its_config():
    """The module's directory and its .checkov.yml: at the default, today's `.` and `.checkov.yml`."""
    step = shared(CHECKOV).jobs["checkov"]["steps"][1]
    assert step["uses"].startswith("bridgecrewio/checkov-action@")
    assert step["with"] == {
        "directory": "${{ inputs.working-directory }}",
        "config_file": "${{ inputs.working-directory }}/.checkov.yml",
    }


def test_docs_deploys_except_on_a_pull_request():
    """The deploy job, which names github-pages, runs after the build, never on a pull request."""
    deploy = shared(DOCS).jobs["deploy"]
    assert deploy["needs"] == "build"
    assert deploy["if"] == "github.event_name != 'pull_request'"
    assert deploy["environment"]["name"] == "github-pages"
    assert "environment" not in shared(DOCS).jobs["build"]


def test_docs_builds_in_the_working_directory():
    """make bootstrap and mkdocs run in the directory, and the site uploaded is its site/."""
    workflow = shared(DOCS)
    build = workflow.jobs["build"]
    assert build["defaults"] == {"run": {"working-directory": "${{ inputs.working-directory }}"}}
    assert [step["run"] for step in build["steps"] if "run" in step] == ["make bootstrap", "mkdocs build --strict"]
    assert workflow.step("build", "Upload artifact")["with"] == {"path": "${{ inputs.working-directory }}/site"}


def test_release_only_on_a_tag():
    """The job with the write token runs on a tag only, after the changelog."""
    release = shared(RELEASE).jobs["release"]
    assert release["if"] == "github.ref_type == 'tag'"
    assert release["needs"] == "changelog"
    assert release["steps"][0]["with"] == {"body": "${{ needs.changelog.outputs.content }}", "make_latest": True}


def test_changelog_of_the_tag_or_of_the_unreleased_commits():
    """On a tag, the template's `--current`; off one, `--unreleased`, as --current fails without a tag at HEAD."""
    step = shared(RELEASE).step("changelog", "Generate changelog for this release")
    assert step["with"] == {
        "config": "${{ inputs.working-directory }}/cliff.toml",
        "args": "${{ github.ref_type == 'tag' && '--current' || '--unreleased' }} --strip header",
    }
    assert shared(RELEASE).jobs["changelog"]["outputs"] == {"content": "${{ steps.git-cliff.outputs.content }}"}


def test_notify_only_for_a_failed_pull_request_run():
    """The template's condition."""
    assert condition(shared(NOTIFY).jobs["notify"]["if"]) == (
        "github.event.workflow_run.conclusion == 'failure' && github.event.workflow_run.event == 'pull_request'"
    )


@pytest.mark.parametrize("name", TEMPLATES)
def test_checkouts_keep_no_token(name: str):
    """No step after a checkout needs the job's token in git's config."""
    for job in shared(name).jobs.values():
        for step in job["steps"]:
            if step.get("uses", "").startswith("actions/checkout@"):
                assert step["with"]["persist-credentials"] is False


# --- The notification's script ---


def notify_script() -> str:
    """The notification step's script."""
    return shared(NOTIFY).step("notify", "Comment on the pull requests")["with"]["script"]


def test_comments_on_each_pull_request_of_the_run(tmp_path: Path):
    """One comment per pull request of the failed run, naming the workflow and linking the run."""
    run = {
        "name": "Terraform CI",
        "html_url": "https://github.com/infrahouse/terraform-aws-a-module/actions/runs/1",
        "pull_requests": [{"number": 3}, {"number": 5}],
    }
    result = run_github_script(notify_script(), tmp_path, context(payload={"workflow_run": run}))
    body = (
        "**CI Failure:** Workflow **Terraform CI** failed.\n"
        "[View run](https://github.com/infrahouse/terraform-aws-a-module/actions/runs/1)\n"
        "\n"
        "cc @akuzminsky"
    )
    assert result["calls"] == [
        {
            "method": "issues.createComment",
            "args": {"owner": "infrahouse", "repo": "terraform-aws-a-module", "issue_number": number, "body": body},
        }
        for number in (3, 5)
    ]


@pytest.mark.parametrize("pull_requests", [[], None])
def test_no_comment_without_a_pull_request(tmp_path: Path, pull_requests: list):
    """A run with no pull request, as a fork's, gets no comment."""
    run = {"name": "Terraform CI", "html_url": "https://example.invalid/1", "pull_requests": pull_requests}
    result = run_github_script(notify_script(), tmp_path, context(payload={"workflow_run": run}))
    assert result["calls"] == []


# --- The callers in the README ---


@pytest.mark.parametrize(
    "name, job, triggers",
    [
        (CHECKOV, "checkov", {"pull_request": {"branches": ["main"]}}),
        (
            DOCS,
            "docs",
            {
                "push": {"branches": ["main"], "paths": ["docs/**", "mkdocs.yml", ".github/workflows/docs.yml"]},
                "workflow_dispatch": None,
            },
        ),
        (RELEASE, "release", {"push": {"tags": ["v[0-9]*", "[0-9]*"]}}),
        (REVIEW, "review", {"issue_comment": {"types": ["created"]}}),
    ],
)
def test_readme_caller(name: str, job: str, triggers: dict):
    """The template's triggers and one job that calls the workflow at v1, with no inputs."""
    caller = readme_caller(name)
    assert caller[True] == triggers
    assert list(caller["jobs"]) == [job]
    assert caller["jobs"][job]["uses"] == f"infrahouse/workflows/.github/workflows/{name}@v1"
    assert "with" not in caller["jobs"][job]


def test_readme_notify_caller_watches_the_module_workflows():
    """The template's list of watched workflows, every name a module's caller has, and the run's completion."""
    caller = readme_caller(NOTIFY)
    assert caller[True] == {
        "workflow_run": {
            "workflows": [
                "Checkov Scan",
                "Deploy Documentation",
                "OSV-Scanner PR Scan",
                "Release",
                "Terraform CI",
                "Terraform CD",
                "Terraform-CI",
                "Terraform-CD",
                "Terraform Module Review",
            ],
            "types": ["completed"],
        }
    }
    assert caller["jobs"] == {"notify": {"uses": f"infrahouse/workflows/.github/workflows/{NOTIFY}@v1"}}


@pytest.mark.parametrize("name", TEMPLATES)
def test_readme_caller_grants_what_the_workflow_asks(name: str):
    """A caller must grant at least each called job's permissions, or GitHub refuses the call."""
    caller = readme_caller(name)
    workflow = shared(name)
    for job in workflow.jobs:
        assert grants(caller["permissions"], workflow.permissions(job)), job


@pytest.mark.parametrize("name", TEMPLATES)
def test_readme_caller_passes_only_the_review_key(name: str):
    """The review's caller passes its one secret by name; no caller passes `secrets: inherit`."""
    secrets = [job.get("secrets") for job in readme_caller(name)["jobs"].values()]
    expected = {"ANTHROPIC_API_KEY": "${{ secrets.ANTHROPIC_API_KEY }}"} if name == REVIEW else None
    assert secrets == [expected]


def test_readme_callers_keep_the_templates_concurrency():
    """docs keeps one deployment at a time; the review, one review per pull request."""
    assert readme_caller(DOCS)["concurrency"] == {"group": "pages", "cancel-in-progress": False}
    assert readme_caller(REVIEW)["concurrency"] == {
        "group": "terraform-review-${{ github.event.issue.number }}",
        "cancel-in-progress": True,
    }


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
    for called in shared(name).jobs:
        assert grants(caller["permissions"], shared(name).permissions(called)), called


@pytest.mark.parametrize(
    "job, expected",
    [
        ("checkov", {"working-directory": "tests/fixtures/terraform-module"}),
        ("docs", {"working-directory": "tests/fixtures/docs"}),
        ("release", {"working-directory": "tests/fixtures/terraform-module"}),
        ("review", None),
        ("notify", None),
    ],
)
def test_self_test_inputs(self_test: Workflow, job: str, expected: dict):
    """The fixtures' directories, and nothing else."""
    assert self_test.jobs[job].get("with") == expected


def test_docs_self_test_on_pull_requests_only(self_test: Workflow):
    """On main, docs' deploy would run and create the github-pages environment here."""
    assert self_test.jobs["docs"]["if"] == "github.event_name == 'pull_request'"


def test_no_self_test_runs_on_a_tag(self_test: Workflow):
    """release's write job runs on a tag only: the self-tests run on pull requests and on pushes to main."""
    assert self_test.triggers == {"pull_request": None, "push": {"branches": ["main"]}}


def expected_skipped() -> List[str]:
    """The checks that must be skipped: each self-test's called job that its own condition skips here."""
    return [
        f"docs / {shared(DOCS).jobs['deploy']['name']}",
        f"release / {shared(RELEASE).jobs['release']['name']}",
        f"review / {shared(REVIEW).jobs['review']['name']}",
        f"notify / {shared(NOTIFY).jobs['notify']['name']}",
    ]


def test_skipped_jobs_are_the_conditional_ones(self_test: Workflow):
    """The assertion lists exactly the jobs that must never run here, after their callers, on every pull request."""
    job = self_test.jobs[SKIPPED_JOB]
    assert job["needs"] == ["docs", "release", "review", "notify"]
    assert job["if"] == "always() && github.event_name == 'pull_request'"
    assert job["permissions"] == {"actions": "read"}
    step = self_test.step(SKIPPED_JOB, SKIPPED_STEP)
    assert step["env"]["EXPECTED"].splitlines() == expected_skipped()


def run_skipped_step(self_test: Workflow, tmp_path: Path, jobs: List[str]) -> subprocess.CompletedProcess:
    """
    Run the assertion step with a stand-in ``gh`` that prints the run's jobs as ``gh api --jq`` would.

    :param self_test: self-test.yml.
    :param tmp_path: The test's directory.
    :param jobs: The lines gh prints, ``<name>\\t<conclusion>``.
    :return: The finished process.
    """
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir()
    listing = tmp_path / "jobs.txt"
    listing.write_text("".join(f"{line}\n" for line in jobs), encoding="utf-8")
    gh = bin_directory / "gh"
    gh.write_text(f'#!/usr/bin/env bash\ncat "{listing}"\n', encoding="utf-8")
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
    step = self_test.step(SKIPPED_JOB, SKIPPED_STEP)
    script = tmp_path / "step.sh"
    script.write_text(step["run"], encoding="utf-8")
    runner_temp = tmp_path / "runner-temp"
    runner_temp.mkdir()
    env = {
        "PATH": f"{bin_directory}:{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "RUNNER_TEMP": str(runner_temp),
        "JOBS": "repos/infrahouse/workflows/actions/runs/1/attempts/1/jobs",
        "EXPECTED": step["env"]["EXPECTED"],
    }
    return subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_skipped_assertion_passes(self_test: Workflow, tmp_path: Path):
    """Every expected job skipped, among the jobs that ran."""
    jobs = ["checkov / Checkov\tsuccess", "docs / Build Documentation\tsuccess"]
    jobs += [f"{name}\tskipped" for name in expected_skipped()]
    result = run_skipped_step(self_test, tmp_path, jobs)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("conclusion", ["success", "failure", None])
def test_skipped_assertion_fails(self_test: Workflow, tmp_path: Path, conclusion: str):
    """A job that ran, or is missing from the run, fails the check."""
    names = expected_skipped()
    jobs = [f"{name}\tskipped" for name in names[1:]]
    if conclusion:
        jobs.append(f"{names[0]}\t{conclusion}")
    result = run_skipped_step(self_test, tmp_path, jobs)
    assert result.returncode == 1
    assert f"{names[0]}: '{conclusion or ''}', expected 'skipped'" in result.stdout
