"""
Tests of .github/workflows/terraform-root-ci.yml and terraform-root-cd.yml, the Terraform root repositories' CI and CD,
and of their self-tests in self-test.yml.

The live self-tests (``root-ci``, ``root-ci-env``) run CI itself on the fixture in tests/fixtures/terraform-root,
against its stand-in ``ih-plan``; CD only runs for a merged pull request, so there it is called and skipped. These
tests run the workflows' step scripts as the runner runs them: the interface callers rely on, each script's failures,
and the handoff from CI to CD, end to end, with a real ``terraform`` and a fake ``ih-plan`` that stores plans in a
directory: CD applies exactly the plan CI stored under the pull request's key, with the hooks' artifacts, and nothing
without one.
"""

import os
import re
import shutil
import subprocess
import tarfile
from pathlib import Path
from typing import Dict, Optional

import pytest

from test_module_templates import Workflow
from workflow_step import WorkflowStep

ROOT = Path(__file__).parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "terraform-root"
ROOT_PLAIN = Path("environments") / "root-plain"
ROOT_ENV = Path("environments") / "root-env"
STAND_IN = FIXTURE / "stand-ins" / "ih-plan"

CI = "terraform-root-ci.yml"
CD = "terraform-root-cd.yml"
DRIFT = "terraform-drift.yml"
CI_JOB = "terraform"
CD_JOB = "apply"

# The self-tests' state manager role, in AWS's example account: the stand-in ih-plan expects exactly this one.
STATE_MANAGER = "arn:aws:iam::123456789012:role/self-test-state-manager"
REPOSITORY = "infrahouse/caller"
PR_NUMBER = "42"
HOOK_VARIABLES = {
    "HOOK_PR_NUMBER": PR_NUMBER,
    "HOOK_BASE_SHA": "b" * 40,
    "HOOK_HEAD_SHA": "c" * 40,
    "HOOK_REPOSITORY": REPOSITORY,
}

CHECK = "Check the pull request and the environment"
DETECT = "Detect the optional targets"
PRE_PLAN = "Pre-plan Hook"
COMMENT = "Post Pre-plan Hook Comment"
PLAN = "Terraform Plan"
PUBLISH = "Publish the plan"
UPLOAD = "Upload Terraform Plan"
UPLOAD_ARTIFACTS = "Upload Hook Artifacts"
DOWNLOAD = "Download Terraform Plan"
INIT = "Terraform Init"
DOWNLOAD_ARTIFACTS = "Download Hook Artifacts"
PRE_APPLY = "Pre-apply Hook"
APPLY = "Terraform Apply"
REMOVE = "Remove Plan"
SMOKE = "Smoke Test"

CI_STEPS = [
    "Checkout",
    CHECK,
    "Configure AWS Credentials",
    "Read the Terraform version",
    "Setup Terraform",
    "Set up Python",
    "Create the job's virtualenv",
    "Setup Python Environment",
    "Code Style Check",
    DETECT,
    "Test",
    INIT,
    "Terraform Validate",
    PRE_PLAN,
    COMMENT,
    PLAN,
    PUBLISH,
    UPLOAD,
    UPLOAD_ARTIFACTS,
]
CD_STEPS = [
    "Checkout",
    CHECK,
    "Configure AWS Credentials",
    "Read the Terraform version",
    "Setup Terraform",
    "Set up Python",
    "Create the job's virtualenv",
    "Setup Python Environment",
    DOWNLOAD,
    INIT,
    "Terraform Validate",
    DETECT,
    DOWNLOAD_ARTIFACTS,
    PRE_APPLY,
    APPLY,
    REMOVE,
    SMOKE,
]


def expected_inputs(session: str, timeout: int) -> Dict[str, dict]:
    """
    The inputs of both workflows, as the Workflow reader gives them.

    :param session: The default role session name.
    :param timeout: The default timeout, in minutes.
    :return: Each input's type and default, or required, by name.
    """
    return {
        "role-arn": {"description": None, "type": "string", "required": True},
        "state-manager-role-arn": {"description": None, "type": "string", "required": True},
        "environment": {"description": None, "type": "string", "required": True},
        "env": {"description": None, "type": "string", "default": ""},
        "working-directory": {"description": None, "type": "string", "default": "."},
        "aws-region": {"description": None, "type": "string", "default": "us-west-1"},
        "role-session-name": {"description": None, "type": "string", "default": session},
        "timeout-minutes": {"description": None, "type": "number", "default": timeout},
        "python-version": {"description": None, "type": "string", "default": "3.14"},
    }


