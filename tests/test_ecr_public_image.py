"""
Tests of ecr-public-image.yml, which replaces terraform-aws-github-backup's container-CD.yml and
terraform-aws-openvpn's portal-CD.yaml, its two callers in README.md, and its self-test.

The self-test builds the fixture's image without a role, so the login and the push are skipped. What a green run
can't show is checked here: the interface, that the role comes after the build, and the build's and the push's
scripts, run with a stand-in ``docker`` and ``git``: the tags, with and without a git tag at the commit.
"""

from pathlib import Path

import pytest

from test_module_templates import README, ROOT, Workflow
from workflow_step import WorkflowStep

ECR_PUBLIC_IMAGE = "ecr-public-image.yml"
FIXTURE = ROOT / "tests" / "fixtures" / "ecr-public-image"
REGISTRY = "public.ecr.aws/infrahouse"
SHA = "0123456789abcdef0123456789abcdef01234567"
STEPS = ["Checkout", "Build the image", "Configure AWS Credentials", "Login to Amazon ECR Public", "Push the image"]
PUSH_STEPS = STEPS[2:]


class ImageStep(WorkflowStep):
    """ecr-public-image.yml's job, with a docker that only logs, and a git that knows the commit's tags."""

    def __init__(self, directory: Path):
        super().__init__(directory, ECR_PUBLIC_IMAGE, "image")
        self.stand_in("docker")

    # --- Public methods ---

    def tags_at_commit(self, *tags: str):
        """
        Put a git on the PATH that answers ``git tag --points-at`` with tags, and fails anything else.

        :param tags: The tags at the commit, in git's order; none by default.
        """
        lines = "\n".join(tags)
        self.stand_in(
            "git",
            f'[ "$*" = "tag --points-at {SHA}" ] || exit 1\n[ -z "{lines}" ] || printf "%s\\n" "{lines}"',
        )


@pytest.fixture(name="step")
def fixture_step(tmp_path: Path) -> ImageStep:
    """The job's steps, in the test's directory."""
    return ImageStep(tmp_path)


# --- The workflow ---


def test_is_a_reusable_workflow_only():
    """It runs only when a repository calls it."""
    assert list(Workflow.shared(ECR_PUBLIC_IMAGE).triggers) == ["workflow_call"]


def test_inputs():
    """The directory, the image and the role, all required: an empty role is the self-test's, said out loud."""
    assert Workflow.shared(ECR_PUBLIC_IMAGE).inputs == {
        "context": {"description": None, "type": "string", "required": True},
        "image": {"description": None, "type": "string", "required": True},
        "role-arn": {"description": None, "type": "string", "required": True},
    }


def test_reads_no_secret():
    """The role comes from the job's OIDC token."""
    assert "secrets" not in Workflow.shared(ECR_PUBLIC_IMAGE).triggers["workflow_call"]
    assert "secrets." not in (ROOT / ".github" / "workflows" / ECR_PUBLIC_IMAGE).read_text(encoding="utf-8")


def test_permissions():
    """The OIDC token for the role, and reading the repository, as the workflows it replaces."""
    assert Workflow.shared(ECR_PUBLIC_IMAGE).permissions("image") == {"id-token": "write", "contents": "read"}


def test_job():
    """One job, named as the callers' were, on GitHub's runners, as before."""
    workflow = Workflow.shared(ECR_PUBLIC_IMAGE)
    assert list(workflow.jobs) == ["image"]
    assert workflow.jobs["image"]["name"] == "Build and Push Image"
    assert workflow.jobs["image"]["runs-on"] == "ubuntu-latest"
    assert workflow.document["env"] == {"REGISTRY": REGISTRY}


def test_steps_in_order():
    """The build first, so it has no AWS credentials; the role, the login and the push after it."""
    assert [step["name"] for step in Workflow.shared(ECR_PUBLIC_IMAGE).jobs["image"]["steps"]] == STEPS


def test_checkout_has_the_tags():
    """The whole history and its tags, for the build's git tag; no token kept in git's configuration."""
    assert Workflow.shared(ECR_PUBLIC_IMAGE).step("image", "Checkout")["with"] == {
        "fetch-depth": 0,
        "fetch-tags": True,
        "persist-credentials": False,
    }


def test_build_runs_in_the_context():
    """In the caller's directory, with the image through env: no expression in the script."""
    step = Workflow.shared(ECR_PUBLIC_IMAGE).step("image", "Build the image")
    assert step["working-directory"] == "${{ inputs.context }}"
    assert step["env"] == {"IMAGE": "${{ inputs.image }}"}
    assert "${{" not in step["run"]


@pytest.mark.parametrize("name", PUSH_STEPS)
def test_push_only_with_a_role(name: str):
    """The role, the login and the push are skipped when role-arn is empty: the self-test builds only."""
    assert Workflow.shared(ECR_PUBLIC_IMAGE).step("image", name)["if"] == "inputs.role-arn != ''"


def test_role():
    """The caller's role, in us-east-1, ECR Public's only region, with the workflow's name as the session's."""
    step = Workflow.shared(ECR_PUBLIC_IMAGE).step("image", "Configure AWS Credentials")
    assert step["uses"].startswith("aws-actions/configure-aws-credentials@")
    assert step["with"] == {
        "role-to-assume": "${{ inputs.role-arn }}",
        "role-session-name": "ecr-public-image",
        "aws-region": "us-east-1",
    }


def test_login_is_public():
    """amazon-ecr-login for ECR Public, as both callers logged in."""
    step = Workflow.shared(ECR_PUBLIC_IMAGE).step("image", "Login to Amazon ECR Public")
    assert step["uses"].startswith("aws-actions/amazon-ecr-login@")
    assert step["with"] == {"registry-type": "public"}


