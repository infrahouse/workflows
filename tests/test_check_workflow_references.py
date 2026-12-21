"""
Tests of the workflow-reference check: scripts/check_workflow_references.py, the shared workflow that carries it
(.github/workflows/workflow-reference-check.yml), its caller in README.md, and its self-test.

Each test of the script writes fixture workflow files into a repository of its own, under ``tmp_path``, and runs the
check on it: the forms a call can take, allowed and not, as GitHub reads them. The workflow's bash steps run with
tests/workflow_step.py, against a git commit of the script. The self-test runs the shared workflow on this repository;
what a green run can't show, the refusals, is here.
"""

import os
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional

import pytest
import yaml

from check_workflow_references import ReferenceChecker, ReferenceCheckError
from test_module_templates import README, ROOT, Workflow
from workflow_step import WorkflowStep

SCRIPT = ROOT / "scripts" / "check_workflow_references.py"
SHARED_WORKFLOW = "workflow-reference-check.yml"
CHECK_JOB = "check"
CHECK_STEP = "Check the reusable-workflow calls"
OWN_COMMIT_STEP = "Read the check's own commit"
SCRIPT_CHECKOUT_STEP = "Checkout the check's script"
# Where the job checks out the caller's repository and the script, side by side in the workspace.
CALLER_PATH = "repository"
SCRIPT_PATH = "workflow-reference-check"
# The caller's job in every repository, and the check its ruleset requires.
CALLER_JOB = "workflow-references"
CHECK_NAME = f"{CALLER_JOB} / {CHECK_JOB}"
SELF_TEST_JOB = "workflow-reference-check"
# README.md's caller, byte for byte: github-control pushes it, under its managed header, as
# .github/workflows/workflow-references.yml in every active repository.
CALLER = """---
name: Workflow references

on:  # yamllint disable-line rule:truthy
  pull_request:
  merge_group:

permissions:
  contents: read

jobs:
  workflow-references:
    uses: infrahouse/workflows/.github/workflows/workflow-reference-check.yml@v1
"""

SHARED = "infrahouse/workflows/.github/workflows/terraform-module-ci.yml"
SHARED_CALL = f"{SHARED}@v1"
LOCAL_CALL = "./.github/workflows/terraform-module-ci.yml"
SHA = "a9b727723fc81c4ab4b3aeb0d036486fad6c85ba"
ALLOWED = "./.github/workflows/<file> or infrahouse/workflows/.github/workflows/<file>@v1"
ANOTHER = f"another repository's workflow, or another form; a call is {ALLOWED}"
LOCAL_OUTSIDE = "a local call outside ./.github/workflows/<file>"
NOT_A_STRING = f"not a string; a call is {ALLOWED}"


def write(repository: Path, name: str, text: str, encoding: str = "utf-8") -> Path:
    """
    Write a file into a repository's .github/workflows.

    :param repository: The repository's root.
    :param name: The file's name.
    :param text: Its contents.
    :param encoding: Its encoding.
    :return: The file.
    """
    path = repository / ".github" / "workflows" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode(encoding))
    return path


def workflow(jobs: str) -> str:
    """
    A workflow triggered by pull requests.

    :param jobs: The ``jobs`` mapping's lines, indented by two.
    :return: The workflow's text.
    """
    return f"---\nname: CI\non:  # yamllint disable-line rule:truthy\n  pull_request:\njobs:\n{jobs}"


def call(uses: str, job: str = "ci") -> str:
    """
    One job's lines.

    :param uses: The job's ``uses`` line after ``uses:``, with any continuation lines already indented by six.
    :param job: The job's ID.
    :return: The job, indented for :func:`workflow`.
    """
    return f"  {job}:\n    uses: {uses}\n"


def findings(repository: Path) -> List[str]:
    """
    :param repository: The repository's root.
    :return: Each finding, as the check prints it after "not allowed: ".
    """
    return [str(finding) for finding in ReferenceChecker(repository).findings]


def run(repository: Path, env: Optional[Dict[str, str]] = None) -> subprocess.CompletedProcess:
    """
    Run the script as a command.

    :param repository: The repository's root, its argument.
    :param env: Variables besides PATH; GITHUB_ACTIONS is unset unless given.
    :return: The finished process, its output captured.
    """
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(repository)],
        env={"PATH": os.environ["PATH"], **(env or {})},
        capture_output=True,
        text=True,
        check=False,
    )


# --- The calls the check allows ---