class RootSteps(WorkflowStep):
    """
    One job's steps of a Terraform root workflow, run in a copy of the fixture, with a fake ih-plan whose store is a
    directory: upload copies a file in under its key, download copies it out, remove deletes it.
    """

    FAKE_IH_PLAN = r"""
store="{store}"
if [[ "$1" == publish ]]; then exit 0; fi
[[ "$1" == --aws-assume-role-arn && "$2" == "{role}" ]] || {{ echo "ih-plan: unexpected role in: $*" >&2; exit 2; }}
shift 2
case "$1" in
    upload)
        key="${{2#--key-name=}}"
        mkdir -p "$store/$(dirname "$key")"
        cp "$3" "$store/$key"
        ;;
    download)
        [[ -f "$store/$2" ]] || {{ echo "ih-plan: no $2 in the store" >&2; exit 1; }}
        cp "$store/$2" "$3"
        ;;
    remove)
        [[ -f "$store/$2" ]] || {{ echo "ih-plan: no $2 to remove" >&2; exit 1; }}
        rm "$store/$2"
        ;;
    *)
        echo "ih-plan: unexpected call: $*" >&2
        exit 2
        ;;
esac
"""

    def __init__(self, directory: Path, workflow: str, job: str, store: Path):
        """
        :param directory: The job's directory: the fixture's copy, its runner's RUNNER_TEMP and the stand-ins.
        :param workflow: The shared workflow's file name.
        :param job: The job's ID.
        :param store: The fake ih-plan's store, shared by CI's and CD's jobs.
        """
        directory.mkdir()
        super().__init__(directory, workflow, job)
        self._fixture = directory / "fixture"
        shutil.copytree(FIXTURE, self._fixture, symlinks=False)
        self._runner_temp = directory / "runner-temp"
        self._runner_temp.mkdir()
        self.stand_in("ih-plan", self.FAKE_IH_PLAN.format(store=store, role=STATE_MANAGER))

    # --- Public properties ---

    @property
    def fixture(self) -> Path:
        """The job's copy of the fixture."""
        return self._fixture

    # --- Public methods ---

    def run_in(self, environment: Path, name: str, env: Optional[Dict[str, str]] = None):
        """
        Run a step in one of the fixture's environments, as the job's working-directory.

        :param environment: The environment, relative to the fixture.
        :param name: The step's name.
        :param env: Variables besides the ones every step of the job has.
        :return: The finished process.
        """
        return self.run(
            name,
            env={
                "RUNNER_TEMP": str(self._runner_temp),
                "GITHUB_REPOSITORY": REPOSITORY,
                "PR_NUMBER": PR_NUMBER,
                "STATE_MANAGER_ROLE_ARN": STATE_MANAGER,
                **self.exported,
                **(env or {}),
            },
            cwd=self._fixture / environment,
        )


class Handoff:
    """CI's plan and upload of a fixture environment, then CD's download, hooks, apply and removal, in fresh copies."""

    def __init__(self, tmp_path: Path, environment: Path, env: str):
        """
        :param tmp_path: The test's directory.
        :param environment: The fixture's environment, relative to the fixture.
        :param env: The workflows' env input for it.
        """
        self._environment = environment
        self._env = env
        self._store = tmp_path / "store"
        self._store.mkdir()
        self.ci = RootSteps(tmp_path / "ci", CI, CI_JOB, self._store)
        self.cd = RootSteps(tmp_path / "cd", CD, CD_JOB, self._store)

    # --- Public properties ---

    @property
    def stored(self) -> Dict[str, bytes]:
        """What the fake ih-plan's store holds, by key."""
        return {
            str(path.relative_to(self._store)): path.read_bytes() for path in self._store.rglob("*") if path.is_file()
        }

    # --- Public methods ---

    def ci_step(self, name: str, **env: str):
        """
        Run one of CI's steps, and assert that it succeeds.

        :param name: The step's name.
        :param env: Variables of the step besides the job's.
        """
        self._succeed(self.ci, name, env)

    def cd_step(self, name: str, **env: str):
        """
        Run one of CD's steps, and assert that it succeeds.

        :param name: The step's name.
        :param env: Variables of the step besides the job's.
        """
        self._succeed(self.cd, name, env)

    def run_ci(self):
        """CI's steps that make and store the plan, as CI runs them for this environment."""
        self.ci_step(CHECK, EVENT_NAME="pull_request")
        self.ci_step(DETECT)
        if self.ci.outputs["enabled_pre_plan"] == "true":
            self.ci_step(PRE_PLAN, **HOOK_VARIABLES)
        self.ci_step(PLAN, TF_INPUT="false")
        self.ci_step(UPLOAD)
        if self.ci.outputs["enabled_pre_plan"] == "true":
            self.ci_step(UPLOAD_ARTIFACTS)

    def run_cd(self):
        """CD's steps after the setup, as CD runs them for this environment."""
        self.cd_step(CHECK)
        self.cd_step(DOWNLOAD)
        self.cd_step(INIT)
        self.cd_step(DETECT)
        hooks = self.cd.outputs
        if hooks["enabled_pre_apply"] == "true":
            self.cd_step(DOWNLOAD_ARTIFACTS)
            self.cd_step(PRE_APPLY, **HOOK_VARIABLES)
        self.cd_step(APPLY, TF_INPUT="false")
        has_artifacts = hooks["enabled_pre_plan"] == "true" or hooks["enabled_pre_apply"] == "true"
        self.cd_step(REMOVE, HAS_HOOK_ARTIFACTS=str(has_artifacts).lower())
        if hooks["enabled_smoke"] == "true":
            self.cd_step(SMOKE)

    # --- Private methods ---

    def _succeed(self, steps: RootSteps, name: str, env: Dict[str, str]):
        result = steps.run_in(self._environment, name, {"PLAN_ENV": self._env, **env})
        assert result.returncode == 0, f"{name}:\n{result.stdout}\n{result.stderr}"


