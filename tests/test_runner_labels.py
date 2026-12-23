"""
Tests of the runner labels the workflows ask for: a job for the organization's self-hosted runners asks for ``noble``.

GitHub gives a job to any runner that has every label the job asks for. terraform-aws-actions-runner's integration
tests register runners with ``self-hosted``, ``Linux`` and ``X64`` in the organization, in the test account, so a job
that asks for no more than those can run on one of them (SEC-100). Only the production pools' runners have ``noble``.
"""

import json
from typing import Dict, List, Union

import pytest

from test_module_templates import WORKFLOWS, Workflow

RUNS_ON = "runs-on"


class LabelledWorkflow(Workflow):
    """A workflow file, with the runner labels it asks for: its jobs', and the default of its ``runs-on`` input."""

    # --- Public properties ---

    @property
    def without_noble(self) -> Dict[str, List[str]]:
        """What asks for a self-hosted runner without ``noble``, with its labels: job IDs, and the input."""
        return {
            source: labels
            for source, labels in {**self._jobs, **self._input_default}.items()
            if "self-hosted" in labels and "noble" not in labels
        }

    # --- Private properties ---

    @property
    def _input_default(self) -> Dict[str, List[str]]:
        """The labels in the default of the ``runs-on`` input, which is JSON, if the workflow has the input."""
        if "workflow_call" not in self.triggers or RUNS_ON not in self.inputs:
            return {}
        return {f"inputs.{RUNS_ON}": self._labels(json.loads(self.inputs[RUNS_ON]["default"]))}

    @property
    def _jobs(self) -> Dict[str, List[str]]:
        """
        Each job's labels, by job ID, except the jobs that call a workflow. A job that takes its labels from the input
        has the expression as its only label.
        """
        return {job: self._labels(value[RUNS_ON]) for job, value in self.jobs.items() if RUNS_ON in value}

    # --- Private methods ---

    @staticmethod
    def _labels(runs_on: Union[str, List[str], dict]) -> List[str]:
        """
        The labels of a ``runs-on``.

        :param runs_on: A label, a list of labels, or a mapping with either in its ``labels``.
        :return: The labels.
        """
        value = runs_on.get("labels", []) if isinstance(runs_on, dict) else runs_on
        return [value] if isinstance(value, str) else value


@pytest.mark.parametrize("name", sorted(path.name for path in WORKFLOWS.glob("*.y*ml")))
def test_self_hosted_comes_with_noble(name: str):
    """No job, and no ``runs-on`` input's default, can land on a module test's runner."""
    assert LabelledWorkflow.shared(name).without_noble == {}


@pytest.mark.parametrize(
    "runs_on, found",
    [
        ("ubuntu-latest", False),
        ('["self-hosted", "Linux", "noble"]', False),
        ("{labels: [self-hosted, noble]}", False),
        ("self-hosted", True),
        ('["self-hosted", "Linux"]', True),
        ("{group: default, labels: self-hosted}", True),
    ],
)
def test_finds_a_job_without_noble(tmp_path, runs_on: str, found: bool):
    """Every form of a job's ``runs-on``: a label, a list, a mapping."""
    path = tmp_path / "workflow.yml"
    path.write_text(f"on: push\njobs:\n  scan:\n    runs-on: {runs_on}\n", encoding="utf-8")
    assert list(LabelledWorkflow(path).without_noble) == (["scan"] if found else [])


@pytest.mark.parametrize(
    "default, found",
    [
        ('"ubuntu-24.04"', False),
        ('["self-hosted", "Linux", "noble"]', False),
        ('"self-hosted"', True),
        ('["self-hosted", "Linux"]', True),
    ],
)
def test_finds_an_input_default_without_noble(tmp_path, default: str, found: bool):
    """The default of a ``runs-on`` input, which is JSON in a string; the job that uses it is no finding of its own."""
    path = tmp_path / "workflow.yml"
    path.write_text(
        "on:\n  workflow_call:\n    inputs:\n      runs-on:\n        type: string\n"
        f"        default: '{default}'\n"
        "jobs:\n  test:\n    runs-on: ${{ fromJSON(inputs.runs-on) }}\n",
        encoding="utf-8",
    )
    assert list(LabelledWorkflow(path).without_noble) == (["inputs.runs-on"] if found else [])