@pytest.mark.parametrize(
    "uses",
    [
        LOCAL_CALL,
        "./.github/workflows/build.yaml",
        SHARED_CALL,
        "infrahouse/workflows/.github/workflows/terraform-module-ci.yaml@v1",
        f'"{SHARED_CALL}"',
        f"'{SHARED_CALL}'",
        f'"{LOCAL_CALL}"',
        # A folded scalar on one line is the same string.
        f">-\n      {SHARED_CALL}",
        # Escapes in a double-quoted scalar: GitHub reads @v1 too.
        f'"{SHARED}@\\x76\\x31"',
        f"{SHARED_CALL}  # a comment",
    ],
    ids=[
        "local",
        "local-yaml",
        "shared",
        "shared-yaml",
        "double-quoted",
        "single-quoted",
        "local-quoted",
        "folded",
        "escaped",
        "comment",
    ],
)
def test_allowed_call_passes(tmp_path: Path, uses: str):
    """A call of the repository's own workflow, or of a shared one at v1, in any YAML form that reads as one."""
    write(tmp_path, "ci.yml", workflow(call(uses)))
    checker = ReferenceChecker(tmp_path)
    checker.verify()
    assert len(checker.allowed) == 1


def test_flow_mappings_and_anchors_pass(tmp_path: Path):
    """A job written as a flow mapping, and a call written once with an anchor and reused through an alias."""
    write(
        tmp_path,
        "ci.yml",
        workflow(
            f"  first: {{uses: &shared {SHARED_CALL}}}\n"
            "  second:\n    uses: *shared\n"
            f"  third: {{uses: '{LOCAL_CALL}', with: {{working-directory: .}}}}\n"
        ),
    )
    checker = ReferenceChecker(tmp_path)
    checker.verify()
    assert [call.reference for call in checker.allowed] == [SHARED_CALL, SHARED_CALL, LOCAL_CALL]


def test_steps_are_ignored(tmp_path: Path):
    """A step's uses: is an action, which the allowlist and the SHA requirement cover: any ref passes here."""
    write(
        tmp_path,
        "ci.yml",
        workflow(
            "  test:\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - uses: actions/checkout@v5\n"
            "      - uses: infrahouse/workflows/.github/workflows/terraform-module-ci.yml@main\n"
            "      - {uses: google/osv-scanner-action/.github/workflows/osv-scanner-reusable.yml@main}\n"
            "      - uses: ./.github/actions/python\n"
        ),
    )
    checker = ReferenceChecker(tmp_path)
    checker.verify()
    assert not checker.allowed


@pytest.mark.parametrize(
    "text",
    [
        "",
        "# Only a comment\n",
        "---\nname: No jobs\non: push  # yamllint disable-line rule:truthy\n",
        "---\non: push  # yamllint disable-line rule:truthy\njobs:\n",
        "---\non: push  # yamllint disable-line rule:truthy\njobs: {}\n",
    ],
    ids=["empty", "comment", "no-jobs", "null-jobs", "empty-jobs"],
)
def test_workflow_without_jobs_passes(tmp_path: Path, text: str):
    """A workflow file with no jobs calls nothing."""
    write(tmp_path, "empty.yml", text)
    ReferenceChecker(tmp_path).verify()


def test_files_github_doesnt_run_are_ignored(tmp_path: Path):
    """
    Only the files directly in .github/workflows that end in .yml or .yaml are workflows: not a subdirectory's, not
    an action's, not another directory's, not a file with another suffix.
    """
    forbidden = workflow(call(f"{SHARED}@main"))
    write(tmp_path, "ci.yml", workflow(call(SHARED_CALL)))
    write(tmp_path, "templates/ci.yml", forbidden)
    write(tmp_path, "README.md", forbidden)
    write(tmp_path, "ci.yml.bak", forbidden)
    (tmp_path / ".github" / "workflows" / "directory.yml").mkdir()
    for other in [".github/actions/python/action.yml", "tests/fixtures/.github/workflows/ci.yml"]:
        (tmp_path / other).parent.mkdir(parents=True)
        (tmp_path / other).write_text(forbidden, encoding="utf-8")
    checker = ReferenceChecker(tmp_path)
    checker.verify()
    assert [workflow.name for workflow in checker.files] == [".github/workflows/ci.yml"]


def test_this_repository_passes():
    """This repository's own workflows: the self-tests call by local path, github-control's scanner at v1."""
    checker = ReferenceChecker(ROOT)
    checker.verify()
    assert any(call.reference.startswith("./.github/workflows/") for call in checker.allowed)


# --- The calls the check refuses ---


