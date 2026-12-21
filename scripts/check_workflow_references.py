"""
Check that a repository's workflows call no reusable workflow but their own and infrahouse/workflows' at v1.

GitHub runs the files directly in ``.github/workflows`` whose names end in ``.yml`` or ``.yaml``. A job with a
``uses:`` of its own calls a reusable workflow, which runs with the caller's secrets and permissions. Two
calls are allowed, exactly as written here:

- a workflow of the same repository: ``./.github/workflows/<file>``;
- a shared workflow at the moving major tag: ``infrahouse/workflows/.github/workflows/<file>@v1``.

Every other call fails the check, with a line that names the file, the job and the reference:
infrahouse/workflows at another ref (``main``, a branch, a release tag, a SHA), another repository's
workflow, infrahouse's or anyone's, and a local path outside ``.github/workflows``. So does a file the check
can't read as a workflow: invalid YAML, a key written twice, a merge key (``<<``), more than one document, a
byte-order mark (U+FEFF) after the first character, a ``uses:`` that isn't a string, a symbolic link. A step's
``uses:`` is an action, which the organization's allowlist and SHA requirement check when the job starts: this
check ignores it.

The files are read as YAML, never as text, so quoting, folding, anchors and flow mappings resolve as they do
for GitHub. Keys are matched ignoring case, so a ``Uses:`` is checked too.

Usage::

    python check_workflow_references.py [REPOSITORY]

REPOSITORY is the repository's root, by default the current directory. In GitHub Actions
(``GITHUB_ACTIONS`` is ``true``), each finding is an error annotation on its file.

The shared workflow ``.github/workflows/workflow-reference-check.yml`` checks this file out from its own commit
and runs it on the caller's repository.
"""

import argparse
import json
import os
import string
import sys
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path, PurePosixPath
from typing import Any, Iterator, List, Optional, Sequence, Tuple

import yaml

WORKFLOWS_DIRECTORY = PurePosixPath(".github/workflows")
WORKFLOW_SUFFIXES = (".yml", ".yaml")
LOCAL_PREFIX = "./.github/workflows/"
SHARED_PREFIX = "infrahouse/workflows/.github/workflows/"
SHARED_REF = "v1"
# A workflow file's name in a call: one path segment, so no "/" and no "..", and no "@".
FILE_NAME_CHARACTERS = frozenset(string.ascii_letters + string.digits + "._-")
ALLOWED = f"{LOCAL_PREFIX}<file> or {SHARED_PREFIX}<file>@{SHARED_REF}"
MERGE_TAG = "tag:yaml.org,2002:merge"
BYTE_ORDER_MARK = "\ufeff"


class ReferenceCheckError(Exception):
    """Calls that aren't allowed, or workflow files the check can't read."""

    def __init__(self, findings: Sequence["Finding"]):
        self.findings = list(findings)
        super().__init__(
            f"{len(self.findings)} reusable-workflow call(s) not allowed," " or workflow file(s) the check can't read"
        )


class UnreadableWorkflowError(Exception):
    """A workflow file that the check can't read as a workflow."""


class UniqueKeyLoader(yaml.SafeLoader):  # pylint: disable=too-many-ancestors
    """
    PyYAML's safe loader, except that a mapping may have neither a key twice nor a merge key (``<<``).
    PyYAML keeps a repeated key's last value and resolves merge keys by its own rules: another parser could
    do neither the same way, so a call could pass here and run something else there.
    """

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict:
        """
        Construct a mapping, after checking its keys.

        :param node: The mapping's node.
        :param deep: Whether to construct the values now, as PyYAML's loader takes it.
        :return: The mapping.
        :raises yaml.constructor.ConstructorError: When a key appears twice, is a merge key, or can't be one.
        """
        seen = set()
        for key_node, _ in node.value:
            if key_node.tag == MERGE_TAG:
                raise yaml.constructor.ConstructorError(
                    "while constructing a mapping",
                    node.start_mark,
                    "found a merge key (<<)",
                    key_node.start_mark,
                )
            key = self.construct_object(key_node, deep=True)
            try:
                duplicate = key in seen
            except TypeError:
                break  # an unhashable key, which PyYAML's own construct_mapping refuses
            if duplicate:
                raise yaml.constructor.ConstructorError(
                    "while constructing a mapping",
                    node.start_mark,
                    f"found {key!r} twice",
                    key_node.start_mark,
                )
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


@dataclass(frozen=True)
class Finding:
    """A call the check refuses, or a workflow file it can't read."""

    path: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}: {self.message}"

    # --- Public properties ---

    @property
    def annotation(self) -> str:
        """
        :return: The finding as a GitHub Actions error annotation on its file, on one line.
        """
        file = self._escape(self.path, ":,")
        title = self._escape("Workflow reference", ":,")
        return f"::error file={file},title={title}::{self._escape(str(self), '')}"

    # --- Protected methods ---

    @staticmethod
    def _escape(value: str, also: str) -> str:
        """
        Escape a workflow command's value as GitHub's toolkit does, so it stays one command on one line.

        :param value: The value.
        :param also: The characters to escape besides ``%``, CR and LF: ``":,"`` in a property.
        :return: The escaped value.
        """
        escaped = value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        for character in also:
            escaped = escaped.replace(character, f"%{ord(character):02X}")
        return escaped


