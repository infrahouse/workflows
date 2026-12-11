"""
Tests of .github/workflows/terraform-module-review.yml, the `/review` job of every module repository.

The self-test (``review`` in self-test.yml) calls the workflow on a pull request, where its condition skips the job:
a review needs a module repository's ``ANTHROPIC_API_KEY`` and a pull request's `/review` comment. So the steps are
tested here, taken from the workflow file: the github-script steps with ``node`` against fakes of the GitHub API
(tests/github_script.py), and the shell steps with GitHub's bash command line, a real git repository and a stand-in
``npx`` that records how Claude Code is called.
"""

import json
import os
import re
import stat
import subprocess
from pathlib import Path
from typing import Dict, Mapping

import pytest
import yaml

from github_script import context, run_github_script

WORKFLOW = Path(__file__).parent.parent / ".github" / "workflows" / "terraform-module-review.yml"
JOB = "review"
BOT_MARKER = "<!-- terraform-review-bot -->"
PREVIOUS_REVIEW = Path(".claude") / "previous-review" / "terraform-module-review.md"
REVIEW = Path(".claude") / "reviews" / "terraform-module-review.md"
PULL_NUMBER = 7
CLAUDE_CODE = [
    "@anthropic-ai/claude-code",
    "--print",
    "--output-format",
    "json",
    "--model",
    "opus",
    "--dangerously-skip-permissions",
]

GET_REFS = "Get PR head ref"
DOWNLOAD = "Download previous review from PR comment"
CHECK_PREVIOUS = "Check for previous review"
DIFF = "Get PR diff"
FIRST_REVIEW = "Run Terraform Module Review (First Review)"
FOLLOW_UP = "Run Terraform Module Review (Follow-up Review)"
CHECK_REVIEW = "Check if review file exists"
POST = "Post Review as PR Comment"


class ReviewWorkflow:
    """terraform-module-review.yml, parsed, whose step scripts run as the runner runs them."""

    # GitHub's command line for a `shell: bash` step, followed by the script's file.
    BASH = ("bash", "--noprofile", "--norc", "-eo", "pipefail")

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
        """The review job."""
        return self._workflow["jobs"][JOB]

    @property
    def jobs(self) -> Dict[str, dict]:
        """The workflow's jobs, by ID."""
        return self._workflow["jobs"]

    # --- Public methods ---

    def step(self, name: str) -> dict:
        """
        A step of the review job, by name.

        :param name: The step's name.
        :return: The step.
        """
        return next(step for step in self.job["steps"] if step.get("name") == name)

    def run(self, name: str, env: Mapping[str, str], directory: Path) -> subprocess.CompletedProcess:
        """
        Run a step's script as the runner does, with ``bash --noprofile --norc -eo pipefail <file>``.

        :param name: The step's name.
        :param env: The step's environment, besides ``HOME``; ``PATH`` defaults to the test's.
        :param directory: The script's working directory. The script file is written beside it.
        :return: The finished process, its output captured.
        """
        script = directory.parent / f"{directory.name}-step.sh"
        script.write_text(self.step(name)["run"], encoding="utf-8")
        environment = {"PATH": os.environ["PATH"], "HOME": str(directory), **env}
        return subprocess.run(
            [*self.BASH, str(script)], cwd=directory, env=environment, capture_output=True, text=True, check=False
        )


@pytest.fixture(name="workflow")
def fixture_workflow() -> ReviewWorkflow:
    """The review workflow, parsed."""
    return ReviewWorkflow()


def outputs(path: Path) -> Dict[str, str]:
    """
    The ``name=value`` lines a step wrote to its ``GITHUB_OUTPUT``.

    :param path: The file.
    :return: The outputs, by name.
    """
    return dict(line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines())


def stand_in_npx(directory: Path) -> Path:
    """
    A stand-in ``npx`` in ``directory/bin``: it records its arguments and whether ``ANTHROPIC_API_KEY`` is set, and
    prints a JSON result, as ``claude --print --output-format json`` does.

    :param directory: Where ``bin/`` and the record go.
    :return: The directory to put first on the ``PATH``.
    """
    bin_directory = directory / "bin"
    bin_directory.mkdir()
    npx = bin_directory / "npx"
    npx.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        f"with open({str(directory / 'npx.json')!r}, 'w') as record:\n"
        "    json.dump({'args': sys.argv[1:], 'key': os.environ.get('ANTHROPIC_API_KEY')}, record)\n"
        "print(json.dumps({'type': 'result', 'result': 'stand-in'}))\n",
        encoding="utf-8",
    )
    npx.chmod(npx.stat().st_mode | stat.S_IXUSR)
    return bin_directory