@pytest.mark.parametrize(
    "uses, reason",
    [
        (f"{SHARED}@main", 'infrahouse/workflows at "main", not v1'),
        (f"{SHARED}@aleks/sec-46-a-branch", 'infrahouse/workflows at "aleks/sec-46-a-branch", not v1'),
        (f"{SHARED}@v1.9.0", 'infrahouse/workflows at "v1.9.0", not v1'),
        (f"{SHARED}@{SHA}", f'infrahouse/workflows at "{SHA}", not v1'),
        (f"{SHARED}@v1.0", 'infrahouse/workflows at "v1.0", not v1'),
        (f"{SHARED}@v1-foo", 'infrahouse/workflows at "v1-foo", not v1'),
        (f"{SHARED}@refs/tags/v1", 'infrahouse/workflows at "refs/tags/v1", not v1'),
        (f"{SHARED}@V1", 'infrahouse/workflows at "V1", not v1'),
        (f"{SHARED}@v2", 'infrahouse/workflows at "v2", not v1'),
        (f"{SHARED}@v1@v1", 'infrahouse/workflows at "v1@v1", not v1'),
        (f"{SHARED}@", 'infrahouse/workflows at "", not v1'),
        (f"{SHARED}@${{{{ github.sha }}}}", 'infrahouse/workflows at "${{ github.sha }}", not v1'),
        (f'"{SHARED_CALL} "', 'infrahouse/workflows at "v1 ", not v1'),
        (f"{SHARED}@ v1", 'infrahouse/workflows at " v1", not v1'),
        (SHARED, ANOTHER),
        ("infrahouse/github-control/.github/workflows/terraform-CI.yml@v1", ANOTHER),
        ("infrahouse/workflows-fork/.github/workflows/terraform-module-ci.yml@v1", ANOTHER),
        ("google/osv-scanner-action/.github/workflows/osv-scanner-reusable.yml@v2.3.0", ANOTHER),
        (f"actions/reusable/.github/workflows/ci.yml@{SHA}", ANOTHER),
        ("InfraHouse/workflows/.github/workflows/terraform-module-ci.yml@v1", ANOTHER),
        ("infrahouse/Workflows/.github/workflows/terraform-module-ci.yml@v1", ANOTHER),
        ("infrahouse/workflows/.GITHUB/workflows/terraform-module-ci.yml@v1", ANOTHER),
        ("infrahouse/workflows/.github/workflows/../workflows/terraform-module-ci.yml@v1", ANOTHER),
        ("infrahouse/workflows/.github/workflows/sub/terraform-module-ci.yml@v1", ANOTHER),
        ("infrahouse/workflows/.github/workflows/terraform-module-ci@v1", ANOTHER),
        (f'" {SHARED_CALL}"', ANOTHER),
        ("docker://alpine:3", ANOTHER),
        ("./.github/workflows/../../evil/ci.yml", LOCAL_OUTSIDE),
        ("./.github/workflows/sub/ci.yml", LOCAL_OUTSIDE),
        ("./.github/workflows/ci.yml@v1", LOCAL_OUTSIDE),
        ("./.github/workflows/", LOCAL_OUTSIDE),
        ("./.github/workflows/ci", LOCAL_OUTSIDE),
        ("./.GitHub/workflows/ci.yml", LOCAL_OUTSIDE),
        ("./ci.yml", LOCAL_OUTSIDE),
        ("../other/.github/workflows/ci.yml", ANOTHER),
        (".github/workflows/ci.yml", ANOTHER),
        # Folded over two lines, the break becomes a space.
        (">-\n      infrahouse/workflows/.github/workflows/\n      terraform-module-ci.yml@v1", ANOTHER),
        # A literal block keeps its newline.
        (f"|\n      {SHARED_CALL}", 'infrahouse/workflows at "v1\\n", not v1'),
        ("[a]", NOT_A_STRING),
        ("{a: b}", NOT_A_STRING),
        ("", NOT_A_STRING),
        ("1", NOT_A_STRING),
        ("true", NOT_A_STRING),
    ],
)
def test_forbidden_call_fails(tmp_path: Path, uses, reason: str):
    """Every other call fails, with a line naming the file, the job and the reference."""
    write(tmp_path, "ci.yml", workflow(call(uses, job="deploy")))
    checker = ReferenceChecker(tmp_path)
    with pytest.raises(ReferenceCheckError):
        checker.verify()
    (finding,) = findings(tmp_path)
    assert finding.startswith('.github/workflows/ci.yml: job "deploy": ')
    assert finding.endswith(f": {reason}")
    assert not checker.allowed


