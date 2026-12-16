"""
Tests of python-cd.yml, which replaces the python-CD.yml of infrahouse-core and pytest-infrahouse, its caller in
README.md, and its self-test.

The self-test builds a fixture that is infrahouse-core 0.1.0 by its metadata, a version PyPI has, so it runs the build,
the metadata step and the PyPI check, whose answer skips the upload. What a green run can't show is checked here: the
interface, the one secret and the one step that reads it, the check's other answers (with a stand-in ``curl``), and
the metadata step's failures (on wheels made here).
"""

import zipfile
from pathlib import Path
from typing import Dict, Optional

import pytest

from test_module_templates import README, ROOT, WORKING_DIRECTORY, Workflow
from workflow_step import WorkflowStep

PYTHON_CD = "python-cd.yml"
FIXTURE = ROOT / "tests" / "fixtures" / "python-cd"
PUBLISH_ACTION = "pypa/gh-action-pypi-publish@7245906fb61fa33a13554f9d5fb856fe61758086"
STEPS = [
    "Checkout",
    "Set up Python",
    "Build the distributions",
    "Read the name and version",
    "Check whether PyPI has the version",
    "Publish to PyPI",
]


class Step(WorkflowStep):
    """python-cd.yml's job, with what its steps read: a curl that answers as PyPI, and wheels in dist/."""

    def __init__(self, directory: Path):
        super().__init__(directory, PYTHON_CD, "deploy")

    # --- Public methods ---

    def pypi_answers(self, status: str, exit_code: int = 0):
        """
        Put a curl on the PATH that writes an HTTP status, as --write-out '%{http_code}' does.

        :param status: What it writes: a status, or 000 as curl does when it gets no answer.
        :param exit_code: Its exit code: 0, or curl's for a failed connection.
        """
        self.stand_in("curl", f'printf %s "{status}"\nexit {exit_code}')

    def wheel(self, name: str, members: Optional[Dict[str, str]] = None):
        """
        Write a wheel into dist/, as the build step would leave it.

        :param name: The wheel's file name, ``<distribution>-<version>-py3-none-any.whl``.
        :param members: Its files, by path. By default only its METADATA, with the name and version of the file name.
        """
        distribution, version = name.split("-")[:2]
        if members is None:
            metadata = f"Metadata-Version: 2.4\nName: {distribution.replace('_', '-')}\nVersion: {version}\n"
            members = {f"{distribution}-{version}.dist-info/METADATA": metadata}
        (self.directory / "dist").mkdir(exist_ok=True)
        with zipfile.ZipFile(self.directory / "dist" / name, "w") as wheel:
            for path, content in members.items():
                wheel.writestr(path, content)


@pytest.fixture(name="step")
def fixture_step(tmp_path: Path) -> Step:
    """The job's steps, in the test's directory."""
    return Step(tmp_path)


# --- The workflow ---


def test_is_a_reusable_workflow_only():
    """It runs only when a repository calls it."""
    assert list(Workflow.shared(PYTHON_CD).triggers) == ["workflow_call"]


def test_inputs():
    """The directory only, for the self-test: the name and version come from the build."""
    assert Workflow.shared(PYTHON_CD).inputs == {"working-directory": WORKING_DIRECTORY}


def test_one_optional_secret():
    """The PyPI token, by name: a version PyPI has needs none."""
    secrets = Workflow.shared(PYTHON_CD).triggers["workflow_call"]["secrets"]
    assert list(secrets) == ["PYPI_API_TOKEN"]
    assert secrets["PYPI_API_TOKEN"]["required"] is False


def test_only_the_upload_reads_the_secret():
    """The token is in the upload step's password, and nowhere else in the jobs."""
    workflow = Workflow.shared(PYTHON_CD)
    for step in workflow.jobs["deploy"]["steps"]:
        expected = 1 if step["name"] == "Publish to PyPI" else 0
        assert str(step).count("secrets.") == expected, step["name"]
    assert "env" not in workflow.document
    assert "env" not in workflow.jobs["deploy"]


def test_permissions():
    """Read the repository; the token authenticates the upload, so no OIDC token."""
    assert Workflow.shared(PYTHON_CD).permissions("deploy") == {"contents": "read"}


def test_job():
    """One job, on GitHub's runners as before, in the library's directory."""
    workflow = Workflow.shared(PYTHON_CD)
    assert list(workflow.jobs) == ["deploy"]
    job = workflow.jobs["deploy"]
    assert job["name"] == "Publish to PyPI"
    assert job["runs-on"] == "ubuntu-latest"
    assert job["defaults"] == {"run": {"working-directory": "${{ inputs.working-directory }}"}}


def test_steps_in_order():
    """Build, read what was built, ask PyPI, then upload."""
    assert [step["name"] for step in Workflow.shared(PYTHON_CD).jobs["deploy"]["steps"]] == STEPS


def test_checkout_keeps_no_token():
    """Nothing after the checkout needs the job's token in git's configuration."""
    assert Workflow.shared(PYTHON_CD).step("deploy", "Checkout")["with"] == {"persist-credentials": False}


def test_python_as_before():
    """The newest Python 3, as both libraries' CD set it up."""
    step = Workflow.shared(PYTHON_CD).step("deploy", "Set up Python")
    assert step["uses"].startswith("actions/setup-python@")
    assert step["with"] == {"python-version": "3.x"}


