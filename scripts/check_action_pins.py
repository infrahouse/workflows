"""
Check that every ``uses:`` in GitHub Actions workflow files is pinned to a full commit SHA.

A reference to another repository (``owner/repo[/path]@ref``) passes only when ``ref`` is a full 40-character
commit SHA and the line ends with the full version in a comment::

    uses: actions/checkout@fbc6f3992d24b796d5a048ff273f7fcc4a7b6c09  # v5.1.0

A reference to this repository (``./...``, with no ``..`` in its path) needs no pin. Anything else fails: a tag or
branch, a short SHA, a missing or partial version comment (``# v5``), a ``docker://`` image, a local path that leaves
the repository, a ``uses:`` the checker can't read.

Usage::

    python scripts/check_action_pins.py [--exclude FILE ...] PATH [PATH ...]

A PATH is a workflow file or a directory, whose ``*.yml`` and ``*.yaml`` files are checked.
"""

import re
import sys
from collections import Counter
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any, Iterator, List, Optional, Sequence

import click
import yaml

# A `uses:` key on its own line, as a mapping key or the first key of a list item, with an optional quoted value
# and an optional trailing comment.
USES_LINE = re.compile(
    r"""^\s*(?:-\s+)?uses:\s*(?P<quote>["']?)(?P<ref>[^\s"'#]+)(?P=quote)\s*(?:#\s*(?P<comment>.*?))?\s*$"""
)
FULL_SHA = re.compile(r"^[0-9a-f]{40}$")
FULL_VERSION = re.compile(r"^v\d+\.\d+\.\d+$")
WORKFLOW_SUFFIXES = (".yml", ".yaml")


class PinCheckError(Exception):
    """The check could not run, or found references that aren't pinned."""


class UnpinnedReferenceError(PinCheckError):
    """Some ``uses:`` references aren't pinned to a full commit SHA with a full version comment."""

    def __init__(self, violations: Sequence["Violation"]):
        self.violations = list(violations)
        super().__init__(f"{len(self.violations)} uses: reference(s) not pinned")


@dataclass(frozen=True)
class Violation:
    """A ``uses:`` reference that fails the check, and why."""

    path: Path
    line: Optional[int]
    ref: str
    reason: str

    def __str__(self) -> str:
        location = f"{self.path}:{self.line}" if self.line else str(self.path)
        return f"{location}: {self.ref}: {self.reason}"


@dataclass(frozen=True)
class UsesReference:
    """One ``uses:`` line of a workflow file."""

    path: Path
    line: int
    ref: str
    comment: Optional[str]

    # --- Public properties ---

    @property
    def is_local(self) -> bool:
        """
        Whether the reference points into this repository.

        :return: True for ``./...`` without a ``..`` component, which needs no pin.
        """
        return self.ref.startswith("./") and ".." not in self.ref.split("/")

    @property
    def violation(self) -> Optional[Violation]:
        """
        Why the reference fails the check.

        :return: The violation, or None when the reference is local or pinned.
        """
        reason = self._reason
        return Violation(self.path, self.line, self.ref, reason) if reason else None

    # --- Protected properties ---

    @property
    def _reason(self) -> Optional[str]:
        if self.is_local:
            return None
        _, separator, version = self.ref.partition("@")
        # In order: the first check that fails is the reason.
        checks = [
            (self.ref.startswith("./"), "a local path with '..' in it; keep it inside the repository"),
            (self.ref.startswith("docker://"), "a docker:// image; use an action pinned to a commit SHA instead"),
            (not separator, "no @<ref>; pin it to a full commit SHA"),
            (not FULL_SHA.match(version), f"'{version}' is not a full 40-character commit SHA"),
            (self.comment is None, "no version comment; end the line with the full version, e.g. '# v5.0.1'"),
            (
                not FULL_VERSION.match(self.comment or ""),
                f"comment '# {self.comment}' is not a full version like '# v5.0.1'",
            ),
        ]
        return next((reason for failed, reason in checks if failed), None)