def test_forbidden_call_in_a_yaml_file_and_through_an_alias_fails(tmp_path: Path):
    """A .yaml file is a workflow too, and an alias resolves to what its anchor holds."""
    write(
        tmp_path,
        "deploy.yaml",
        workflow(f"  first:\n    uses: &bad {SHARED}@main\n  second:\n    uses: *bad\n"),
    )
    assert findings(tmp_path) == [
        f'.github/workflows/deploy.yaml: job "first": "{SHARED}@main": infrahouse/workflows at "main", not v1',
        f'.github/workflows/deploy.yaml: job "second": "{SHARED}@main": infrahouse/workflows at "main", not v1',
    ]


def test_forbidden_call_in_a_flow_mapping_fails(tmp_path: Path):
    """A whole job on one line, as a flow mapping."""
    write(tmp_path, "ci.yml", workflow(f'  deploy: {{"uses": "{SHARED}@main", secrets: inherit}}\n'))
    assert findings(tmp_path) == [
        f'.github/workflows/ci.yml: job "deploy": "{SHARED}@main": infrahouse/workflows at "main", not v1'
    ]


@pytest.mark.parametrize("name", ["CI.YML", "ci.Yaml", ".hidden.yml"])
def test_any_workflow_file_name_is_checked(tmp_path: Path, name: str):
    """A suffix in another case, and a hidden file: the check reads more files than GitHub may run, never fewer."""
    write(tmp_path, name, workflow(call(f"{SHARED}@main")))
    assert findings(tmp_path) == [
        f'.github/workflows/{name}: job "ci": "{SHARED}@main": infrahouse/workflows at "main", not v1'
    ]


@pytest.mark.parametrize("key", ["Uses", "USES", '" uses"'])
def test_uses_in_another_case_is_checked(tmp_path: Path, key: str):
    """Keys are matched ignoring case and surrounding spaces, so a call can't hide behind its key's spelling."""
    write(tmp_path, "ci.yml", workflow(f"  deploy:\n    {key}: {SHARED}@main\n"))
    assert findings(tmp_path) == [
        f'.github/workflows/ci.yml: job "deploy": "{SHARED}@main": infrahouse/workflows at "main", not v1'
    ]


def test_jobs_in_another_case_are_checked(tmp_path: Path):
    """The same for the ``jobs`` key."""
    write(tmp_path, "ci.yml", f"---\non: push  # yamllint disable-line rule:truthy\nJobs:\n{call(SHARED + '@main')}")
    assert findings(tmp_path) == [
        f'.github/workflows/ci.yml: job "ci": "{SHARED}@main": infrahouse/workflows at "main", not v1'
    ]


@pytest.mark.parametrize(
    "text, error",
    [
        ("jobs: [\n", "not valid YAML: "),
        ("on: push\non: pull_request\n", "not valid YAML: "),
        (workflow(f"  deploy:\n    uses: {LOCAL_CALL}\n    uses: {SHARED}@main\n"), "found 'uses' twice"),
        (workflow(f"  deploy:\n    uses: {SHARED}@main\n    uses: {LOCAL_CALL}\n"), "found 'uses' twice"),
        (workflow(call(LOCAL_CALL, "a") + call(LOCAL_CALL, "a")), "found 'a' twice"),
        (workflow(f"  base: &base {{runs-on: x}}\n  deploy:\n    <<: *base\n    uses: {LOCAL_CALL}\n"), "merge key"),
        (workflow(call(LOCAL_CALL)) + "---\nname: Two\n", "2 YAML documents, where a workflow is one"),
        (workflow(call(f"!evil {SHARED_CALL}")), "not valid YAML: "),
        ("- jobs\n", "the document is a list, not a mapping"),
        ("just a string\n", "the document is a str, not a mapping"),
        ("---\njobs: [deploy]\n", "jobs is a list, not a mapping"),
        ("---\njobs:\n  deploy: build\n", 'job "deploy" is a str, not a mapping'),
        ("---\njobs:\n  deploy:\n", 'job "deploy" is null, not a mapping'),
    ],
    ids=[
        "invalid",
        "duplicate-top-level",
        "duplicate-uses-forbidden-last",
        "duplicate-uses-forbidden-first",
        "duplicate-job",
        "merge-key",
        "two-documents",
        "unknown-tag",
        "list",
        "string",
        "jobs-list",
        "job-string",
        "job-null",
    ],
)
def test_unreadable_file_fails(tmp_path: Path, text: str, error: str):
    """A file the check can't read as a workflow fails, whatever it calls: the check can't tell what GitHub runs."""
    write(tmp_path, "ci.yml", text)
    (finding,) = findings(tmp_path)
    assert finding.startswith(".github/workflows/ci.yml: can't read it as a workflow: ")
    assert error in finding