class CiStandIn:
    """The fixture's stand-in ih-plan, which the CI self-tests run, called as CI calls it."""

    def __init__(self, tmp_path: Path):
        self._directory = tmp_path
        self._event = tmp_path / "event.json"
        self._event.write_text(f'{{"pull_request": {{"number": {PR_NUMBER}}}}}', encoding="utf-8")
        (tmp_path / "plan.stdout").write_text("Plan: 1 to add, 0 to change, 0 to destroy.\n", encoding="utf-8")
        (tmp_path / "plan.stderr").write_text("", encoding="utf-8")
        (tmp_path / "tf.plan").write_bytes(b"a plan")

    # --- Public methods ---

    def without_pull_request(self):
        """Make the run's event one without a pull request, as a push's."""
        self._event.write_text("{}", encoding="utf-8")

    def run(self, *args: str, **env: str) -> subprocess.CompletedProcess:
        """
        Run the stand-in in the directory of the plan's files.

        :param args: Its arguments.
        :param env: Variables besides the run's.
        :return: The finished process.
        """
        return subprocess.run(
            [str(STAND_IN), *args],
            cwd=self._directory,
            env={
                "PATH": os.environ["PATH"],
                "GITHUB_EVENT_PATH": str(self._event),
                "GITHUB_REPOSITORY": REPOSITORY,
                "RUNNER_TEMP": str(self._directory),
                **env,
            },
            capture_output=True,
            text=True,
            check=False,
        )


@pytest.fixture(name="ci")
def ci_workflow() -> Workflow:
    """terraform-root-ci.yml, parsed."""
    return Workflow.shared(CI)


@pytest.fixture(name="cd")
def cd_workflow() -> Workflow:
    """terraform-root-cd.yml, parsed."""
    return Workflow.shared(CD)


@pytest.fixture(name="self_test")
def self_test_workflow() -> Workflow:
    """self-test.yml, parsed."""
    return Workflow(ROOT / ".github" / "workflows" / "self-test.yml")


def require_terraform():
    """Skip without terraform on a workstation; in a GitHub job, workflow-lint installs it, so a missing one fails."""
    if shutil.which("terraform") is None:
        if os.environ.get("GITHUB_ACTIONS") == "true":
            pytest.fail("terraform isn't on the PATH: workflow-lint's Setup Terraform step must install it")
        pytest.skip("terraform isn't on the PATH")


# --- The interface callers rely on ---


def test_ci_inputs(ci: Workflow):
    """Every input a caller may pass, and its default: a raised 60-minute timeout, Python 3.14, us-west-1."""
    assert ci.inputs == expected_inputs("terraform-ci", 60)


def test_cd_inputs(cd: Workflow):
    """CD's inputs are CI's, with its own session name and a 120-minute timeout."""
    assert cd.inputs == expected_inputs("terraform-cd", 120)


def test_permissions(ci: Workflow, cd: Workflow):
    """CI comments on the pull request; CD only needs the OIDC token and the checkout."""
    assert ci.permissions(CI_JOB) == {"id-token": "write", "contents": "read", "pull-requests": "write"}
    assert cd.permissions(CD_JOB) == {"id-token": "write", "contents": "read"}


