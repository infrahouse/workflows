"""
Check which variables module CI or CD gives the step that runs a make target, in the module self-tests.

terraform-module-ci.yml gives GITHUB_TOKEN (from GH_TOKEN) to its three make steps, the test secrets to the test step
only, by name, empty when the caller has none (the self-tests pass none), and Google's variables to the test step only,
and only with workload identity. terraform-module-cd.yml gives its bootstrap step none of them. Each of the fixture's
targets runs this first, so a self-test fails when a step gets a variable it shouldn't, or lacks one it should. It
prints variable names, and whether each is unset, empty or not empty; never a value. Outside a GitHub Actions job it
checks nothing.

Usage::

    python3 ci_env.py {bootstrap,lint,test} [--google-provider PROVIDER ...]

The workflow is the job's ID, GITHUB_JOB: ``terraform`` in module CI, ``publish`` in module CD. Only module CI's test
step expects Google's variables, when ``--google-provider`` is given. The test target passes the fixture's pytest
options too; the other two are ignored here.
"""

import argparse
import os
import sys
from typing import Dict, List, Mapping, Optional, Sequence

UNSET = "unset"
EMPTY = "empty"
NOT_EMPTY = "not empty"

GITHUB_TOKEN = "GITHUB_TOKEN"
TEST_SECRETS = ("CI_TEST_TOKEN", "OPENVPN_CLIENT_SECRET")
GOOGLE = ("GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_PROJECT")
# The test step's own variables for the Google inputs, which it unsets before make.
TEST_STEP_INTERNAL = ("GCP_CREDENTIALS_FILE", "GCP_PROJECT_ID")
STEPS = ("bootstrap", "lint", "test")
# GITHUB_JOB, the called workflow's job ID, and the make steps each workflow runs.
WORKFLOW_STEPS = {"terraform": STEPS, "publish": ("bootstrap",)}


class StepEnvironmentError(Exception):
    """A step has a variable it shouldn't, or lacks one it should."""


class StepEnvironment:
    """The variables of one make step, against what module CI or CD should give that step."""

    def __init__(self, job: str, step: str, google: bool, environ: Mapping[str, str]):
        """
        :param job: The job's ID, GITHUB_JOB: ``terraform`` (module CI) or ``publish`` (module CD).
        :param step: The make target's step: bootstrap, lint or test.
        :param google: Whether the self-test passes workload identity inputs.
        :param environ: The step's environment.
        :raises ValueError: If the job is neither workflow's, the workflow runs no such step, or ``google`` is set for
            another step than module CI's test step.
        """
        if job not in WORKFLOW_STEPS:
            raise ValueError(f"Unknown job {job!r}; expected one of {', '.join(WORKFLOW_STEPS)}")
        if step not in WORKFLOW_STEPS[job]:
            raise ValueError(f"The {job} job runs no {step} step")
        if google and (job, step) != ("terraform", "test"):
            raise ValueError("Only module CI's test step gets Google's variables")
        self._job = job
        self._step = step
        self._google = google
        self._environ = environ

    # --- Public properties ---

    @property
    def actual(self) -> Dict[str, str]:
        """Each checked variable's state in this step: unset, empty or not empty."""
        return {name: self._state(name) for name in self.expected}

    @property
    def expected(self) -> Dict[str, str]:
        """Each checked variable's expected state in this step. The self-tests pass no secret, so a secret is empty."""
        ci = self._job == "terraform"
        expected = {GITHUB_TOKEN: EMPTY if ci else UNSET}
        for name in TEST_SECRETS:
            expected[name] = EMPTY if ci and self._step == "test" else UNSET
        for name in GOOGLE:
            expected[name] = NOT_EMPTY if self._google else UNSET
        for name in TEST_STEP_INTERNAL:
            expected[name] = UNSET
        return expected

    @property
    def report(self) -> List[str]:
        """One line per checked variable: its name and state. Never its value."""
        return [f"{self._job}/{self._step}: {name}: {state}" for name, state in self.actual.items()]

    # --- Public methods ---

    def check(self) -> None:
        """
        Compare the step's variables with what the workflow should give it.

        :raises StepEnvironmentError: If any variable's state differs.
        """
        actual = self.actual
        wrong = [
            f"{name} is {actual[name]}, expected {state}"
            for name, state in self.expected.items()
            if actual[name] != state
        ]
        if wrong:
            raise StepEnvironmentError(f"The {self._job} job's {self._step} step's variables: " + "; ".join(wrong))

    # --- Private methods ---

    def _state(self, name: str) -> str:
        if name not in self._environ:
            return UNSET
        return EMPTY if self._environ[name] == "" else NOT_EMPTY


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    """
    Parse the command line.

    :param argv: The arguments, without the program name; ``sys.argv[1:]`` when None.
    :return: The parsed arguments.
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("step", choices=STEPS)
    parser.add_argument("--google-provider")
    parser.add_argument("--google-service-account")
    parser.add_argument("--google-project")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> None:
    """
    Check the step's variables, in a GitHub Actions job.

    :param argv: The arguments, without the program name; ``sys.argv[1:]`` when None.
    """
    args = parse_args(argv)
    if os.environ.get("GITHUB_ACTIONS") != "true":
        print(f"ci_env.py: not in a GitHub Actions job; the {args.step} step's variables are not checked")
        return
    environment = StepEnvironment(
        os.environ.get("GITHUB_JOB", ""), args.step, google=args.google_provider is not None, environ=os.environ
    )
    print("\n".join(environment.report))
    try:
        environment.check()
    except StepEnvironmentError as error:
        print(f"::error::{error}")
        sys.exit(1)
    print(f"ci_env.py: the {args.step} step's variables are as the workflow should give them")


if __name__ == "__main__":
    main()