def git(*args: str, cwd: Path) -> str:
    """
    Run git with a fixed identity.

    :param args: git's arguments.
    :param cwd: The repository.
    :return: git's output.
    """
    environment = {
        "PATH": os.environ["PATH"],
        "HOME": str(cwd),
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
    }
    result = subprocess.run(["git", *args], cwd=cwd, env=environment, capture_output=True, text=True, check=True)
    return result.stdout


@pytest.fixture(name="pull_request_checkout")
def fixture_pull_request_checkout(tmp_path: Path) -> Path:
    """
    A checkout of a pull request's head: origin has ``main`` and the pull request's branch, which adds ``outputs.tf``.
    The checkout is on the branch, has fetched nothing else, and has git's default refspec for origin, as the one
    actions/checkout adds: fetching ``main`` updates ``origin/main``.
    """
    origin = tmp_path / "origin"
    origin.mkdir()
    git("init", "-q", "-b", "main", cwd=origin)
    (origin / "main.tf").write_text('resource "terraform_data" "a" {}\n', encoding="utf-8")
    git("add", "main.tf", cwd=origin)
    git("commit", "-q", "-m", "feat: a module", cwd=origin)
    git("checkout", "-q", "-b", "a-change", cwd=origin)
    (origin / "outputs.tf").write_text('output "a" {\n  value = terraform_data.a.id\n}\n', encoding="utf-8")
    git("add", "outputs.tf", cwd=origin)
    git("commit", "-q", "-m", "feat: an output", cwd=origin)
    git("checkout", "-q", "main", cwd=origin)
    checkout = tmp_path / "workspace"
    git("clone", "-q", "--single-branch", "--branch", "a-change", str(origin), str(checkout), cwd=tmp_path)
    git("config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*", cwd=checkout)
    assert "origin/main" not in git("branch", "-r", cwd=checkout)
    return checkout


# --- The interface ---


def test_takes_only_the_api_key(workflow: ReviewWorkflow):
    """No input; one optional secret, which only the two review steps get."""
    assert "inputs" not in workflow.call
    assert workflow.call["secrets"] == {
        "ANTHROPIC_API_KEY": {
            "description": workflow.call["secrets"]["ANTHROPIC_API_KEY"]["description"],
            "required": False,
        }
    }
    readers = [step["name"] for step in workflow.job["steps"] if "secrets." in json.dumps(step.get("env", {}))]
    assert readers == [FIRST_REVIEW, FOLLOW_UP]
    for name in readers:
        assert workflow.step(name)["env"] == {"ANTHROPIC_API_KEY": "${{ secrets.ANTHROPIC_API_KEY }}"}


def test_one_job_on_a_review_comment_by_the_repository_people(workflow: ReviewWorkflow):
    """The template's condition: a `/review` comment on a pull request by an owner, a member or a collaborator."""
    assert list(workflow.jobs) == [JOB]
    assert workflow.job["name"] == "Terraform Module Review"
    condition = " ".join(workflow.job["if"].split())
    assert condition == (
        "github.event.issue.pull_request && github.event.comment.body == '/review' && ( "
        "github.event.comment.author_association == 'OWNER' "
        "|| github.event.comment.author_association == 'MEMBER' "
        "|| github.event.comment.author_association == 'COLLABORATOR' )"
    )


def test_permissions_and_runner(workflow: ReviewWorkflow):
    """As the template's job: it reads the code and comments on the pull request, on a hosted runner, for 20 minutes."""
    assert workflow.job["permissions"] == {"contents": "read", "pull-requests": "write"}
    assert workflow.job["runs-on"] == "ubuntu-latest"
    assert workflow.job["timeout-minutes"] == 20


def test_checks_out_the_head_without_keeping_the_token(workflow: ReviewWorkflow):
    """Claude Code runs with every permission in the checkout: the job's token isn't left in its git config."""
    checkout = workflow.step("Checkout code")
    assert checkout["with"] == {
        "ref": "${{ steps.pr.outputs.head_ref }}",
        "fetch-depth": 0,
        "persist-credentials": False,
    }


def test_no_expression_in_a_script(workflow: ReviewWorkflow):
    """The pull request's refs reach the shell through `env`, never as `${{ }}` in a script."""
    for step in workflow.job["steps"]:
        assert "${{" not in step.get("run", ""), step["name"]