@pytest.mark.parametrize("workflow, job, name", [(CI, CI_JOB, "Terraform Plan"), (CD, CD_JOB, "Terraform Apply")])
def test_job(workflow: str, job: str, name: str):
    """One job each, on the self-hosted runners for every caller, in the caller's deployment environment."""
    parsed = Workflow.shared(workflow)
    assert list(parsed.jobs) == [job]
    assert parsed.jobs[job]["name"] == name
    assert parsed.jobs[job]["runs-on"] == ["self-hosted", "Linux", "noble"]
    assert parsed.jobs[job]["environment"] == "${{ inputs.environment }}"
    assert parsed.jobs[job]["timeout-minutes"] == "${{ inputs.timeout-minutes }}"
    assert parsed.jobs[job]["defaults"]["run"] == {
        "shell": "bash",
        "working-directory": "${{ inputs.working-directory }}",
    }
    assert "env" not in parsed.jobs[job]


def test_cd_applies_only_a_merged_pull_request(cd: Workflow):
    """CD's job skips anything but a merged pull request, whatever its caller's condition is."""
    assert cd.condition(CD_JOB) == "github.event.pull_request.merged"


@pytest.mark.parametrize("workflow, job, steps", [(CI, CI_JOB, CI_STEPS), (CD, CD_JOB, CD_STEPS)])
def test_steps(workflow: str, job: str, steps: list):
    """The steps, in order: the setup, then CI's plan and upload, or CD's download, apply and removal."""
    assert [step["name"] for step in Workflow.shared(workflow).jobs[job]["steps"]] == steps


@pytest.mark.parametrize("workflow, job", [(CI, CI_JOB), (CD, CD_JOB)])
def test_inputs_reach_scripts_through_env(workflow: str, job: str):
    """No ${{ }} in a script: inputs and event values reach every run: script through env."""
    for step in Workflow.shared(workflow).jobs[job]["steps"]:
        assert "${{" not in step.get("run", ""), step["name"]


@pytest.mark.parametrize(
    "workflow, job, allowed",
    [(CI, CI_JOB, {PUBLISH, COMMENT}), (CD, CD_JOB, set())],
)
def test_github_token_only_where_used(workflow: str, job: str, allowed: set):
    """The job's token goes to ih-plan publish and the hook comment only: no make target and no CD step gets it."""
    with_token = {
        step["name"] for step in Workflow.shared(workflow).jobs[job]["steps"] if "GITHUB_TOKEN" in step.get("env", {})
    }
    assert with_token == allowed
    for name in allowed:
        assert Workflow.shared(workflow).step(job, name)["env"]["GITHUB_TOKEN"] == "${{ github.token }}"


@pytest.mark.parametrize("workflow, job", [(CI, CI_JOB), (CD, CD_JOB)])
def test_setup_is_the_drift_workflows(workflow: str, job: str):
    """The same pinned actions as the drift workflow, and the same reading of the Terraform version."""
    drift = Workflow.shared(DRIFT)
    parsed = Workflow.shared(workflow)
    for name in ["Checkout", "Configure AWS Credentials", "Setup Terraform", "Set up Python"]:
        assert parsed.step(job, name)["uses"] == drift.step("terraform-drift", name)["uses"], name
    assert parsed.step(job, "Setup Terraform")["with"]["terraform_wrapper"] is False
    assert (
        parsed.step(job, "Read the Terraform version")["run"]
        == drift.step("terraform-drift", "Read the Terraform version")["run"]
    )
    assert parsed.step(job, "Configure AWS Credentials")["if"] == "inputs.role-arn != ''"


# --- The steps' scripts ---


@pytest.mark.parametrize("env, exported", [("", {}), ("staging", {"TF_VAR_environment": "staging"})])
def test_check_sets_tf_var_environment_for_an_env_only(tmp_path: Path, env: str, exported: dict):
    """A service environment sets TF_VAR_environment; without one it stays unset, never set to ""."""
    steps = WorkflowStep(tmp_path, CI, CI_JOB)
    result = steps.run(CHECK, {"EVENT_NAME": "pull_request", "PR_NUMBER": PR_NUMBER, "PLAN_ENV": env})
    assert result.returncode == 0, result.stdout
    assert steps.exported == exported


@pytest.mark.parametrize(
    "event, number, env, message",
    [
        ("push", "", "", "this run is a push event"),
        ("workflow_dispatch", "", "", "this run is a workflow_dispatch event"),
        ("pull_request", "", "", "this run is a pull_request event"),
        ("pull_request", PR_NUMBER, "a/b", "env must be letters"),
        ("pull_request", PR_NUMBER, "$(id)", "env must be letters"),
    ],
)
def test_ci_check_refuses(tmp_path: Path, event: str, number: str, env: str, message: str):
    """CI plans pull requests only, and an env that couldn't be a key's part fails before anything runs."""
    steps = WorkflowStep(tmp_path, CI, CI_JOB)
    result = steps.run(CHECK, {"EVENT_NAME": event, "PR_NUMBER": number, "PLAN_ENV": env})
    assert result.returncode == 1
    assert message in result.stdout
    assert not steps.exported


