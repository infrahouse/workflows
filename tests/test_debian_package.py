"""
Tests of debian-package.yml, which replaces the CD of puppet-code, infrahouse-puppet-data and osv-scanner and
puppet-code's CI, its four callers in README.md, its two self-tests, and the self-test fixture.

The self-tests build the fixture's package, once without publishing and once for two codenames into the fixture's
stand-in ih-s3-reprepro. What a green run can't show is checked here: the interface, that the workflow asks for no
permissions, the order of the steps (the role last), the publish step's script against the stand-in and against a
logging one (several packages, none), what the stand-in rejects, and the fixture's ``make package``.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

from test_module_templates import README, ROOT, WORKING_DIRECTORY, Workflow
from workflow_step import WorkflowStep

DEBIAN_PACKAGE = "debian-package.yml"
FIXTURE = ROOT / "tests" / "fixtures" / "debian-package"
STAND_IN = FIXTURE / "bin" / "ih-s3-reprepro"
GLOB = "build/debian-package-fixture_*.deb"
PUBLISH = "Publish Debian package"
STEPS = [
    "Checkout",
    "Install InfraHouse APT repository",
    "Install the build dependencies",
    "Install the publishing tools",
    "Build package",
    "Configure AWS Credentials",
    PUBLISH,
]
REGISTRY_ROLE = "arn:aws:iam::493370826424:role/ih-tf-{}-github"


class PackageStep(WorkflowStep):
    """debian-package.yml's job, with built packages in build/."""

    def __init__(self, directory: Path):
        super().__init__(directory, DEBIAN_PACKAGE, "package")

    # --- Public methods ---

    def built(self, codename: str, name: str = "debian-package-fixture_0.1.0~{}_all.deb") -> Path:
        """
        Write a package where the fixture's ``make package`` writes it: an ar archive, as a .deb is.

        :param codename: The codename it was built for.
        :param name: Its file name, with ``{}`` for the codename.
        :return: Its path.
        """
        package = self.directory / "build" / name.format(codename)
        package.parent.mkdir(exist_ok=True)
        package.write_bytes(b"!<arch>\ndebian-binary   0           0     0     100644  4         `\n2.0\n")
        return package

    def with_fixture_stand_in(self):
        """Put the fixture's stand-in ih-s3-reprepro first on the PATH, as the fixture's ``make package`` does."""
        shutil.copy(STAND_IN, self.directory / "bin" / "ih-s3-reprepro")

    def publish(self, codename: str, **env: str) -> subprocess.CompletedProcess:
        """
        Run the publish step, as a job of a codename runs it with the default region and the self-tests' glob.

        :param codename: The job's codename.
        :param env: Variables that replace or add to the step's.
        :return: The finished process.
        """
        return self.run(PUBLISH, {"AWS_REGION": "us-west-1", "CODENAME": codename, "PACKAGE": GLOB, **env})


@pytest.fixture(name="step")
def fixture_step(tmp_path: Path) -> PackageStep:
    """The job's steps, in the test's directory."""
    return PackageStep(tmp_path)


# --- The workflow ---


def test_is_a_reusable_workflow_only():
    """It runs only when a repository calls it."""
    assert list(Workflow.shared(DEBIAN_PACKAGE).triggers) == ["workflow_call"]


def test_inputs():
    """The package, required; one codename, publishing, and the buckets' region by default; no role by default."""
    assert Workflow.shared(DEBIAN_PACKAGE).inputs == {
        "package": {"description": None, "type": "string", "required": True},
        "codenames": {"description": None, "type": "string", "default": '["noble"]'},
        "publish": {"description": None, "type": "boolean", "default": True},
        "role-arn": {"description": None, "type": "string", "default": ""},
        "aws-region": {"description": None, "type": "string", "default": "us-west-1"},
        "working-directory": WORKING_DIRECTORY,
    }


def test_reads_no_secret():
    """The role comes from the job's OIDC token, and the region is an input now, not the callers' secret."""
    assert "secrets" not in Workflow.shared(DEBIAN_PACKAGE).triggers["workflow_call"]
    assert "secrets." not in (ROOT / ".github" / "workflows" / DEBIAN_PACKAGE).read_text(encoding="utf-8")


def test_asks_for_no_permissions():
    """Neither the workflow nor its job: puppet-code's CI, which only builds, grants no OIDC token."""
    workflow = Workflow.shared(DEBIAN_PACKAGE)
    assert "permissions" not in workflow.document
    assert workflow.permissions("package") is None


def test_job():
    """One job per codename, named by it, on ubuntu-24.04 as before, in the Makefile's directory."""
    workflow = Workflow.shared(DEBIAN_PACKAGE)
    assert list(workflow.jobs) == ["package"]
    job = workflow.jobs["package"]
    assert job["name"] == "Debian package (${{ matrix.codename }})"
    assert job["runs-on"] == "ubuntu-24.04"
    assert job["strategy"] == {"matrix": {"codename": "${{ fromJSON(inputs.codenames) }}"}}
    assert job["defaults"] == {"run": {"working-directory": "${{ inputs.working-directory }}"}}
    assert "env" not in job