def test_push_reads_the_builds_tags():
    """The push gets the image and the build's tags through env."""
    step = Workflow.shared(ECR_PUBLIC_IMAGE).step("image", "Push the image")
    assert step["env"] == {"IMAGE": "${{ inputs.image }}", "TAGS": "${{ steps.build.outputs.tags }}"}
    assert "${{" not in step["run"]


# --- The build and the push, with a stand-in docker and git ---


def test_build_without_a_git_tag(step: ImageStep):
    """latest, the SHA and the short SHA, in one build of the context."""
    step.tags_at_commit()
    result = step.run("Build the image", {"GITHUB_SHA": SHA, "IMAGE": "github-backup", "REGISTRY": REGISTRY})
    assert result.returncode == 0, result.stdout + result.stderr
    image = f"{REGISTRY}/github-backup"
    assert step.calls("docker") == [f"build --tag {image}:latest --tag {image}:{SHA} --tag {image}:{SHA[:7]} ."]
    assert step.outputs == {"tags": f"latest {SHA} {SHA[:7]}"}


def test_build_with_a_git_tag(step: ImageStep):
    """A tag at the commit is the fourth image tag; with two, the first, as github-backup's took."""
    step.tags_at_commit("1.4.0", "v1.4.0")
    result = step.run("Build the image", {"GITHUB_SHA": SHA, "IMAGE": "openvpn-portal", "REGISTRY": REGISTRY})
    assert result.returncode == 0, result.stdout + result.stderr
    image = f"{REGISTRY}/openvpn-portal"
    assert step.calls("docker") == [
        f"build --tag {image}:latest --tag {image}:{SHA} --tag {image}:{SHA[:7]} --tag {image}:1.4.0 ."
    ]
    assert step.outputs == {"tags": f"latest {SHA} {SHA[:7]} 1.4.0"}


def test_build_fails_with_docker(step: ImageStep):
    """A failed build fails the step, and leaves no tags for a push."""
    step.tags_at_commit()
    step.stand_in("docker", "exit 1")
    result = step.run("Build the image", {"GITHUB_SHA": SHA, "IMAGE": "github-backup", "REGISTRY": REGISTRY})
    assert result.returncode == 1
    assert not step.outputs


def test_push_every_tag(step: ImageStep):
    """Each of the build's tags, one push each."""
    tags = f"latest {SHA} {SHA[:7]} 1.4.0"
    result = step.run("Push the image", {"IMAGE": "github-backup", "TAGS": tags, "REGISTRY": REGISTRY})
    assert result.returncode == 0, result.stdout + result.stderr
    assert step.calls("docker") == [f"push {REGISTRY}/github-backup:{tag}" for tag in tags.split()]


def test_push_stops_at_a_failure(step: ImageStep):
    """A failed push fails the step; the tags after it aren't pushed."""
    step.stand_in("docker", "exit 1")
    result = step.run("Push the image", {"IMAGE": "github-backup", "TAGS": "latest abc", "REGISTRY": REGISTRY})
    assert result.returncode == 1
    assert step.calls("docker") == [f"push {REGISTRY}/github-backup:latest"]


# --- The callers in README.md ---


def test_readme_has_both_callers():
    """github-backup's, then openvpn's."""
    assert len(Workflow.shared(ECR_PUBLIC_IMAGE).readme_blocks) == 2


@pytest.mark.parametrize(
    "index, context, image, repository",
    [
        (0, "container", "github-backup", "terraform-aws-github-backup"),
        (1, "portal", "openvpn-portal", "terraform-aws-openvpn"),
    ],
    ids=["github-backup", "openvpn"],
)
def test_readme_callers(index: int, context: str, image: str, repository: str):
    """Each its directory, image and registry role, granting what the workflow asks for."""
    caller = Workflow.shared(ECR_PUBLIC_IMAGE).readme_blocks[index]
    assert caller["permissions"] == {"id-token": "write", "contents": "read"}
    assert caller["jobs"] == {
        "build-and-push-image": {
            "uses": f"infrahouse/workflows/.github/workflows/{ECR_PUBLIC_IMAGE}@v1",
            "with": {
                "context": context,
                "image": image,
                "role-arn": f"arn:aws:iam::493370826424:role/ih-tf-{repository}-github",
            },
        }
    }


def test_readme_callers_triggers():
    """On a push to main; github-backup's only when its container changes, as before."""
    github_backup, openvpn = Workflow.shared(ECR_PUBLIC_IMAGE).readme_blocks
    assert github_backup[True] == {"push": {"branches": ["main"], "paths": ["container/**"]}}
    assert openvpn[True] == {"push": {"branches": ["main"]}}


def test_readme_lists_the_workflow():
    """It has a row in the README's table of workflows."""
    assert f"| [`{ECR_PUBLIC_IMAGE}`](#" in README.read_text(encoding="utf-8")


# --- The self-test ---


def test_self_test(self_test: Workflow):
    """At the commit under test, on the fixture, with no role: built, not pushed."""
    self_test.assert_calls("ecr-public-image", ECR_PUBLIC_IMAGE)
    assert self_test.jobs["ecr-public-image"]["with"] == {
        "context": "tests/fixtures/ecr-public-image",
        "image": "self-test",
        "role-arn": "",
    }


def test_fixture_pulls_nothing():
    """An image from scratch: the build needs no registry, and no base image to update."""
    lines = (FIXTURE / "Dockerfile").read_text(encoding="utf-8").splitlines()
    assert [line for line in lines if line.startswith("FROM ")] == ["FROM scratch"]