def test_cd_check_needs_a_pull_request(tmp_path: Path):
    """CD has nothing to apply without a pull request's number."""
    result = WorkflowStep(tmp_path, CD, CD_JOB).run(CHECK, {"PR_NUMBER": "", "PLAN_ENV": ""})
    assert result.returncode == 1
    assert "this run has no pull request" in result.stdout


@pytest.mark.parametrize(
    "workflow, job, targets",
    [(CI, CI_JOB, ["test", "pre-plan"]), (CD, CD_JOB, ["pre-plan", "pre-apply", "smoke"])],
)
def test_detect_finds_the_targets_a_makefile_has(tmp_path: Path, workflow: str, job: str, targets: list):
    """A target the Makefile has is enabled, one it lacks isn't."""
    steps = WorkflowStep(tmp_path, workflow, job)
    (tmp_path / "Makefile").write_text(f"{targets[0]}:\n\t@true\n", encoding="utf-8")
    result = steps.run(DETECT)
    assert result.returncode == 0, result.stdout
    expected = {f"enabled_{target.replace('-', '_')}": str(target == targets[0]).lower() for target in targets}
    assert steps.outputs == expected


def test_detect_fails_on_a_broken_makefile(tmp_path: Path):
    """make -n exits 2 for a broken Makefile too: that fails the step instead of skipping the targets."""
    steps = WorkflowStep(tmp_path, CI, CI_JOB)
    (tmp_path / "Makefile").write_text("include missing.mk\n", encoding="utf-8")
    result = steps.run(DETECT)
    assert result.returncode == 1
    assert "missing.mk" in result.stdout


@pytest.mark.parametrize("env, key", [("", "plans/42.plan"), ("production", "plans/production/42.plan")])
def test_upload_key(tmp_path: Path, env: str, key: str):
    """The plan's key: plans/<pull request>.plan, as the terraform_aws callers' was, or plans/<env>/... ."""
    steps = WorkflowStep(tmp_path, CI, CI_JOB)
    steps.stand_in("ih-plan")
    result = steps.run(UPLOAD, {"STATE_MANAGER_ROLE_ARN": STATE_MANAGER, "PR_NUMBER": PR_NUMBER, "PLAN_ENV": env})
    assert result.returncode == 0, result.stderr
    assert steps.calls("ih-plan") == [f"--aws-assume-role-arn {STATE_MANAGER} upload --key-name={key} tf.plan"]


def test_publish(tmp_path: Path):
    """The plan's comment: ih-plan publish with the repository, the pull request and terraform's two files."""
    steps = WorkflowStep(tmp_path, CI, CI_JOB)
    steps.stand_in("ih-plan")
    result = steps.run(PUBLISH, {"GITHUB_REPOSITORY": REPOSITORY, "PR_NUMBER": PR_NUMBER, "GITHUB_TOKEN": "t"})
    assert result.returncode == 0, result.stderr
    assert steps.calls("ih-plan") == [f"publish {REPOSITORY} {PR_NUMBER} plan.stdout plan.stderr"]


def test_plan_removes_an_earlier_jobs_files(tmp_path: Path):
    """The runners are reused: a tf.plan or plan.stdout left by an earlier job is gone before make plan runs."""
    steps = WorkflowStep(tmp_path, CI, CI_JOB)
    steps.stand_in("make")
    for name in ["tf.plan", "plan.stdout", "plan.stderr"]:
        (tmp_path / name).write_text("stale", encoding="utf-8")
    result = steps.run(PLAN)
    assert result.returncode == 0, result.stderr
    assert steps.calls("make") == ["plan"]
    assert not any((tmp_path / name).exists() for name in ["tf.plan", "plan.stdout", "plan.stderr"])


@pytest.mark.parametrize("has_artifacts, removed", [("false", 1), ("true", 2)])
def test_remove(tmp_path: Path, has_artifacts: str, removed: int):
    """CD removes the plan, and the hook artifacts too where CI could have stored them."""
    steps = WorkflowStep(tmp_path, CD, CD_JOB)
    steps.stand_in("ih-plan")
    result = steps.run(
        REMOVE,
        {
            "STATE_MANAGER_ROLE_ARN": STATE_MANAGER,
            "PR_NUMBER": PR_NUMBER,
            "PLAN_ENV": "staging",
            "HAS_HOOK_ARTIFACTS": has_artifacts,
        },
    )
    assert result.returncode == 0, result.stderr
    expected = [
        f"--aws-assume-role-arn {STATE_MANAGER} remove plans/staging/42.plan",
        f"--aws-assume-role-arn {STATE_MANAGER} remove plans/staging/42.hook-artifacts.tar.gz",
    ]
    assert steps.calls("ih-plan") == expected[:removed]


