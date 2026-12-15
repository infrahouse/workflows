"""
Tests of trivy.yml, which replaces the hand-written trivy.yml of terraform-aws-bookstack, terraform-aws-kibana and
terraform-aws-openvpn, its caller in README.md, and its self-tests.

The self-tests run the scan on the fixture twice: with its trivy.yaml, which skips a directory whose resource fails a
check, and on a directory without one. What a green run can't show is checked here: the interface, the runner and
permissions, the scan's inputs, and the fixture's shape.
"""

import yaml

from test_module_templates import README, ROOT, WORKFLOWS, WORKING_DIRECTORY, Workflow

TRIVY = "trivy.yml"
FIXTURE = ROOT / "tests" / "fixtures" / "trivy"


def test_is_a_reusable_workflow_only():
    """It runs only when a repository calls it."""
    assert list(Workflow.shared(TRIVY).triggers) == ["workflow_call"]


def test_inputs():
    """The directory to scan, for the self-tests; a module repository keeps the default."""
    assert Workflow.shared(TRIVY).inputs == {"working-directory": WORKING_DIRECTORY}


def test_reads_no_secret():
    """No declared secret, and no secret anywhere in the workflow."""
    workflow = Workflow.shared(TRIVY)
    assert "secrets" not in (workflow.triggers["workflow_call"] or {})
    assert "secrets." not in (WORKFLOWS / TRIVY).read_text(encoding="utf-8")


def test_job():
    """One job, "Trivy", on GitHub's runners as the modules ran it, reading the repository only."""
    workflow = Workflow.shared(TRIVY)
    assert list(workflow.jobs) == ["trivy"]
    assert workflow.jobs["trivy"]["name"] == "Trivy"
    assert workflow.jobs["trivy"]["runs-on"] == "ubuntu-latest"
    assert workflow.permissions("trivy") == {"contents": "read"}


def test_checkout_keeps_no_token():
    """Nothing after the checkout needs the job's token in git's configuration."""
    assert Workflow.shared(TRIVY).step("trivy", "Checkout")["with"] == {"persist-credentials": False}


def test_scan():
    """
    A config scan of the directory, with the directory's trivy.yaml, failing on any finding. Nothing else: the
    directories to skip are in each repository's trivy.yaml, and the action installs the Trivy release it names.
    """
    step = Workflow.shared(TRIVY).step("trivy", "Scan the Terraform configuration")
    assert step["uses"].startswith("aquasecurity/trivy-action@")
    assert step["with"] == {
        "scan-type": "config",
        "scan-ref": "${{ inputs.working-directory }}",
        "trivy-config": "${{ inputs.working-directory }}/trivy.yaml",
        "exit-code": "1",
    }


# --- The caller in README.md ---


def test_readme_caller():
    """On pull requests to main, reading the repository, one job that calls the workflow at v1 with no inputs."""
    caller = Workflow.shared(TRIVY).readme_caller
    assert caller[True] == {"pull_request": {"branches": ["main"]}}
    assert caller["permissions"] == {"contents": "read"}
    assert caller["jobs"] == {"trivy": {"uses": f"infrahouse/workflows/.github/workflows/{TRIVY}@v1"}}


def test_readme_lists_the_workflow():
    """It has a row in the README's table of workflows."""
    assert f"| [`{TRIVY}`](#" in README.read_text(encoding="utf-8")


# --- The self-tests ---


def test_self_tests(self_test: Workflow):
    """Both call the workflow at the commit under test: on the fixture, and on its directory without a trivy.yaml."""
    self_test.assert_calls("trivy", TRIVY)
    self_test.assert_calls("trivy-without-config", TRIVY)
    assert self_test.jobs["trivy"]["with"] == {"working-directory": "tests/fixtures/trivy"}
    assert self_test.jobs["trivy-without-config"]["with"] == {"working-directory": "tests/fixtures/trivy/scanned"}


def test_fixture():
    """
    trivy.yaml skips the directory with the failing resource, and the passing one has no trivy.yaml: the trivy
    self-test is green only if Trivy reads the configuration, and trivy-without-config runs on Trivy's defaults.
    """
    assert yaml.safe_load((FIXTURE / "trivy.yaml").read_text(encoding="utf-8")) == {"scan": {"skip-dirs": ["skipped"]}}
    assert (FIXTURE / "skipped" / "main.tf").is_file()
    assert "kms_key_id" not in (FIXTURE / "skipped" / "main.tf").read_text(encoding="utf-8")
    assert (FIXTURE / "scanned" / "main.tf").is_file()
    assert not (FIXTURE / "scanned" / "trivy.yaml").exists()