def test_file_that_isnt_utf8_fails(tmp_path: Path):
    """A workflow file that isn't UTF-8."""
    write(tmp_path, "ci.yml", workflow(call(LOCAL_CALL, job="déploiement")), encoding="latin-1")
    (finding,) = findings(tmp_path)
    assert finding.startswith(".github/workflows/ci.yml: can't read it as a workflow: not UTF-8: ")


BOM = "\ufeff"


@pytest.mark.parametrize(
    "text",
    [
        # A job after the mark: PyYAML reads "\ufeff k" as a top-level key, libyaml reads job k calling @main.
        f"---\non: push\njobs:\n  j:\n    uses: {LOCAL_CALL}\n{BOM} k:\n    uses: {SHARED}@main\n",
        # A key after the mark: PyYAML sees no call, libyaml reads j's uses: ...@main.
        f"---\non: push\njobs:\n  j:\n    runs-on: x\n{BOM}   uses: {SHARED}@main\n",
        # Anywhere else, in a value or a comment.
        f"---\non: push\njobs:\n  j:\n    uses: {LOCAL_CALL}  # {BOM}\n",
    ],
    ids=["before-a-job", "before-uses", "in-a-comment"],
)
def test_byte_order_mark_after_the_first_character_fails(tmp_path: Path, text: str):
    """
    PyYAML's scanner skips a byte-order mark only as the stream's first character, libyaml at the start of any line:
    the two read different jobs, so the file is refused.
    """
    write(tmp_path, "ci.yml", text)
    assert findings(tmp_path) == [
        ".github/workflows/ci.yml: can't read it as a workflow: a byte-order mark (U+FEFF) after the first character,"
        " which YAML parsers read differently"
    ]


@pytest.mark.parametrize(
    "uses, allowed", [(SHARED_CALL, True), (f"{SHARED}@main", False)], ids=["allowed", "forbidden"]
)
def test_byte_order_mark_as_the_first_character_is_read(tmp_path: Path, uses: str, allowed: bool):
    """A byte-order mark as the file's first character, which every parser skips, is read like any file."""
    write(tmp_path, "ci.yml", BOM + workflow(call(uses)))
    checker = ReferenceChecker(tmp_path)
    assert [call.reference for call in checker.allowed] == ([uses] if allowed else [])
    assert len(checker.findings) == (0 if allowed else 1)


def test_symbolic_link_fails(tmp_path: Path):
    """A workflow file that is a symbolic link fails, even to an allowed workflow, and so does a dangling one."""
    target = write(tmp_path, "ci.yml", workflow(call(SHARED_CALL)))
    (target.parent / "linked.yml").symlink_to(target.name)
    (target.parent / "dangling.yml").symlink_to("nowhere.yml")
    assert findings(tmp_path) == [
        ".github/workflows/dangling.yml: can't read it as a workflow: a symbolic link, which the check doesn't follow",
        ".github/workflows/linked.yml: can't read it as a workflow: a symbolic link, which the check doesn't follow",
    ]


def test_linked_workflows_directory_fails(tmp_path: Path):
    """A .github/workflows that is a symbolic link fails rather than be followed."""
    write(tmp_path / "elsewhere", "ci.yml", workflow(call(SHARED_CALL)))
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / "workflows").symlink_to(tmp_path / "elsewhere" / ".github" / "workflows")
    assert findings(tmp_path) == [".github/workflows: a symbolic link, which the check doesn't follow"]


@pytest.mark.parametrize("create", [False, True], ids=["no-directory", "empty-directory"])
def test_no_workflow_file_fails(tmp_path: Path, create: bool):
    """The check's own caller is a workflow file: with none, the checkout is wrong, and the check can't pass."""
    if create:
        (tmp_path / ".github" / "workflows").mkdir(parents=True)
    assert findings(tmp_path) == [
        ".github/workflows: no workflow file; this check's own caller is one, so the checkout is missing them"
    ]


# --- The command ---