class TestHookComment:
    """CI's step that posts the pre-plan hook's comment.md, run with a stand-in gh."""

    MARKER = "<!-- service-repo-hook:staging -->"

    @staticmethod
    def run(tmp_path: Path, existing: str = "") -> WorkflowStep:
        """
        Run the step with a stand-in gh that answers the comment search with ``existing``.

        :param tmp_path: The step's directory.
        :param existing: The ID of this environment's comment from an earlier run, or none.
        :return: The step, with gh's calls.
        """
        steps = WorkflowStep(tmp_path, CI, CI_JOB)
        steps.stand_in("gh", f'if [[ "$*" == *--paginate* ]]; then echo "{existing}"; fi')
        (tmp_path / "runner-temp").mkdir()
        steps.last = steps.run(  # type: ignore[attr-defined]
            COMMENT,
            {
                "GITHUB_TOKEN": "t",
                "COMMENT_MARKER": TestHookComment.MARKER,
                "PR_NUMBER": PR_NUMBER,
                "GITHUB_REPOSITORY": REPOSITORY,
                "GITHUB_SERVER_URL": "https://github.com",
                "GITHUB_RUN_ID": "1",
                "GITHUB_RUN_ATTEMPT": "1",
                "RUNNER_TEMP": str(tmp_path / "runner-temp"),
            },
        )
        return steps

    def test_nothing_to_post(self, tmp_path: Path):
        """Without hook-artifacts/comment.md, nothing is posted."""
        steps = self.run(tmp_path)
        assert steps.last.returncode == 0  # type: ignore[attr-defined]
        assert steps.calls("gh") == []

    def test_posts_a_new_comment(self, tmp_path: Path):
        """The first run posts the comment, behind this environment's marker."""
        (tmp_path / "hook-artifacts").mkdir()
        (tmp_path / "hook-artifacts" / "comment.md").write_text("migrations to review\n", encoding="utf-8")
        steps = self.run(tmp_path)
        assert steps.last.returncode == 0, steps.last.stderr  # type: ignore[attr-defined]
        assert steps.calls("gh")[-1].startswith(f"api --method POST repos/{REPOSITORY}/issues/{PR_NUMBER}/comments")
        body = (tmp_path / "runner-temp" / "hook-comment.json").read_text(encoding="utf-8")
        assert self.MARKER in body and "migrations to review" in body

    def test_updates_the_earlier_comment(self, tmp_path: Path):
        """A later run updates its environment's comment instead of adding one."""
        (tmp_path / "hook-artifacts").mkdir()
        (tmp_path / "hook-artifacts" / "comment.md").write_text("again\n", encoding="utf-8")
        steps = self.run(tmp_path, existing="1234")
        assert steps.last.returncode == 0, steps.last.stderr  # type: ignore[attr-defined]
        assert steps.calls("gh")[-1].startswith(f"api --method PATCH repos/{REPOSITORY}/issues/comments/1234")


# --- The handoff from CI to CD ---


def test_handoff_service_environment(tmp_path: Path):
    """
    CI plans root-env and stores the plan and the pre-plan hook's artifacts under plans/root-env/42; CD, in a fresh
    checkout, downloads exactly that plan, restores the artifacts for the pre-apply hook, applies, removes both and runs
    the smoke test.
    """
    require_terraform()
    handoff = Handoff(tmp_path, ROOT_ENV, "root-env")
    handoff.run_ci()
    stored = handoff.stored
    assert sorted(stored) == ["plans/root-env/42.hook-artifacts.tar.gz", "plans/root-env/42.plan"]
    ci_plan = (handoff.ci.fixture / ROOT_ENV / "tf.plan").read_bytes()
    assert stored["plans/root-env/42.plan"] == ci_plan
    with tarfile.open(tmp_path / "store" / "plans" / "root-env" / "42.hook-artifacts.tar.gz") as artifacts:
        assert "./reviewed.txt" in artifacts.getnames()

    handoff.run_cd()
    assert (handoff.cd.fixture / ROOT_ENV / "tf.plan").read_bytes() == ci_plan
    assert handoff.stored == {}
    state = (handoff.cd.fixture / ROOT_ENV / "terraform.tfstate").read_text(encoding="utf-8")
    assert '"type": "terraform_data"' in state and '"value": "configured"' in state


