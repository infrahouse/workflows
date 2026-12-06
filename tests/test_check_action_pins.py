"""Tests of scripts/check_action_pins.py."""

from pathlib import Path

import pytest
from click.testing import CliRunner

from check_action_pins import PinChecker, PinCheckError, UnpinnedReferenceError, main

CHECKOUT_SHA = "fbc6f3992d24b796d5a048ff273f7fcc4a7b6c09"
PINNED = f"actions/checkout@{CHECKOUT_SHA}"


def write_workflow(directory: Path, steps: str, name: str = "ci.yml") -> Path:
    """Write a workflow with one job whose steps are ``steps``, already indented."""
    path = directory / name
    path.write_text(
        "---\n"
        "name: CI\n"
        "on:\n"
        "  pull_request:\n"
        "jobs:\n"
        "  test:\n"
        "    runs-on: ubuntu-latest\n"
        "    steps:\n"
        f"{steps}",
        encoding="utf-8",
    )
    return path


def reasons(path: Path) -> list:
    """The reasons of every violation in ``path``."""
    return [violation.reason for violation in PinChecker([path]).violations]


@pytest.mark.parametrize(
    "step",
    [
        f"      - uses: {PINNED}  # v5.1.0\n",
        f"      - uses: {PINNED} # v5.1.0\n",  # Renovate writes one space before the comment
        f'      - uses: "{PINNED}"  # v5.1.0\n',
        f"      - name: Checkout\n        uses: {PINNED}  # v5.1.0\n",
        "      - uses: ./.github/actions/python\n",
        f"      - uses: google/osv-scanner-action/osv-scanner-action@{CHECKOUT_SHA}  # v2.3.8\n",
        "      - uses: ./.github/actions/x..y\n",  # ".." inside a name, not a path component
    ],
)
def test_pinned_or_local_passes(tmp_path, step):
    """A full SHA with a full version comment, or a local reference, passes."""
    path = write_workflow(tmp_path, step)
    PinChecker([path]).verify()
    assert len(PinChecker([path]).references) == 1


def test_reusable_workflow_call_by_local_path_passes(tmp_path):
    """A job that calls a reusable workflow of this repository needs no pin."""
    path = tmp_path / "self-test.yml"
    path.write_text(
        "---\non:\n  pull_request:\njobs:\n  ci:\n    uses: ./.github/workflows/terraform-module-ci.yml\n",
        encoding="utf-8",
    )
    PinChecker([path]).verify()


@pytest.mark.parametrize(
    "step, reason",
    [
        ("      - uses: actions/checkout@v5\n", "'v5' is not a full 40-character commit SHA"),
        ("      - uses: actions/checkout@v5.1.0  # v5.1.0\n", "'v5.1.0' is not a full 40-character commit SHA"),
        ("      - uses: actions/checkout@main\n", "'main' is not a full 40-character commit SHA"),
        ("      - uses: actions/checkout@fbc6f39  # v5.1.0\n", "'fbc6f39' is not a full 40-character commit SHA"),
        (
            f"      - uses: actions/checkout@{CHECKOUT_SHA.upper()}  # v5.1.0\n",
            f"'{CHECKOUT_SHA.upper()}' is not a full 40-character commit SHA",
        ),
        ("      - uses: actions/checkout\n", "no @<ref>; pin it to a full commit SHA"),
        (
            f"      - uses: {PINNED}\n",
            "no version comment; end the line with the full version, e.g. '# v5.0.1'",
        ),
        (f"      - uses: {PINNED}  # v5\n", "comment '# v5' is not a full version like '# v5.0.1'"),
        (f"      - uses: {PINNED}  # 5.1.0\n", "comment '# 5.1.0' is not a full version like '# v5.0.1'"),
        (
            f"      - uses: {PINNED}  # v5.1.0 latest\n",
            "comment '# v5.1.0 latest' is not a full version like '# v5.0.1'",
        ),
        (
            "      - uses: docker://alpine:3.20\n",
            "a docker:// image; use an action pinned to a commit SHA instead",
        ),
        ("      - uses: ./../other/action\n", "a local path with '..' in it; keep it inside the repository"),
        (
            "      - uses: ./.github/actions/../../../other\n",
            "a local path with '..' in it; keep it inside the repository",
        ),
    ],
)
def test_unpinned_step_fails(tmp_path, step, reason):
    """A tag, a branch, a short or upper-case SHA, a missing or partial version comment, or `..` in ./ fails."""
    path = write_workflow(tmp_path, step)
    assert reasons(path) == [reason]
    with pytest.raises(UnpinnedReferenceError) as exc_info:
        PinChecker([path]).verify()
    assert exc_info.value.violations[0].line == 9