def test_command_prints_one_line_per_call_and_fails(tmp_path: Path):
    """Each call on its own line, allowed or not, in file order; the unreadable file on one line; exit 1."""
    write(tmp_path, "a.yml", workflow(call(LOCAL_CALL, "local") + call(f"{SHARED}@main", "main")))
    write(tmp_path, "b.yml", "jobs: [\n")
    write(tmp_path, "c.yml", workflow(call(SHARED_CALL, "shared") + call("other/repo/.github/workflows/x.yml@v1")))
    result = run(tmp_path)
    assert result.returncode == 1, result.stdout
    lines = result.stdout.splitlines()
    assert lines[:3] == [
        f'allowed: .github/workflows/a.yml: job "local": "{LOCAL_CALL}"',
        f'allowed: .github/workflows/c.yml: job "shared": "{SHARED_CALL}"',
        f'not allowed: .github/workflows/a.yml: job "main": "{SHARED}@main": infrahouse/workflows at "main", not v1',
    ]
    # PyYAML's own message follows, on the same line.
    assert lines[3].startswith("not allowed: .github/workflows/b.yml: can't read it as a workflow: not valid YAML: ")
    assert lines[4:] == [
        f'not allowed: .github/workflows/c.yml: job "ci": "other/repo/.github/workflows/x.yml@v1": {ANOTHER}',
        "3 reusable-workflow call(s) not allowed, or workflow file(s) the check can't read."
        f" A job may call {ALLOWED}, exactly; nothing else.",
    ]
    assert result.stderr == ""


def test_command_passes(tmp_path: Path):
    """Every call allowed: exit 0, with a count."""
    write(tmp_path, "ci.yml", workflow(call(LOCAL_CALL, "local") + call(SHARED_CALL, "shared")))
    write(tmp_path, "empty.yml", "")
    result = run(tmp_path)
    assert result.returncode == 0, result.stdout
    assert result.stdout.splitlines() == [
        f'allowed: .github/workflows/ci.yml: job "local": "{LOCAL_CALL}"',
        f'allowed: .github/workflows/ci.yml: job "shared": "{SHARED_CALL}"',
        "2 reusable-workflow call(s) in 2 file(s), each one allowed.",
    ]


def test_command_annotates_in_github_actions(tmp_path: Path):
    """
    In GitHub Actions each finding is an error annotation on its file, on one line: a job ID or a reference can't
    start a workflow command of its own.
    """
    write(tmp_path, "ci,1.yml", workflow(call(f"{SHARED}@main", job='"evil\\n::add-mask::x 100%"')))
    result = run(tmp_path, env={"GITHUB_ACTIONS": "true"})
    assert result.returncode == 1
    lines = result.stdout.splitlines()
    assert lines[0] == (
        "::error file=.github/workflows/ci%2C1.yml,title=Workflow reference::.github/workflows/ci,1.yml:"
        f' job "evil\\n::add-mask::x 100%25": "{SHARED}@main": infrahouse/workflows at "main", not v1'
    )
    assert not any(line.startswith("::add-mask::") for line in lines)


def test_command_reads_the_current_directory_by_default(tmp_path: Path):
    """Without an argument, as the shared workflow's step runs it, the check reads the working directory."""
    write(tmp_path, "ci.yml", workflow(call(f"{SHARED}@main")))
    result = subprocess.run([sys.executable, str(SCRIPT)], cwd=tmp_path, capture_output=True, text=True, check=False)
    assert result.returncode == 1
    assert '.github/workflows/ci.yml: job "ci"' in result.stdout


# --- The shared workflow, its caller and its self-test ---


@pytest.fixture(name="shared")
def fixture_shared() -> Workflow:
    """workflow-reference-check.yml, parsed."""
    return Workflow.shared(SHARED_WORKFLOW)