def test_handoff_terraform_aws_root(tmp_path: Path):
    """A root without env: the plan's key is plans/42.plan, there are no hooks, and CD applies it."""
    require_terraform()
    handoff = Handoff(tmp_path, ROOT_PLAIN, "")
    handoff.run_ci()
    assert list(handoff.stored) == ["plans/42.plan"]
    handoff.run_cd()
    assert handoff.stored == {}
    assert (handoff.cd.fixture / ROOT_PLAIN / "terraform.tfstate").exists()


def test_cd_applies_nothing_without_a_stored_plan(tmp_path: Path):
    """CD's download fails when CI stored no plan for the pull request, before anything is applied."""
    handoff = Handoff(tmp_path, ROOT_PLAIN, "")
    handoff.cd_step(CHECK)
    result = handoff.cd.run_in(ROOT_PLAIN, DOWNLOAD, {"PLAN_ENV": ""})
    assert result.returncode == 1
    assert "no plans/42.plan in the store" in result.stderr
    assert not (handoff.cd.fixture / ROOT_PLAIN / "tf.plan").exists()


def test_cd_never_applies_a_tf_plan_left_on_the_runner(tmp_path: Path):
    """A tf.plan an earlier job left is removed before the download, so a failed download leaves none to apply."""
    handoff = Handoff(tmp_path, ROOT_PLAIN, "")
    left = handoff.cd.fixture / ROOT_PLAIN / "tf.plan"
    left.write_bytes(b"an earlier job's plan")
    result = handoff.cd.run_in(ROOT_PLAIN, DOWNLOAD, {"PLAN_ENV": ""})
    assert result.returncode == 1
    assert not left.exists()


# --- The CI self-tests' stand-in ih-plan ---


@pytest.mark.parametrize("env", ["", "root-env"])
def test_stand_in_accepts_what_ci_calls(tmp_path: Path, env: str):
    """publish with the token, then upload of the plan under this environment's key, without it."""
    stand_in = CiStandIn(tmp_path)
    environment = {"TF_VAR_environment": env} if env else {}
    publish = stand_in.run("publish", REPOSITORY, PR_NUMBER, "plan.stdout", "plan.stderr", GITHUB_TOKEN="t")
    assert publish.returncode == 0, publish.stderr
    key = f"plans/{env + '/' if env else ''}{PR_NUMBER}.plan"
    upload = stand_in.run(
        "--aws-assume-role-arn", STATE_MANAGER, "upload", f"--key-name={key}", "tf.plan", **environment
    )
    assert upload.returncode == 0, upload.stderr
    assert "nothing uploaded" in upload.stdout


@pytest.mark.parametrize(
    "args, env, message",
    [
        (["publish", REPOSITORY, PR_NUMBER, "plan.stdout", "plan.stderr"], {}, "publish has no GITHUB_TOKEN"),
        (["publish", "other/repo", PR_NUMBER, "plan.stdout", "plan.stderr"], {"GITHUB_TOKEN": "t"}, "published to"),
        (["publish", REPOSITORY, "7", "plan.stdout", "plan.stderr"], {"GITHUB_TOKEN": "t"}, "on pull request '7'"),
        (
            ["--aws-assume-role-arn", STATE_MANAGER, "upload", "--key-name=plans/42.plan", "tf.plan"],
            {"GITHUB_TOKEN": "t"},
            "upload has GITHUB_TOKEN",
        ),
        (
            [
                "--aws-assume-role-arn",
                "arn:aws:iam::123456789012:role/other",
                "upload",
                "--key-name=plans/42.plan",
                "x",
            ],
            {},
            "assumed",
        ),
        (
            ["--aws-assume-role-arn", STATE_MANAGER, "upload", "--key-name=plans/staging/42.plan", "tf.plan"],
            {},
            "the key 'plans/staging/42.plan'",
        ),
        (
            ["--aws-assume-role-arn", STATE_MANAGER, "upload", "--key-name=plans/42.plan", "tf.plan"],
            {"AWS_ACCESS_KEY_ID": "AKIA"},
            "AWS_ACCESS_KEY_ID is set",
        ),
        (["--aws-assume-role-arn", STATE_MANAGER, "download", "plans/42.plan", "tf.plan"], {}, "expected"),
        (["has-changes", "tf.plan"], {}, "doesn't call"),
    ],
)
def test_stand_in_refuses(tmp_path: Path, args: list, env: dict, message: str):
    """A call CI must not make, or makes wrongly, fails the self-test."""
    result = CiStandIn(tmp_path).run(*args, **env)
    assert result.returncode == 1
    assert message in result.stderr


