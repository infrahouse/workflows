"""
Check what python-ci.yml gives the step that runs a make target, in the python-ci self-test.

The self-test passes no role-arn, so no step may have AWS credentials. python-ci.yml reads no secret, so no step has a
GitHub token in its variables, and its checkout leaves none in git's configuration. The step's python3 must be
setup-python's (``pythonLocation``), so the virtualenv is the matrix's version. In the test step, terraform must be the
version the self-test passes. Each of the fixture's targets runs this first. It prints variable names and versions,
never a value. Outside a GitHub Actions job it checks nothing.

Usage::

    python3 step_env.py {bootstrap,lint,test} [--terraform-version VERSION]
"""

import argparse
import json
import os
import subprocess
import sys
from typing import List, Mapping, Optional, Sequence

STEPS = ("bootstrap", "lint", "test")
# What configure-aws-credentials would set, with a role.
AWS_VARIABLES = (
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_ROLE_ARN",
    "AWS_WEB_IDENTITY_TOKEN_FILE",
)
TOKEN_VARIABLES = ("GITHUB_TOKEN", "GH_TOKEN")


class PythonCiStep:
    """One make step of python-ci.yml, against what the self-test should give it."""

    def __init__(self, step: str, environ: Mapping[str, str], terraform_version: Optional[str] = None):
        """
        :param step: The make target's step: bootstrap, lint or test.
        :param environ: The step's environment.
        :param terraform_version: The Terraform version the test step must have; only for the test step.
        :raises ValueError: If the step is none of python-ci's, or a Terraform version is given for another step.
        """
        if step not in STEPS:
            raise ValueError(f"Unknown step {step!r}; expected one of {', '.join(STEPS)}")
        if terraform_version and step != "test":
            raise ValueError("Only the test step checks the Terraform version")
        self._step = step
        self._environ = environ
        self._terraform_version = terraform_version

    # --- Public methods ---

    def problems(self) -> List[str]:
        """
        Everything wrong with the step: credentials it shouldn't have, and the wrong python3 or terraform.

        :return: One line per problem; empty if the step is as expected.
        """
        found = [f"{name} is set" for name in AWS_VARIABLES + TOKEN_VARIABLES if name in self._environ]
        if self._git_extra_headers():
            found.append("git's configuration has an extraheader: the checkout kept its token")
        python = self._environ.get("pythonLocation")
        if not python or os.path.realpath(sys.prefix) != os.path.realpath(python):
            found.append(f"python3 is {sys.prefix}, not setup-python's ({python or 'pythonLocation unset'})")
        if self._terraform_version:
            actual = self._terraform()
            if actual != self._terraform_version:
                found.append(f"terraform is {actual}, not {self._terraform_version}")
        return found

    def summary(self) -> str:
        """
        What the step was checked for, for the log of a step that passed.

        :return: One line.
        """
        checked = f", terraform {self._terraform_version}" if self._terraform_version else ""
        return f"{self._step}: no AWS credentials, no token, setup-python's python3{checked}"

    # --- Private methods ---

    @staticmethod
    def _git_extra_headers() -> str:
        """
        The extraheader entries in git's configuration, as the checkout would leave its token.

        :return: ``git config``'s output; empty if there are none.
        """
        result = subprocess.run(
            ["git", "config", "--get-regexp", r"^http\..*\.extraheader$"],
            capture_output=True,
            text=True,
            check=False,
        )
        return result.stdout.strip()

    @staticmethod
    def _terraform() -> str:
        """
        The version of the terraform on the PATH.

        :return: The version, or ``not found``.
        """
        try:
            result = subprocess.run(["terraform", "version", "-json"], capture_output=True, text=True, check=True)
        except FileNotFoundError:
            return "not found"
        return json.loads(result.stdout)["terraform_version"]


def main(argv: Sequence[str], environ: Mapping[str, str]) -> int:
    """
    Check the step, in a GitHub Actions job only, and print the result.

    :param argv: The arguments, without the program's name.
    :param environ: The environment.
    :return: The exit status: 0 if the step is as expected or this isn't a job, 1 otherwise.
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", maxsplit=1)[0].strip())
    parser.add_argument("step", choices=STEPS)
    parser.add_argument("--terraform-version")
    args = parser.parse_args(argv)
    if environ.get("GITHUB_ACTIONS") != "true":
        print(f"{args.step}: not in a GitHub Actions job; nothing to check")
        return 0
    step = PythonCiStep(args.step, environ, args.terraform_version)
    problems = step.problems()
    for problem in problems:
        print(f"::error::{args.step}: {problem}")
    if not problems:
        print(step.summary())
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], os.environ))