class WorkflowFile:
    """
    A workflow or action file, read line by line for the ``uses:`` lines and their comments, and as YAML to make
    sure no ``uses:`` escaped the line scan.

    :param path: The file.
    """

    def __init__(self, path: Path):
        self._path = path

    # --- Public properties ---

    @property
    def path(self) -> Path:
        """
        :return: The file.
        """
        return self._path

    @cached_property
    def references(self) -> List[UsesReference]:
        """
        :return: Every ``uses:`` line, in file order.
        """
        references = []
        for number, line in enumerate(self._text.splitlines(), start=1):
            match = USES_LINE.match(line)
            if match:
                references.append(UsesReference(self._path, number, match.group("ref"), match.group("comment")))
        return references

    @property
    def violations(self) -> List[Violation]:
        """
        :return: The references that fail the check, then the ``uses:`` values the line scan didn't find.
        """
        violations = [ref.violation for ref in self.references if ref.violation]
        return violations + self._unread_references()

    # --- Protected properties ---

    @cached_property
    def _text(self) -> str:
        return self._path.read_text(encoding="utf-8")

    # --- Protected methods ---

    @classmethod
    def _structural_uses(cls, node: Any) -> Iterator[str]:
        """
        Walk a parsed YAML document.

        :param node: A document, or a part of one.
        :return: Every string value of a ``uses`` key, at any depth.
        """
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "uses" and isinstance(value, str):
                    yield value
                else:
                    yield from cls._structural_uses(value)
        elif isinstance(node, list):
            for item in node:
                yield from cls._structural_uses(item)

    def _unread_references(self) -> List[Violation]:
        """
        Compare the YAML's ``uses`` values with the lines the scan found.

        :return: A violation for each value no line matched, e.g. one written in a flow mapping.
        """
        found = Counter(ref.ref for ref in self.references)
        expected = Counter(self._structural_uses(yaml.safe_load(self._text)))
        return [
            Violation(self._path, None, ref, "a uses: this check can't read; write it on its own line")
            for ref in sorted((expected - found).elements())
        ]


class PinChecker:
    """
    Check the workflow files under some paths.

    :param paths: Files, and directories whose ``*.yml`` and ``*.yaml`` files are checked.
    :param exclude: Files not to check.
    """

    def __init__(self, paths: Sequence[Path], exclude: Sequence[Path] = ()):
        self._paths = list(paths)
        self._exclude = {path.resolve() for path in exclude}

    # --- Public properties ---

    @cached_property
    def files(self) -> List[WorkflowFile]:
        """
        :return: The files to check, sorted, without the excluded ones.
        :raises PinCheckError: When the paths hold no workflow file.
        """
        paths = set()
        for path in self._paths:
            if path.is_dir():
                paths.update(
                    child for child in path.rglob("*") if child.is_file() and child.suffix in WORKFLOW_SUFFIXES
                )
            else:
                paths.add(path)
        files = [WorkflowFile(path) for path in sorted(paths) if path.resolve() not in self._exclude]
        if not files:
            raise PinCheckError(f"No workflow files to check in {', '.join(str(p) for p in self._paths)}")
        return files

    @property
    def references(self) -> List[UsesReference]:
        """
        :return: Every ``uses:`` line of every file.
        """
        return [ref for workflow in self.files for ref in workflow.references]

    @property
    def violations(self) -> List[Violation]:
        """
        :return: Every violation of every file.
        """
        return [violation for workflow in self.files for violation in workflow.violations]

    # --- Public methods ---

    def verify(self) -> None:
        """
        Check every file.

        :raises UnpinnedReferenceError: When a reference isn't local and isn't pinned.
        :raises PinCheckError: When the paths hold no workflow file.
        """
        violations = self.violations
        if violations:
            raise UnpinnedReferenceError(violations)


@click.command()
@click.option(
    "--exclude",
    multiple=True,
    type=click.Path(dir_okay=False, path_type=Path),
    help="A file not to check. Repeat for more.",
)
@click.argument("paths", nargs=-1, required=True, type=click.Path(exists=True, path_type=Path))
def main(paths: Sequence[Path], exclude: Sequence[Path]) -> None:
    """
    Check that every uses: in PATHS is local (./...) or pinned to a full commit SHA with a # vX.Y.Z comment.
    """
    checker = PinChecker(paths, exclude)
    try:
        checker.verify()
    except UnpinnedReferenceError as err:
        for violation in err.violations:
            click.echo(str(violation), err=True)
        click.echo(f"{err}: pin each to a full commit SHA with a '# vX.Y.Z' comment.", err=True)
        sys.exit(1)
    except PinCheckError as err:
        click.echo(str(err), err=True)
        sys.exit(1)
    click.echo(f"{len(checker.references)} uses: in {len(checker.files)} file(s): every one local or pinned.")


if __name__ == "__main__":
    main()  # pylint: disable=no-value-for-parameter