def test_stand_in_needs_a_pull_request(tmp_path: Path):
    """Without a pull request in the event, there is no key to check."""
    stand_in = CiStandIn(tmp_path)
    stand_in.without_pull_request()
    result = stand_in.run("publish", REPOSITORY, PR_NUMBER, "plan.stdout", "plan.stderr", GITHUB_TOKEN="t")
    assert result.returncode == 1
    assert "has no pull request" in result.stderr


# --- The self-tests ---


@pytest.mark.parametrize(
    "job, workflow, env, environment",
    [
        ("root-ci", CI, None, ROOT_PLAIN),
        ("root-ci-env", CI, "root-env", ROOT_ENV),
        ("root-cd", CD, "root-env", ROOT_ENV),
    ],
)
def test_self_test_calls(self_test: Workflow, job: str, workflow: str, env: Optional[str], environment: Path):
    """
    Each self-test calls the workflow at the commit under test, without a role or a deployment environment, with the
    stand-in's state manager role, on the fixture's environment.
    """
    self_test.assert_calls(job, workflow)
    inputs = self_test.jobs[job]["with"]
    assert inputs["role-arn"] == ""
    assert inputs["environment"] == ""
    assert inputs["state-manager-role-arn"] == STATE_MANAGER
    assert inputs.get("env") == env
    assert inputs["working-directory"] == str(Path("tests/fixtures/terraform-root") / environment)
    assert (ROOT / inputs["working-directory"] / "Makefile").exists()


def test_stand_in_knows_the_self_tests_role():
    """The stand-in expects the role the self-tests pass."""
    assert f'STATE_MANAGER_ROLE_ARN="{STATE_MANAGER}"' in STAND_IN.read_text(encoding="utf-8")


@pytest.mark.parametrize("job", ["root-ci", "root-ci-env"])
def test_ci_self_tests_run_on_pull_requests(self_test: Workflow, job: str):
    """CI stores the plan under the pull request's number, so its self-tests run on pull requests only."""
    assert self_test.condition(job) == "github.event_name == 'pull_request'"


class TestApplySkipped:
    """root-cd-skipped, which fails unless CD's apply was skipped, run with a stand-in gh."""

    @staticmethod
    def run(tmp_path: Path, conclusion: str) -> subprocess.CompletedProcess:
        """
        Run the check's step with a stand-in gh that answers with the apply's conclusion.

        :param tmp_path: The step's directory.
        :param conclusion: What gh answers.
        :return: The finished process.
        """
        self_test = Workflow(ROOT / ".github" / "workflows" / "self-test.yml")
        step = self_test.step("root-cd-skipped", "Check that the apply was skipped")
        stand_in = tmp_path / "bin" / "gh"
        stand_in.parent.mkdir()
        stand_in.write_text(f"#!/usr/bin/env bash\necho '{conclusion}'\n", encoding="utf-8")
        stand_in.chmod(0o755)
        script = tmp_path / "step.sh"
        script.write_text(step["run"], encoding="utf-8")
        return subprocess.run(
            ["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)],
            env={
                "PATH": f"{stand_in.parent}:{os.environ['PATH']}",
                "JOBS": "jobs",
                "EXPECTED": step["env"]["EXPECTED"],
            },
            capture_output=True,
            text=True,
            check=False,
        )

    def test_expects_the_apply(self, self_test: Workflow):
        """It checks CD's one job, by the name its check has."""
        step = self_test.step("root-cd-skipped", "Check that the apply was skipped")
        assert step["env"]["EXPECTED"] == f"root-cd / {Workflow.shared(CD).jobs[CD_JOB]['name']}"
        assert self_test.jobs["root-cd-skipped"]["needs"] == ["root-cd"]

    @pytest.mark.parametrize("conclusion, returncode", [("skipped", 0), ("success", 1), ("failure", 1), ("", 1)])
    def test_passes_only_when_skipped(self, tmp_path: Path, conclusion: str, returncode: int):
        """Anything but skipped fails it: an apply that ran here would be a CD self-test that applied."""
        assert self.run(tmp_path, conclusion).returncode == returncode


def test_readme_documents_both(ci: Workflow, cd: Workflow):
    """README.md has a section for each workflow, with a caller that calls it at v1 and grants what it asks for."""
    for workflow, job in [(ci, CI_JOB), (cd, CD_JOB)]:
        caller = workflow.readme_caller
        (caller_job,) = caller["jobs"].values()
        assert re.fullmatch(r"infrahouse/workflows/\.github/workflows/terraform-root-c[id]\.yml@v1", caller_job["uses"])
        assert Workflow.grants(caller["permissions"], workflow.permissions(job))