def test_build_is_pinned():
    """build is the version the workflow pins, which the README names."""
    step = Workflow.shared(PYTHON_CD).step("deploy", "Build the distributions")
    version = step["env"]["BUILD_VERSION"]
    assert 'python -m pip install "build==${BUILD_VERSION}"' in step["run"]
    assert step["run"].rstrip().endswith("python -m build")
    assert f"(build {version}, pinned here)" in README.read_text(encoding="utf-8")


def test_upload_only_when_pypi_lacks_the_version():
    """v1.14.3's commit, with the token as the password, from the library's dist/."""
    step = Workflow.shared(PYTHON_CD).step("deploy", "Publish to PyPI")
    assert step["if"] == "steps.pypi.outputs.publish == 'true'"
    assert step["uses"] == PUBLISH_ACTION
    assert step["with"] == {
        "user": "__token__",
        "password": "${{ secrets.PYPI_API_TOKEN }}",
        "packages-dir": "${{ inputs.working-directory }}/dist",
    }


def test_check_reads_the_metadata_step():
    """The check gets the name and version from the metadata step's outputs, through env."""
    step = Workflow.shared(PYTHON_CD).step("deploy", "Check whether PyPI has the version")
    assert step["env"] == {
        "NAME": "${{ steps.package.outputs.name }}",
        "VERSION": "${{ steps.package.outputs.version }}",
    }
    assert "${{" not in step["run"]


# --- The PyPI check, with a stand-in curl ---


@pytest.mark.parametrize("status, publish", [("200", "false"), ("404", "true")])
def test_check_publishes_only_what_pypi_lacks(step: Step, status: str, publish: str):
    """200: PyPI has the version. 404: it doesn't. The URL is the version's own."""
    step.pypi_answers(status)
    result = step.run("Check whether PyPI has the version", {"NAME": "infrahouse-core", "VERSION": "1.15.0"})
    assert result.returncode == 0, result.stdout + result.stderr
    assert step.outputs == {"publish": publish}
    assert step.calls("curl") == [
        "--silent --output /dev/null --write-out %{http_code} https://pypi.org/pypi/infrahouse-core/1.15.0/json"
    ]


@pytest.mark.parametrize("status, exit_code", [("500", 0), ("503", 0), ("301", 0), ("000", 6)])
def test_check_fails_on_any_other_answer(step: Step, status: str, exit_code: int):
    """An outage, a redirect or no answer at all fails the job, and publishes nothing."""
    step.pypi_answers(status, exit_code)
    result = step.run("Check whether PyPI has the version", {"NAME": "infrahouse-core", "VERSION": "1.15.0"})
    assert result.returncode == 1
    assert f"::error::PyPI answered HTTP {status}" in result.stdout
    assert not step.outputs


# --- The metadata step, on wheels made here ---


def test_metadata_is_the_wheels(step: Step):
    """The name and version are the wheel's METADATA's, as PyPI will see them."""
    step.wheel("pytest_infrahouse-0.27.0-py3-none-any.whl")
    result = step.run("Read the name and version")
    assert result.returncode == 0, result.stdout + result.stderr
    assert step.outputs == {"name": "pytest-infrahouse", "version": "0.27.0"}


def test_metadata_needs_one_wheel(step: Step):
    """No wheel, or two, fails: the build left something else than one distribution's."""
    result = step.run("Read the name and version")
    assert result.returncode == 1
    assert "::error::Expected one wheel in dist/, found 0" in result.stdout
    step.wheel("infrahouse_core-1.14.0-py3-none-any.whl")
    step.wheel("infrahouse_core-1.15.0-py3-none-any.whl")
    result = step.run("Read the name and version")
    assert result.returncode == 1
    assert "found 2" in result.stdout
    assert not step.outputs


def test_metadata_needs_a_dist_info(step: Step):
    """A wheel without its METADATA fails."""
    step.wheel("broken-1.0.0-py3-none-any.whl", {"broken/__init__.py": ""})
    result = step.run("Read the name and version")
    assert result.returncode == 1
    assert "::error::Expected one .dist-info/METADATA" in result.stdout


# --- The caller in README.md ---


def test_readme_caller():
    """On a push to main, one job at v1 with the token by name, nothing else: the same file in both libraries."""
    workflow = Workflow.shared(PYTHON_CD)
    assert len(workflow.readme_blocks) == 1
    caller = workflow.readme_caller
    assert caller[True] == {"push": {"branches": ["main"]}}
    assert caller["permissions"] == {"contents": "read"}
    assert caller["jobs"] == {
        "deploy": {
            "uses": f"infrahouse/workflows/.github/workflows/{PYTHON_CD}@v1",
            "secrets": {"PYPI_API_TOKEN": "${{ secrets.PYPI_API_TOKEN }}"},
        }
    }


def test_readme_lists_the_workflow():
    """It has a row in the README's table of workflows."""
    assert f"| [`{PYTHON_CD}`](#" in README.read_text(encoding="utf-8")


# --- The self-test ---


def test_self_test(self_test: Workflow):
    """At the commit under test, on the fixture, with no token."""
    self_test.assert_calls("python-cd", PYTHON_CD)
    assert self_test.jobs["python-cd"]["permissions"] == {"contents": "read"}
    assert self_test.jobs["python-cd"]["with"] == {"working-directory": "tests/fixtures/python-cd"}


def test_fixture_is_a_version_pypi_has():
    """infrahouse-core 0.1.0, the library's first release, which PyPI has: the self-test skips the upload."""
    text = (FIXTURE / "pyproject.toml").read_text(encoding="utf-8")
    assert '\nname = "infrahouse-core"\n' in text
    assert '\nversion = "0.1.0"\n' in text