@dataclass(frozen=True)
class WorkflowCall:
    """A job's ``uses:``: a call of a reusable workflow."""

    path: str
    job: Any
    reference: Any

    def __str__(self) -> str:
        return f"{self.path}: job {self.show(self.job)}: {self.show(self.reference)}"

    # --- Public properties ---

    @property
    def finding(self) -> Optional[Finding]:
        """
        :return: Why the call isn't allowed, or None when it is.
        """
        reason = self._reason
        if reason is None:
            return None
        return Finding(self.path, f"job {self.show(self.job)}: {self.show(self.reference)}: {reason}")

    # --- Public methods ---

    @staticmethod
    def show(value: Any) -> str:
        """
        A value as the check prints it: quoted, with every space and newline visible.

        :param value: A job's ID or a reference, of any type YAML gives.
        :return: The value as JSON, or as Python writes it where JSON can't.
        """
        try:
            return json.dumps(value)
        except (TypeError, ValueError):
            return repr(value)

    # --- Protected properties ---

    @property
    def _reason(self) -> Optional[str]:
        reference = self.reference
        if not isinstance(reference, str):
            return f"not a string; a call is {ALLOWED}"
        if reference.startswith(LOCAL_PREFIX) and self._is_file_name(reference[len(LOCAL_PREFIX) :]):
            return None
        if reference.startswith(SHARED_PREFIX):
            name, separator, ref = reference[len(SHARED_PREFIX) :].partition("@")
            if separator and self._is_file_name(name):
                if ref == SHARED_REF:
                    return None
                return f"infrahouse/workflows at {self.show(ref)}, not {SHARED_REF}"
        if reference.startswith("./"):
            return f"a local call outside {LOCAL_PREFIX}<file>"
        return f"another repository's workflow, or another form; a call is {ALLOWED}"

    # --- Protected methods ---

    @staticmethod
    def _is_file_name(name: str) -> bool:
        """
        :param name: What a call names as the workflow file.
        :return: True for one path segment of letters, digits, ``.``, ``_`` and ``-``, ending in .yml or
            .yaml.
        """
        return set(name) <= FILE_NAME_CHARACTERS and name.lower().endswith(WORKFLOW_SUFFIXES)


class WorkflowFile:
    """
    A workflow file, read as YAML.

    :param root: The repository's root.
    :param path: The file, in the root's ``.github/workflows``.
    """

    def __init__(self, root: Path, path: Path):
        self._root = root
        self._path = path

    # --- Public properties ---

    @cached_property
    def calls(self) -> List[WorkflowCall]:
        """
        :return: Each job's ``uses:``, in the file's order.
        :raises UnreadableWorkflowError: When the file can't be read as a workflow.
        """
        if self._path.is_symlink():
            raise UnreadableWorkflowError("a symbolic link, which the check doesn't follow")
        try:
            text = self._path.read_text(encoding="utf-8")
        except UnicodeDecodeError as err:
            raise UnreadableWorkflowError(f"not UTF-8: {err}") from err
        # PyYAML's scanner skips a byte-order mark only as the stream's first character; libyaml, and the parsers
        # that port it, skip one at the start of any line. The two would read different jobs, so the check refuses
        # the file rather than guess which one GitHub reads.
        if BYTE_ORDER_MARK in text[1:]:
            raise UnreadableWorkflowError(
                "a byte-order mark (U+FEFF) after the first character, which YAML parsers read differently"
            )
        try:
            documents = list(yaml.load_all(text, Loader=UniqueKeyLoader))
        except (yaml.YAMLError, RecursionError) as err:
            raise UnreadableWorkflowError(f"not valid YAML: {' '.join(str(err).split())}") from err
        if len(documents) > 1:
            raise UnreadableWorkflowError(f"{len(documents)} YAML documents, where a workflow is one")
        document = documents[0] if documents else None
        if document is None:
            return []
        if not isinstance(document, dict):
            raise UnreadableWorkflowError(f"the document is {self._kind(document)}, not a mapping")
        return [
            WorkflowCall(self.name, job, reference)
            for jobs in self._values(document, "jobs")
            for job, definition in self._jobs(jobs)
            for reference in self._values(definition, "uses")
        ]

    @property
    def name(self) -> str:
        """
        :return: The file's path from the repository's root, as GitHub writes it.
        """
        return self._path.relative_to(self._root).as_posix()

    # --- Protected methods ---

    @classmethod
    def _jobs(cls, jobs: Any) -> Iterator[Tuple[Any, dict]]:
        """
        :param jobs: A ``jobs`` value.
        :return: Each job's ID and definition.
        :raises UnreadableWorkflowError: When ``jobs``, or a job, isn't a mapping.
        """
        if jobs is None:
            return
        if not isinstance(jobs, dict):
            raise UnreadableWorkflowError(f"jobs is {cls._kind(jobs)}, not a mapping")
        for job, definition in jobs.items():
            if not isinstance(definition, dict):
                raise UnreadableWorkflowError(f"job {WorkflowCall.show(job)} is {cls._kind(definition)}, not a mapping")
            yield job, definition

    @staticmethod
    def _kind(value: Any) -> str:
        """
        :param value: A parsed YAML value.
        :return: What it is, for a message: "a list", "null".
        """
        return "null" if value is None else f"a {type(value).__name__}"

    @staticmethod
    def _values(mapping: dict, key: str) -> Iterator[Any]:
        """
        :param mapping: A mapping.
        :param key: A key, in lowercase.
        :return: The value of every key that is ``key``, ignoring case and surrounding spaces.
        """
        for name, value in mapping.items():
            if isinstance(name, str) and name.strip().lower() == key:
                yield value