def test_reusable_workflow_call_by_tag_fails(tmp_path):
    """A call to another repository's reusable workflow by tag fails, like Google's OSV workflow today."""
    path = tmp_path / "vuln-scanner.yml"
    path.write_text(
        "---\n"
        "on:\n"
        "  pull_request:\n"
        "jobs:\n"
        "  vulnerability-check:\n"
        '    uses: "google/osv-scanner-action/.github/workflows/osv-scanner-reusable.yml@v2.3.0"\n',
        encoding="utf-8",
    )
    assert reasons(path) == ["'v2.3.0' is not a full 40-character commit SHA"]


def test_flow_mapping_fails(tmp_path):
    """A uses: the line scan can't read fails, though it is pinned."""
    path = write_workflow(tmp_path, f"      - {{name: Checkout, uses: {PINNED}}}\n")
    violations = PinChecker([path]).violations
    assert [(v.line, v.ref, v.reason) for v in violations] == [
        (None, PINNED, "a uses: this check can't read; write it on its own line")
    ]


def test_uses_in_comment_is_ignored(tmp_path):
    """A commented-out uses: is not a reference."""
    path = write_workflow(tmp_path, f"      # - uses: actions/checkout@v5\n      - uses: {PINNED}  # v5.1.0\n")
    PinChecker([path]).verify()


def test_every_violation_is_reported(tmp_path):
    """The check reports every unpinned reference of every file, not only the first."""
    write_workflow(tmp_path, "      - uses: actions/checkout@v5\n      - uses: actions/setup-python@v6\n", "a.yml")
    write_workflow(tmp_path, "      - uses: hashicorp/setup-terraform@v3\n", "b.yaml")
    with pytest.raises(UnpinnedReferenceError) as exc_info:
        PinChecker([tmp_path]).verify()
    assert [(v.path.name, v.line, v.ref) for v in exc_info.value.violations] == [
        ("a.yml", 9, "actions/checkout@v5"),
        ("a.yml", 10, "actions/setup-python@v6"),
        ("b.yaml", 9, "hashicorp/setup-terraform@v3"),
    ]


def test_directory_checks_yml_and_yaml_only(tmp_path):
    """A directory's *.yml and *.yaml files are checked, other files are not."""
    write_workflow(tmp_path, f"      - uses: {PINNED}  # v5.1.0\n", "a.yml")
    write_workflow(tmp_path, f"      - uses: {PINNED}  # v5.1.0\n", "b.yaml")
    (tmp_path / "README.md").write_text("uses: actions/checkout@v5\n", encoding="utf-8")
    checker = PinChecker([tmp_path])
    assert [workflow.path.name for workflow in checker.files] == ["a.yml", "b.yaml"]
    checker.verify()


def test_excluded_file_is_not_checked(tmp_path):
    """An excluded file is skipped; the others are still checked."""
    managed = write_workflow(tmp_path, "      - uses: actions/checkout@v4\n", "managed.yml")
    write_workflow(tmp_path, f"      - uses: {PINNED}  # v5.1.0\n", "ci.yml")
    PinChecker([tmp_path], exclude=[managed]).verify()
    with pytest.raises(UnpinnedReferenceError):
        PinChecker([tmp_path]).verify()


def test_no_workflow_files_fails(tmp_path):
    """Paths without a workflow file fail instead of passing an empty check."""
    with pytest.raises(PinCheckError) as exc_info:
        PinChecker([tmp_path]).verify()
    assert "No workflow files to check" in str(exc_info.value)


def test_cli_passes(tmp_path):
    """The command exits 0 and counts the references it checked."""
    path = write_workflow(tmp_path, f"      - uses: {PINNED}  # v5.1.0\n      - uses: ./.github/actions/x\n")
    result = CliRunner().invoke(main, [str(path)])
    assert result.exit_code == 0, result.output
    assert "2 uses: in 1 file(s): every one local or pinned." in result.output


def test_cli_fails_and_lists_violations(tmp_path):
    """The command exits 1 and prints each violation with its file and line."""
    path = write_workflow(tmp_path, "      - uses: actions/checkout@v5\n")
    result = CliRunner().invoke(main, [str(path)])
    assert result.exit_code == 1
    assert f"{path}:9: actions/checkout@v5: 'v5' is not a full 40-character commit SHA" in result.output
    assert "1 uses: reference(s) not pinned" in result.output


def test_cli_fails_without_workflow_files(tmp_path):
    """The command exits 1 when the paths hold no workflow file."""
    result = CliRunner().invoke(main, [str(tmp_path)])
    assert result.exit_code == 1
    assert "No workflow files to check" in result.output


def test_cli_exclude(tmp_path):
    """--exclude skips a file."""
    managed = write_workflow(tmp_path, "      - uses: actions/checkout@v4\n", "managed.yml")
    write_workflow(tmp_path, f"      - uses: {PINNED}  # v5.1.0\n", "ci.yml")
    result = CliRunner().invoke(main, ["--exclude", str(managed), str(tmp_path)])
    assert result.exit_code == 0, result.output