def test_review_steps_take_turns(workflow: ReviewWorkflow):
    """Exactly one of the two review steps runs: the follow-up when a previous review was found."""
    assert workflow.step(FIRST_REVIEW)["if"] == "steps.check_previous.outputs.has_previous == 'false'"
    assert workflow.step(FOLLOW_UP)["if"] == "steps.check_previous.outputs.has_previous == 'true'"
    assert workflow.step(POST)["if"] == "steps.check_review.outputs.exists == 'true'"


# --- The github-script steps ---


def test_gets_the_pull_requests_refs(workflow: ReviewWorkflow, tmp_path: Path):
    """The head and base refs of the commented pull request."""
    result = run_github_script(
        workflow.step(GET_REFS)["with"]["script"],
        tmp_path,
        context(PULL_NUMBER),
        pull={"head": {"ref": "a-change"}, "base": {"ref": "main"}},
    )
    assert result["calls"] == [
        {
            "method": "pulls.get",
            "args": {"owner": "infrahouse", "repo": "terraform-aws-a-module", "pull_number": PULL_NUMBER},
        }
    ]
    assert result["outputs"] == {"head_ref": "a-change", "base_ref": "main"}


def test_no_previous_review(workflow: ReviewWorkflow, tmp_path: Path):
    """Without the bot's comment, nothing is written: the first review runs."""
    (tmp_path / PREVIOUS_REVIEW).parent.mkdir(parents=True)
    result = run_github_script(
        workflow.step(DOWNLOAD)["with"]["script"],
        tmp_path,
        context(PULL_NUMBER),
        comments=[{"id": 1, "body": "/review"}],
    )
    assert result["result"] == {"has_previous": False}
    assert not (tmp_path / PREVIOUS_REVIEW).exists()


def test_posts_a_new_review(workflow: ReviewWorkflow, tmp_path: Path):
    """The first review is a new comment, with the bot's marker."""
    (tmp_path / REVIEW).parent.mkdir(parents=True)
    (tmp_path / REVIEW).write_text("No issues.\n\nThe module looks right.", encoding="utf-8")
    result = run_github_script(
        workflow.step(POST)["with"]["script"], tmp_path, context(PULL_NUMBER), comments=[{"id": 1, "body": "/review"}]
    )
    assert [call["method"] for call in result["calls"]] == ["issues.listComments", "issues.createComment"]
    assert result["calls"][1]["args"] == {
        "owner": "infrahouse",
        "repo": "terraform-aws-a-module",
        "issue_number": PULL_NUMBER,
        "body": f"## 🤖 Terraform Module Review\n\nNo issues.\n\nThe module looks right.\n\n{BOT_MARKER}",
    }


def test_updates_the_previous_review(workflow: ReviewWorkflow, tmp_path: Path):
    """A follow-up review replaces the bot's comment."""
    (tmp_path / REVIEW).parent.mkdir(parents=True)
    (tmp_path / REVIEW).write_text("Fixed.", encoding="utf-8")
    comments = [
        {"id": 1, "body": "/review"},
        {"id": 42, "body": f"## 🤖 Terraform Module Review\n\nOld.\n\n{BOT_MARKER}"},
    ]
    result = run_github_script(workflow.step(POST)["with"]["script"], tmp_path, context(PULL_NUMBER), comments=comments)
    assert [call["method"] for call in result["calls"]] == ["issues.listComments", "issues.updateComment"]
    assert result["calls"][1]["args"]["comment_id"] == 42
    assert result["calls"][1]["args"]["body"] == f"## 🤖 Terraform Module Review\n\nFixed.\n\n{BOT_MARKER}"


def test_truncates_a_long_review(workflow: ReviewWorkflow, tmp_path: Path):
    """A review longer than a comment can hold is cut at 65000 characters."""
    (tmp_path / REVIEW).parent.mkdir(parents=True)
    (tmp_path / REVIEW).write_text("x" * 70000, encoding="utf-8")
    result = run_github_script(workflow.step(POST)["with"]["script"], tmp_path, context(PULL_NUMBER))
    body = result["calls"][1]["args"]["body"]
    assert body == f"## 🤖 Terraform Module Review\n\n{'x' * 65000}\n\n... (truncated)\n\n{BOT_MARKER}"