def test_steps_in_order():
    """Install and build first; the role last, right before the publish, so no build step has AWS credentials."""
    assert [step["name"] for step in Workflow.shared(DEBIAN_PACKAGE).jobs["package"]["steps"]] == STEPS


@pytest.mark.parametrize(
    "name, command",
    [
        ("Install InfraHouse APT repository", "sudo make install-infrahouse-repo"),
        ("Install the build dependencies", "sudo make bootstrap"),
        ("Install the publishing tools", "sudo apt-get -y install infrahouse-toolkit reprepro gpg s3fs"),
    ],
)
def test_install_steps(name: str, command: str):
    """Each one command, as root, with no expression and no variables of its own."""
    assert Workflow.shared(DEBIAN_PACKAGE).step("package", name) == {"name": name, "run": command}


def test_build_for_the_codename():
    """`make package`, with the job's codename as OS_VERSION, through env."""
    assert Workflow.shared(DEBIAN_PACKAGE).step("package", "Build package") == {
        "name": "Build package",
        "env": {"OS_VERSION": "${{ matrix.codename }}"},
        "run": "make package",
    }


def test_checkout_keeps_no_token():
    """Nothing after the checkout needs the job's token in git's configuration."""
    assert Workflow.shared(DEBIAN_PACKAGE).step("package", "Checkout")["with"] == {"persist-credentials": False}


def test_role_only_to_publish():
    """Assumed only when publishing with a role, with the workflow's name as the session's, in the input's region."""
    step = Workflow.shared(DEBIAN_PACKAGE).step("package", "Configure AWS Credentials")
    assert step["if"] == "inputs.publish && inputs.role-arn != ''"
    assert step["uses"].startswith("aws-actions/configure-aws-credentials@")
    assert step["with"] == {
        "role-to-assume": "${{ inputs.role-arn }}",
        "role-session-name": "debian-package",
        "aws-region": "${{ inputs.aws-region }}",
    }


def test_publish_only_when_asked():
    """Skipped with publish false; the inputs reach the script through env."""
    step = Workflow.shared(DEBIAN_PACKAGE).step("package", PUBLISH)
    assert step["if"] == "inputs.publish"
    assert step["env"] == {
        "AWS_REGION": "${{ inputs.aws-region }}",
        "CODENAME": "${{ matrix.codename }}",
        "PACKAGE": "${{ inputs.package }}",
    }
    assert "${{" not in step["run"]


# --- The publish step, with the fixture's stand-in ---


@pytest.mark.parametrize("codename", ["jammy", "noble"])
def test_publish_into_the_stand_in(step: PackageStep, codename: str):
    """The step's call is the one the stand-in accepts: the self-test's publish job is green with it."""
    step.with_fixture_stand_in()
    step.built(codename)
    result = step.publish(codename)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ih-s3-reprepro stand-in: nothing published" in result.stdout


@pytest.mark.parametrize(
    "env, error",
    [
        ({"AWS_REGION": "us-east-1"}, "expected '--aws-region us-west-1"),
        ({"CODENAME": "jammy"}, "expected the package built for jammy"),
        ({"AWS_ACCESS_KEY_ID": "AKIA-fake"}, "AWS_ACCESS_KEY_ID is set"),
    ],
    ids=["another-region", "another-codename", "credentials"],
)
def test_stand_in_rejects(step: PackageStep, env: dict, error: str):
    """Another region, a package built for another codename, or AWS credentials in a job without a role."""
    step.with_fixture_stand_in()
    step.built("noble")
    result = step.publish("noble", **env)
    assert result.returncode == 1
    assert error in result.stderr


def test_stand_in_rejects_a_file_that_isnt_a_package(step: PackageStep):
    """The package must be an ar archive, as dpkg-deb builds it."""
    step.with_fixture_stand_in()
    step.built("noble").write_text("not a package", encoding="utf-8")
    result = step.publish("noble")
    assert result.returncode == 1
    assert "isn't a Debian package" in result.stderr


# --- The publish step, with a stand-in that logs ---


def test_publish_every_matching_package(step: PackageStep):
    """Every file the glob matches, in one call: the region, the codename's bucket and secrets, includedeb."""
    step.stand_in("ih-s3-reprepro")
    first = step.built("noble", "debian-package-fixture_0.1.0~{}_all.deb")
    second = step.built("noble", "debian-package-fixture_0.1.1~{}_all.deb")
    result = step.publish("noble")
    assert result.returncode == 0, result.stdout + result.stderr
    assert step.calls("ih-s3-reprepro") == [
        "--aws-region us-west-1 --bucket infrahouse-release-noble --gpg-key-secret-id packager-key-noble"
        " --gpg-passphrase-secret-id packager-passphrase-noble includedeb noble"
        f" build/{first.name} build/{second.name}"
    ]


def test_publish_fails_without_a_package(step: PackageStep):
    """A glob that matches nothing fails the step before ih-s3-reprepro, naming the glob."""
    step.stand_in("ih-s3-reprepro")
    result = step.publish("noble")
    assert result.returncode == 1
    assert f"::error::No file matches the package glob, {GLOB}" in result.stdout
    assert not step.calls("ih-s3-reprepro")


