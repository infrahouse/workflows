"""
A shared workflow's step, run outside a job: its script, as the runner runs it, with stand-in commands first on the
PATH and a GITHUB_OUTPUT, GITHUB_PATH and GITHUB_ENV of its own. The publishing and Terraform root workflows' tests
use it.
"""

import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional

from test_module_templates import Workflow


class WorkflowStep:
    """The steps of one job of a shared workflow, run in a directory of their own."""

    def __init__(self, directory: Path, workflow: str, job: str):
        """
        :param directory: The steps' working directory, with the stand-ins in its bin/.
        :param workflow: The shared workflow's file name.
        :param job: The job's ID.
        """
        self._directory = directory
        self._workflow = Workflow.shared(workflow)
        self._job = job
        self._bin = directory / "bin"
        self._bin.mkdir()
        self._output = directory / "github_output"
        self._output.touch()
        self._path = directory / "github_path"
        self._path.touch()
        self._env = directory / "github_env"
        self._env.touch()

    # --- Public properties ---

    @property
    def directory(self) -> Path:
        """The steps' working directory."""
        return self._directory

    @property
    def exported(self) -> Dict[str, str]:
        """What the steps wrote to GITHUB_ENV, by name: the variables of the steps after them."""
        lines = self._env.read_text(encoding="utf-8").splitlines()
        return dict(line.split("=", 1) for line in lines)

    @property
    def outputs(self) -> Dict[str, str]:
        """What the steps wrote to GITHUB_OUTPUT, by name."""
        lines = self._output.read_text(encoding="utf-8").splitlines()
        return dict(line.split("=", 1) for line in lines)

    @property
    def path_entries(self) -> List[str]:
        """What the steps added to GITHUB_PATH, in order."""
        return self._path.read_text(encoding="utf-8").splitlines()

    # --- Public methods ---

    def calls(self, command: str) -> List[str]:
        """
        A stand-in's calls so far.

        :param command: The stand-in's name.
        :return: Its arguments, on one line per call.
        """
        log = self._directory / f"{command}.log"
        return log.read_text(encoding="utf-8").splitlines() if log.exists() else []

    def run(self, name: str, env: Optional[Dict[str, str]] = None, cwd: Optional[Path] = None):
        """
        Run a step's script as the runner does: bash, or python for a ``shell: python`` step.

        :param name: The step's name.
        :param env: The step's variables, besides PATH, HOME, GITHUB_OUTPUT, GITHUB_PATH and GITHUB_ENV.
        :param cwd: Where it runs, by default the steps' directory.
        :return: The finished process, its output captured.
        """
        step = self._workflow.step(self._job, name)
        if step.get("shell") == "python":
            script = self._directory / "step.py"
            command = [sys.executable, str(script)]
        else:
            script = self._directory / "step.sh"
            command = ["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)]
        script.write_text(step["run"], encoding="utf-8")
        return subprocess.run(
            command,
            cwd=cwd or self._directory,
            env={
                "PATH": f"{self._bin}:{os.environ['PATH']}",
                "HOME": str(self._directory),
                "GITHUB_OUTPUT": str(self._output),
                "GITHUB_PATH": str(self._path),
                "GITHUB_ENV": str(self._env),
                **(env or {}),
            },
            capture_output=True,
            text=True,
            check=False,
        )

    def stand_in(self, command: str, body: str = ""):
        """
        Put a command first on the PATH that logs its arguments, then runs a script.

        :param command: Its name.
        :param body: What it does after logging, in bash; by default nothing, so it succeeds.
        """
        stand_in = self._bin / command
        log = self._directory / f"{command}.log"
        stand_in.write_text(f'#!/usr/bin/env bash\necho "$*" >> "{log}"\n{body}\n', encoding="utf-8")
        stand_in.chmod(stand_in.stat().st_mode | stat.S_IXUSR)