def test_the_posted_review_is_the_next_previous_review(workflow: ReviewWorkflow, tmp_path: Path):
    """What the post step writes, the next `/review`'s download step reads back, blank lines and all."""
    review = "## Summary\n\n- 🆕 NEW: an issue\n\n## Details\n\nMore."
    first = tmp_path / "first"
    (first / REVIEW).parent.mkdir(parents=True)
    (first / REVIEW).write_text(review, encoding="utf-8")
    posted = run_github_script(workflow.step(POST)["with"]["script"], first, context(PULL_NUMBER))
    body = posted["calls"][1]["args"]["body"]

    second = tmp_path / "second"
    (second / PREVIOUS_REVIEW).parent.mkdir(parents=True)
    result = run_github_script(
        workflow.step(DOWNLOAD)["with"]["script"],
        second,
        context(PULL_NUMBER),
        comments=[{"id": 1, "body": "/review"}, {"id": 2, "body": body}, {"id": 3, "body": "/review"}],
    )
    assert result["result"] == {"has_previous": True}
    assert (second / PREVIOUS_REVIEW).read_text(encoding="utf-8") == review


# --- The shell steps ---


@pytest.mark.parametrize("previous", [True, False])
def test_check_for_previous_review(workflow: ReviewWorkflow, tmp_path: Path, previous: bool):
    """has_previous says whether the download step wrote the previous review."""
    workspace = tmp_path / "workspace"
    (workspace / PREVIOUS_REVIEW).parent.mkdir(parents=True)
    if previous:
        (workspace / PREVIOUS_REVIEW).write_text("Old.", encoding="utf-8")
    output = tmp_path / "output"
    result = workflow.run(CHECK_PREVIOUS, {"GITHUB_OUTPUT": str(output)}, workspace)
    assert result.returncode == 0, result.stderr
    assert outputs(output) == {"has_previous": "true" if previous else "false"}


def test_the_diff_against_the_base(workflow: ReviewWorkflow, pull_request_checkout: Path):
    """The pull request's changes since the base branch, which the step fetches."""
    result = workflow.run(DIFF, {"BASE_REF": "main"}, pull_request_checkout)
    assert result.returncode == 0, result.stderr
    diff = (pull_request_checkout / "pr-changes.diff").read_text(encoding="utf-8")
    assert "+++ b/outputs.tf" in diff
    assert "main.tf" not in diff


def test_a_base_ref_is_never_run(workflow: ReviewWorkflow, pull_request_checkout: Path):
    """The base ref is a word for git, not shell: a ref with shell in it fails the fetch and runs nothing."""
    result = workflow.run(DIFF, {"BASE_REF": "main; touch injected"}, pull_request_checkout)
    assert result.returncode != 0
    assert not (pull_request_checkout / "injected").exists()


@pytest.mark.parametrize("name, follow_up", [(FIRST_REVIEW, False), (FOLLOW_UP, True)])
def test_runs_claude_code(workflow: ReviewWorkflow, tmp_path: Path, name: str, follow_up: bool):
    """Claude Code's command line and prompt, with the key, its output in claude-output.json."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    bin_directory = stand_in_npx(tmp_path)
    env = {"PATH": f"{bin_directory}:{os.environ['PATH']}", "ANTHROPIC_API_KEY": "not-a-real-key"}
    result = workflow.run(name, env, workspace)
    assert result.returncode == 0, result.stderr
    record = json.loads((tmp_path / "npx.json").read_text(encoding="utf-8"))
    assert record["args"][: len(CLAUDE_CODE)] == CLAUDE_CODE
    assert len(record["args"]) == len(CLAUDE_CODE) + 1
    prompt = record["args"][-1]
    assert prompt.startswith("Launch the terraform-module-reviewer agent.")
    assert "pr-changes.diff" in prompt
    assert "Save your complete review to .claude/reviews/terraform-module-review.md" in prompt
    assert ("This is a follow-up review." in prompt) is follow_up
    assert (".claude/previous-review/terraform-module-review.md" in prompt) is follow_up
    assert re.search(r"\\\s", prompt) is None, "a line continuation was left in the prompt"
    assert record["key"] == "not-a-real-key"
    assert json.loads((workspace / "claude-output.json").read_text(encoding="utf-8"))["result"] == "stand-in"


@pytest.mark.parametrize("exists", [True, False])
def test_check_if_review_file_exists(workflow: ReviewWorkflow, tmp_path: Path, exists: bool):
    """The post step runs only when Claude Code saved a review."""
    workspace = tmp_path / "workspace"
    (workspace / REVIEW).parent.mkdir(parents=True)
    if exists:
        (workspace / REVIEW).write_text("A review.", encoding="utf-8")
    output = tmp_path / "output"
    result = workflow.run(CHECK_REVIEW, {"GITHUB_OUTPUT": str(output)}, workspace)
    assert result.returncode == 0, result.stderr
    assert outputs(output) == {"exists": "true" if exists else "false"}