@pytest.fixture(name="script_checkout")
def fixture_script_checkout(tmp_path: Path) -> str:
    """
    The script, committed in workflow-reference-check/ of a workspace, as the second checkout leaves it.

    :return: The commit's SHA.
    """
    checkout = tmp_path / SCRIPT_PATH
    checkout.mkdir()
    (checkout / "scripts").mkdir()
    (checkout / "scripts" / SCRIPT.name).write_bytes(SCRIPT.read_bytes())
    git = ["git", "-C", str(checkout), "-c", "user.name=test", "-c", "user.email=test@example.com"]
    subprocess.run(git[:3] + ["init", "-q"], check=True)
    subprocess.run(git + ["add", "."], check=True)
    subprocess.run(git + ["commit", "-q", "-m", "the script"], check=True)
    return subprocess.run(git + ["rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()


def venv(directory: Path):
    """
    Point RUNNER_TEMP's virtualenv at this test's Python, which has PyYAML, as the install step leaves it.

    :param directory: The directory that plays RUNNER_TEMP.
    """
    python = directory / "venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text(f'#!/usr/bin/env bash\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
    python.chmod(0o755)


@pytest.mark.parametrize(
    "jobs, returncode",
    [(call(SHARED_CALL) + call(LOCAL_CALL, "local"), 0), (call(f"{SHARED}@main"), 1)],
    ids=["allowed", "forbidden"],
)
def test_check_step_runs_the_checked_out_script(tmp_path: Path, script_checkout: str, jobs: str, returncode: int):
    """The check step runs the script from workflow-reference-check/ on repository/, from the workspace."""
    step = WorkflowStep(tmp_path, SHARED_WORKFLOW, CHECK_JOB)
    write(tmp_path / CALLER_PATH, "ci.yml", workflow(jobs))
    venv(tmp_path / "runner-temp")
    result = step.run(CHECK_STEP, env={"WORKFLOW_SHA": script_checkout, "RUNNER_TEMP": str(tmp_path / "runner-temp")})
    assert result.returncode == returncode, result.stdout + result.stderr
    assert '.github/workflows/ci.yml: job "ci"' in result.stdout


def test_check_step_refuses_a_script_at_another_commit(tmp_path: Path, script_checkout: str):
    """A script checked out at anything but the check's own commit doesn't run."""
    step = WorkflowStep(tmp_path, SHARED_WORKFLOW, CHECK_JOB)
    write(tmp_path / CALLER_PATH, "ci.yml", workflow(call(SHARED_CALL)))
    venv(tmp_path / "runner-temp")
    other = "0" * 40
    result = step.run(CHECK_STEP, env={"WORKFLOW_SHA": other, "RUNNER_TEMP": str(tmp_path / "runner-temp")})
    assert result.returncode == 1
    assert result.stdout.splitlines() == [
        f"::error::The script was checked out at {script_checkout}, not at the check's commit {other}"
    ]


@pytest.mark.parametrize(
    "repository, sha, error",
    [
        ("infrahouse/workflows", "", "job.workflow_sha isn't a full commit SHA: ''"),
        ("infrahouse/workflows", "v1", "job.workflow_sha isn't a full commit SHA: 'v1'"),
        ("infrahouse/workflows", SHA[:7], f"job.workflow_sha isn't a full commit SHA: '{SHA[:7]}'"),
        ("infrahouse/workflows", SHA.upper(), f"job.workflow_sha isn't a full commit SHA: '{SHA.upper()}'"),
        ("", SHA, "job.workflow_repository isn't an owner/repository: ''"),
        ("workflows", SHA, "job.workflow_repository isn't an owner/repository: 'workflows'"),
    ],
    ids=["empty-sha", "tag", "short-sha", "upper-case-sha", "empty-repository", "no-owner"],
)
def test_own_commit_step_refuses_what_isnt_a_commit(tmp_path: Path, repository: str, sha: str, error: str):
    """An empty or partial ref would make the script's checkout take the default branch: the job stops first."""
    step = WorkflowStep(tmp_path, SHARED_WORKFLOW, CHECK_JOB)
    result = step.run(OWN_COMMIT_STEP, env={"WORKFLOW_REPOSITORY": repository, "WORKFLOW_SHA": sha})
    assert result.returncode == 1
    assert result.stdout.splitlines()[-1] == f"::error::{error}"


def test_own_commit_step_prints_the_commit(tmp_path: Path):
    """A full SHA of a repository passes, and the log shows which commit's script the job runs."""
    step = WorkflowStep(tmp_path, SHARED_WORKFLOW, CHECK_JOB)
    result = step.run(OWN_COMMIT_STEP, env={"WORKFLOW_REPOSITORY": "infrahouse/workflows", "WORKFLOW_SHA": SHA})
    assert result.returncode == 0, result.stdout
    assert result.stdout.splitlines() == [f"The check: infrahouse/workflows at {SHA}"]


def test_steps_in_order(shared: Workflow):
    """The commit is checked before the script is checked out, and the script is checked out before it runs."""
    names = [step.get("name") for step in shared.jobs[CHECK_JOB]["steps"]]
    assert names.index(OWN_COMMIT_STEP) < names.index(SCRIPT_CHECKOUT_STEP) < names.index(CHECK_STEP)
    assert shared.step(CHECK_JOB, OWN_COMMIT_STEP)["env"] == {
        "WORKFLOW_REPOSITORY": "${{ job.workflow_repository }}",
        "WORKFLOW_SHA": "${{ job.workflow_sha }}",
    }
    assert shared.step(CHECK_JOB, CHECK_STEP)["env"] == {"WORKFLOW_SHA": "${{ job.workflow_sha }}"}


def test_workflow_takes_nothing(shared: Workflow):
    """No input, no secret, and only contents: read: the check reads the repository and nothing else."""
    assert shared.triggers == {"workflow_call": None}
    assert shared.document["permissions"] == {"contents": "read"}
    assert list(shared.jobs) == [CHECK_JOB]
    job = shared.jobs[CHECK_JOB]
    assert "permissions" not in job
    assert "environment" not in job
    assert "name" not in job, "the check is named by the job's ID"
    text = (ROOT / ".github" / "workflows" / SHARED_WORKFLOW).read_text(encoding="utf-8")
    assert "secrets." not in text and "github.token" not in text, "no expression reads a secret or the token"


def test_workflow_runs_on_the_self_hosted_runners(shared: Workflow):
    """The shared workflows' runners: the organization has no GitHub-hosted minutes for private repositories."""
    assert shared.jobs[CHECK_JOB]["runs-on"] == ["self-hosted", "Linux", "noble"]


def test_checkouts_keep_no_credentials(shared: Workflow):
    """
    The caller's repository at the event's commit, in repository/; the script alone at this workflow's commit, in
    workflow-reference-check/ beside it, which nothing in the caller's repository can reach. Neither keeps a token.
    """
    caller = shared.step(CHECK_JOB, "Checkout the repository")
    script = shared.step(CHECK_JOB, SCRIPT_CHECKOUT_STEP)
    assert caller["uses"] == script["uses"]
    assert caller["uses"].startswith("actions/checkout@")
    assert caller["with"] == {"path": CALLER_PATH, "persist-credentials": False}
    assert script["with"] == {
        "repository": "${{ job.workflow_repository }}",
        "ref": "${{ job.workflow_sha }}",
        "path": SCRIPT_PATH,
        "sparse-checkout": "/scripts/check_workflow_references.py",
        "sparse-checkout-cone-mode": False,
        "persist-credentials": False,
    }
    assert "/" not in CALLER_PATH and "/" not in SCRIPT_PATH and CALLER_PATH != SCRIPT_PATH


def test_pyyaml_is_pinned_by_hash(shared: Workflow):
    """PyYAML from its wheels' SHA-256, in the job's own virtualenv, which comes first on the PATH."""
    step = shared.step(CHECK_JOB, "Install PyYAML")
    requirements = step["env"]["REQUIREMENTS"].replace("\\\n", " ").split()
    assert requirements[0] == "PyYAML==6.0.5"
    assert all(len(item) == len("--hash=sha256:") + 64 for item in requirements[1:])
    assert len(requirements) == 3
    assert "--require-hashes --only-binary :all: --no-deps" in step["run"]
    assert '"$RUNNER_TEMP/venv/bin/python" -I' in shared.step(CHECK_JOB, CHECK_STEP)["run"]


def test_readme_caller_is_the_file_github_control_pushes(tmp_path: Path, shared: Workflow):
    """README.md's caller, byte for byte, the check it reports, and the check passing on the caller itself."""
    text = README.read_text(encoding="utf-8")
    section = text[text.index(f"### `{SHARED_WORKFLOW}`") :]
    assert section.split("```yaml\n", 1)[1].split("```", 1)[0] == CALLER
    caller = yaml.safe_load(CALLER)
    assert caller[True] == {"pull_request": None, "merge_group": None}, "no branch or path filter"
    assert caller["permissions"] == {"contents": "read"}
    assert caller["jobs"] == {CALLER_JOB: {"uses": f"infrahouse/workflows/.github/workflows/{SHARED_WORKFLOW}@v1"}}
    assert f"{CALLER_JOB} / {list(shared.jobs)[0]}" == CHECK_NAME
    assert f"The check is `{CHECK_NAME}`" in section
    write(tmp_path, "workflow-references.yml", CALLER)
    ReferenceChecker(tmp_path).verify()


def test_self_test_runs_the_check_on_this_repository(self_test: Workflow):
    """The self-test calls the shared workflow by local path, granting contents: read, under a job of its own name."""
    self_test.assert_calls(SELF_TEST_JOB, SHARED_WORKFLOW)
    assert self_test.jobs[SELF_TEST_JOB]["permissions"] == {"contents": "read"}
    assert "if" not in self_test.jobs[SELF_TEST_JOB], "it runs on every pull request and every push to main"
    assert SELF_TEST_JOB != CALLER_JOB


def test_pin_check_skips_the_managed_caller():
    """github-control pushes the caller here, at @v1, which the pin check would refuse: the Makefile excludes it."""
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    managed = next(line for line in makefile.splitlines() if line.startswith("MANAGED_WORKFLOWS ?="))
    assert ".github/workflows/workflow-references.yml" in managed.split()