# --- The callers in README.md ---


def test_readme_has_four_callers():
    """puppet-code's CI, then the CD of puppet-code, infrahouse-puppet-data and osv-scanner."""
    assert len(Workflow.shared(DEBIAN_PACKAGE).readme_blocks) == 4


def test_readme_puppet_code_ci():
    """On pull requests, builds only: no role, so it grants reading the repository and nothing else."""
    caller = Workflow.shared(DEBIAN_PACKAGE).readme_blocks[0]
    assert caller[True] == {"pull_request": {"branches": ["main"]}}
    assert caller["permissions"] == {"contents": "read"}
    assert caller["jobs"] == {
        "test": {
            "uses": f"infrahouse/workflows/.github/workflows/{DEBIAN_PACKAGE}@v1",
            "with": {"package": "../puppet-code_*.deb", "publish": False},
        }
    }


@pytest.mark.parametrize(
    "index, repository, extra",
    [
        (1, "puppet-code", {"package": "../puppet-code_*.deb"}),
        (2, "infrahouse-puppet-data", {"package": "../infrahouse-puppet-data*.deb"}),
        (
            3,
            "osv-scanner",
            {
                "package": "omnibus-osv-scanner/pkg/osv-scanner_*.deb",
                "codenames": '["jammy", "noble", "oracular"]',
            },
        ),
    ],
    ids=["puppet-code", "infrahouse-puppet-data", "osv-scanner"],
)
def test_readme_cd_callers(index: int, repository: str, extra: dict):
    """On a push to main or by hand, each its package and registry role, granting the OIDC token for it."""
    caller = Workflow.shared(DEBIAN_PACKAGE).readme_blocks[index]
    assert caller[True] == {"push": {"branches": ["main"]}, "workflow_dispatch": None}
    assert caller["permissions"] == {"id-token": "write", "contents": "read"}
    assert caller["jobs"] == {
        "deploy": {
            "uses": f"infrahouse/workflows/.github/workflows/{DEBIAN_PACKAGE}@v1",
            "with": {**extra, "role-arn": REGISTRY_ROLE.format(repository)},
        }
    }


def test_readme_lists_the_workflow():
    """It has a row in the README's table of workflows."""
    assert f"| [`{DEBIAN_PACKAGE}`](#" in README.read_text(encoding="utf-8")


# --- The self-tests ---


def test_self_test_builds_only(self_test: Workflow):
    """At the commit under test, on the fixture, publish false: as puppet-code's CI, with reading only."""
    self_test.assert_calls("debian-package", DEBIAN_PACKAGE)
    assert self_test.jobs["debian-package"]["permissions"] == {"contents": "read"}
    assert self_test.jobs["debian-package"]["with"] == {
        "package": GLOB,
        "publish": False,
        "working-directory": "tests/fixtures/debian-package",
    }


def test_self_test_publishes_to_the_stand_in(self_test: Workflow):
    """Two codenames, publishing by default, without a role: the stand-in gets the calls."""
    self_test.assert_calls("debian-package-publish", DEBIAN_PACKAGE)
    assert self_test.jobs["debian-package-publish"]["permissions"] == {"contents": "read"}
    assert self_test.jobs["debian-package-publish"]["with"] == {
        "package": GLOB,
        "codenames": '["jammy", "noble"]',
        "working-directory": "tests/fixtures/debian-package",
    }


# --- The fixture's make package ---


@pytest.fixture(name="fixture_copy")
def fixture_fixture_copy(tmp_path: Path) -> Path:
    """The fixture, copied, so that its build/ stays out of the repository."""
    return Path(shutil.copytree(FIXTURE, tmp_path / "debian-package"))


@pytest.mark.skipif(not shutil.which("dpkg-deb"), reason="dpkg-deb builds the package: Debian and Ubuntu only")
def test_fixture_builds_for_os_version(fixture_copy: Path):
    """A package for the codename, named as the stand-in expects, and bin/ on the job's PATH."""
    github_path = fixture_copy / "github_path"
    subprocess.run(["make", "package", "OS_VERSION=noble", f"GITHUB_PATH={github_path}"], cwd=fixture_copy, check=True)
    package = fixture_copy / "build" / "debian-package-fixture_0.1.0~noble_all.deb"
    version = subprocess.run(
        ["dpkg-deb", "--field", str(package), "Version"], capture_output=True, text=True, check=True
    )
    assert version.stdout.strip() == "0.1.0~noble"
    assert github_path.read_text(encoding="utf-8").splitlines() == [str(fixture_copy / "bin")]


def test_fixture_needs_os_version(fixture_copy: Path):
    """Without the codename, `make package` fails before building anything."""
    result = subprocess.run(
        ["make", "package", "OS_VERSION="], cwd=fixture_copy, capture_output=True, text=True, check=False
    )
    assert result.returncode != 0
    assert "OS_VERSION isn't set" in result.stderr
    assert not (fixture_copy / "build").exists()