class ReferenceChecker:
    """
    Check every workflow file of a repository.

    :param root: The repository's root.
    """

    def __init__(self, root: Path):
        self._root = root

    # --- Public properties ---

    @property
    def allowed(self) -> List[WorkflowCall]:
        """
        :return: The allowed calls, in file order.
        """
        return self._scan[0]

    @cached_property
    def files(self) -> List[WorkflowFile]:
        """
        :return: The files GitHub would run as workflows, by name.
        """
        directory = self._root / WORKFLOWS_DIRECTORY
        if not directory.is_dir() or self._is_link(directory):
            return []
        return [
            WorkflowFile(self._root, path)
            for path in sorted(directory.iterdir())
            if path.name.lower().endswith(WORKFLOW_SUFFIXES) and (path.is_symlink() or path.is_file())
        ]

    @property
    def findings(self) -> List[Finding]:
        """
        :return: The calls that aren't allowed and the files the check can't read, in file order.
        """
        return self._scan[1]

    # --- Public methods ---

    def verify(self) -> None:
        """
        Check every file.

        :raises ReferenceCheckError: When a call isn't allowed or a file can't be read.
        """
        if self.findings:
            raise ReferenceCheckError(self.findings)

    # --- Protected properties ---

    @cached_property
    def _scan(self) -> Tuple[List[WorkflowCall], List[Finding]]:
        """
        Read every file, once.

        :return: The allowed calls; and the findings, a call that isn't allowed or a file the check can't
            read each.
        """
        directory = self._root / WORKFLOWS_DIRECTORY
        if self._is_link(directory):
            return [], [Finding(str(WORKFLOWS_DIRECTORY), "a symbolic link, which the check doesn't follow")]
        if not self.files:
            message = "no workflow file; this check's own caller is one, so the checkout is missing them"
            return [], [Finding(str(WORKFLOWS_DIRECTORY), message)]
        allowed, findings = [], []
        for workflow in self.files:
            try:
                calls = workflow.calls
            except UnreadableWorkflowError as err:
                findings.append(Finding(workflow.name, f"can't read it as a workflow: {err}"))
                continue
            for call in calls:
                finding = call.finding
                if finding:
                    findings.append(finding)
                else:
                    allowed.append(call)
        return allowed, findings

    # --- Protected methods ---

    @staticmethod
    def _is_link(directory: Path) -> bool:
        """
        :param directory: ``.github/workflows`` in the root.
        :return: True when it, or ``.github``, is a symbolic link.
        """
        return directory.is_symlink() or directory.parent.is_symlink()


def main(arguments: Optional[Sequence[str]] = None) -> None:
    """
    Check a repository's workflow files: print every call, and exit 1 when one isn't allowed.

    :param arguments: The command line, by default ``sys.argv[1:]``.
    """
    parser = argparse.ArgumentParser(description=__doc__.strip().split("\n", maxsplit=1)[0])
    parser.add_argument("repository", nargs="?", default=".", type=Path, help="the repository's root")
    checker = ReferenceChecker(parser.parse_args(arguments).repository)
    annotate = os.environ.get("GITHUB_ACTIONS") == "true"
    for call in checker.allowed:
        print(f"allowed: {call}")
    try:
        checker.verify()
    except ReferenceCheckError as err:
        for finding in err.findings:
            print(finding.annotation if annotate else f"not allowed: {finding}")
        print(f"{err}. A job may call {ALLOWED}, exactly; nothing else.")
        sys.exit(1)
    print(f"{len(checker.allowed)} reusable-workflow call(s) in {len(checker.files)} file(s), each one allowed.")


if __name__ == "__main__":
    main()
