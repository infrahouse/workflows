"""
Release a new version of the shared workflows and move its major tag, as RELEASING.md describes.

A maintainer runs it from a clone of infrahouse/workflows, after a pull request merges::

    make release-patch      # vX.Y.Z+1
    make release-minor      # vX.Y+1.0
    make release-major      # vX+1.0.0, with a new major tag vX+1

or ``python scripts/release.py {patch,minor,major} [--commit SHA]``. It:

1. fetches ``origin`` and takes ``origin/main``, or ``--commit``, which must be on ``main``;
2. checks that the newest self-test run on that commit completed with success, and that the commit has no release;
3. computes the version from the latest release, shows the plan, and asks for confirmation;
4. creates the immutable release on the commit (``gh release create``), and checks the tag's commit and that the
   release is immutable;
5. moves the major tag (``v1``) to the commit with ``git push -f``, never by deleting it, and checks it.

It stops at the first failed check: nothing is released before the confirmation, and the major tag doesn't move
unless the release is right. A major release starts its own major tag (``v2``); ``v1`` stays where it is.
"""

import json
import re
import subprocess
from dataclasses import dataclass
from functools import cached_property
from typing import List, Optional

import click

REPOSITORY = "infrahouse/workflows"
REMOTE = "origin"
MAIN = f"{REMOTE}/main"
SELF_TEST = "self-test.yml"
PARTS = ("patch", "minor", "major")
RELEASE_TAG = re.compile(r"^v(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)$")
FULL_SHA = re.compile(r"^[0-9a-f]{40}$")


class ReleaseError(Exception):
    """A check failed, or a command did: nothing after it runs."""


@dataclass(frozen=True, order=True)
class Version:
    """A release version, ``vMAJOR.MINOR.PATCH``."""

    major: int
    minor: int
    patch: int

    # --- Public properties ---

    @property
    def major_tag(self) -> str:
        """The moving tag callers use, e.g. ``v1``."""
        return f"v{self.major}"

    @property
    def tag(self) -> str:
        """The release tag, e.g. ``v1.2.3``."""
        return f"v{self.major}.{self.minor}.{self.patch}"

    # --- Public methods ---

    def bump(self, part: str) -> "Version":
        """
        The next version.

        :param part: patch, minor or major.
        :return: ``vX.Y.Z+1``, ``vX.Y+1.0`` or ``vX+1.0.0``.
        :raises ValueError: If ``part`` is none of those.
        """
        if part == "patch":
            return Version(self.major, self.minor, self.patch + 1)
        if part == "minor":
            return Version(self.major, self.minor + 1, 0)
        if part == "major":
            return Version(self.major + 1, 0, 0)
        raise ValueError(f"Unknown part {part!r}; expected one of {', '.join(PARTS)}")

    @classmethod
    def parse(cls, tag: str) -> Optional["Version"]:
        """
        Parse a release tag.

        :param tag: A tag name.
        :return: The version, or None when the tag isn't ``vX.Y.Z`` (``v1``, ``v1.2``, ``v1.2.3-rc.1``).
        """
        match = RELEASE_TAG.match(tag)
        if not match:
            return None
        return cls(int(match["major"]), int(match["minor"]), int(match["patch"]))


class CommandRunner:
    """Runs git and gh, and returns what they print."""

    # --- Public methods ---

    def run(self, *args: str) -> str:
        """
        Run a command and return its standard output, stripped.

        :param args: The command and its arguments.
        :return: The command's standard output.
        :raises ReleaseError: If the command fails; the message has its standard error.
        """
        try:
            result = subprocess.run(args, capture_output=True, text=True, check=True)
        except subprocess.CalledProcessError as err:
            raise ReleaseError(f"{' '.join(args)} failed: {err.stderr.strip() or err.returncode}") from err
        return result.stdout.strip()

    def succeeds(self, *args: str) -> bool:
        """
        Run a command that answers yes or no with its exit code.

        :param args: The command and its arguments.
        :return: True when it exits 0.
        """
        return subprocess.run(args, capture_output=True, text=True, check=False).returncode == 0


class Releaser:
    """One release: its checks, the release itself, and the move of its major tag."""

    def __init__(self, part: str, runner: CommandRunner, commit: Optional[str] = None):
        """
        :param part: patch, minor or major.
        :param runner: Runs git and gh.
        :param commit: The commit to release; ``origin/main`` when None. It must be on ``main``.
        :raises ValueError: If ``part`` is none of patch, minor or major.
        """
        if part not in PARTS:
            raise ValueError(f"Unknown part {part!r}; expected one of {', '.join(PARTS)}")
        self._part = part
        self._runner = runner
        self._ref = commit or MAIN
        self._self_test_url: Optional[str] = None

    # --- Public properties ---

    @cached_property
    def commit(self) -> str:
        """The full SHA of the commit to release."""
        sha = self._runner.run("git", "rev-parse", "--verify", f"{self._ref}^{{commit}}")
        if not FULL_SHA.match(sha):
            raise ReleaseError(f"{self._ref} isn't a commit: git rev-parse printed {sha!r}")
        return sha

    @cached_property
    def current(self) -> Version:
        """The latest published release."""
        releases = json.loads(
            self._runner.run(
                "gh", "release", "list", "--repo", REPOSITORY, "--limit", "1000", "--json", "tagName,isDraft"
            )
        )
        versions = [Version.parse(release["tagName"]) for release in releases if not release["isDraft"]]
        versions = [version for version in versions if version is not None]
        if not versions:
            raise ReleaseError(f"{REPOSITORY} has no release vX.Y.Z yet")
        return max(versions)

    @property
    def next(self) -> Version:
        """The version this release creates."""
        return self.current.bump(self._part)

    @property
    def plan(self) -> List[str]:
        """What the release will do, for the confirmation. Run ``check()`` first."""
        subject = self._runner.run("git", "log", "-1", "--format=%s", self.commit)
        major_tag = self._remote_tag(self.next.major_tag)
        lines = [
            f"Commit:     {self.commit} ({subject})",
            f"Self-test:  {self._self_test_url}, success",
            f"Release:    {self.current.tag} -> {self.next.tag} ({self._part}), immutable",
            f"Major tag:  {self.next.major_tag}: "
            + (f"{major_tag} -> {self.commit}" if major_tag else f"new, at {self.commit}"),
        ]
        if self._part == "major":
            lines.append(
                f"Callers on @{self.current.major_tag} stay there; they move to @{self.next.major_tag} by hand."
            )
        return lines

    # --- Public methods ---

    def check(self) -> None:
        """
        Fetch, and check the commit: on ``main``, a green self-test run, no release yet.

        :raises ReleaseError: If a check fails.
        """
        self._runner.run("git", "fetch", "--tags", "--force", REMOTE)
        if not self._runner.succeeds("git", "merge-base", "--is-ancestor", self.commit, MAIN):
            raise ReleaseError(f"{self.commit} isn't on {MAIN}: only main's commits are released")
        released = [
            tag for tag in self._runner.run("git", "tag", "--points-at", self.commit).split() if Version.parse(tag)
        ]
        if released:
            raise ReleaseError(
                f"{self.commit} is already released as {', '.join(released)}. To point a major tag at it: "
                f'git push -f {REMOTE} "{self.commit}:refs/tags/v<major>"'
            )
        self._check_self_test()

    def move_major_tag(self) -> None:
        """
        Move (or create) the major tag at the commit, with ``git push -f``, and check it.

        :raises ReleaseError: If the push fails, or the remote tag isn't at the commit afterwards.
        """
        self._runner.run("git", "push", "-f", REMOTE, f"{self.commit}:refs/tags/{self.next.major_tag}")
        moved = self._remote_tag(self.next.major_tag)
        if moved != self.commit:
            raise ReleaseError(f"{self.next.major_tag} is at {moved}, not {self.commit}")

    def release(self) -> None:
        """
        Create the immutable release on the commit, and check its tag and immutability.

        :raises ReleaseError: If gh fails, the tag isn't at the commit, or the release isn't immutable.
        """
        tag = self.next.tag
        self._runner.run(
            "gh",
            "release",
            "create",
            tag,
            "--repo",
            REPOSITORY,
            "--target",
            self.commit,
            "--title",
            tag,
            "--generate-notes",
        )
        self._runner.run("git", "fetch", "--tags", "--force", REMOTE)
        tagged = self._runner.run("git", "rev-parse", "--verify", f"{tag}^{{commit}}")
        if tagged != self.commit:
            raise ReleaseError(f"{tag} is at {tagged}, not {self.commit}; {self.next.major_tag} not moved")
        immutable = self._runner.run("gh", "api", f"repos/{REPOSITORY}/releases/tags/{tag}", "--jq", ".immutable")
        if immutable != "true":
            raise ReleaseError(
                f"{tag} isn't immutable (the API says {immutable!r}); check the repository's immutable releases "
                f"setting. {self.next.major_tag} not moved"
            )

    # --- Private methods ---

    def _check_self_test(self) -> None:
        runs = json.loads(
            self._runner.run(
                "gh",
                "run",
                "list",
                "--repo",
                REPOSITORY,
                "--workflow",
                SELF_TEST,
                "--commit",
                self.commit,
                "--json",
                "status,conclusion,url",
            )
        )
        if not runs:
            raise ReleaseError(f"No self-test run on {self.commit} yet: wait for the run that the push to main started")
        newest = runs[0]
        if newest["status"] != "completed" or newest["conclusion"] != "success":
            raise ReleaseError(
                f"The newest self-test run on {self.commit} is {newest['status']}"
                + (f", {newest['conclusion']}" if newest["conclusion"] else "")
                + f": {newest['url']}"
            )
        self._self_test_url = newest["url"]

    def _remote_tag(self, tag: str) -> Optional[str]:
        line = self._runner.run("git", "ls-remote", REMOTE, f"refs/tags/{tag}")
        return line.split()[0] if line else None


@click.command()
@click.argument("part", type=click.Choice(PARTS))
@click.option("--commit", help="The commit to release, on main. Default: origin/main.")
def main(part: str, commit: Optional[str]) -> None:
    """
    Release the next PART version (patch, minor or major) of infrahouse/workflows on main's tested commit, then move
    its major tag (v1) to it. See RELEASING.md.
    """
    releaser = Releaser(part, CommandRunner(), commit=commit)
    try:
        releaser.check()
        click.echo("\n".join(releaser.plan))
        click.confirm(f"Release {releaser.next.tag} and move {releaser.next.major_tag}?", default=False, abort=True)
        releaser.release()
        click.echo(f"Released {releaser.next.tag}: https://github.com/{REPOSITORY}/releases/tag/{releaser.next.tag}")
        releaser.move_major_tag()
        click.echo(f"Moved {releaser.next.major_tag} to {releaser.commit}")
    except ReleaseError as err:
        raise click.ClickException(str(err)) from err


if __name__ == "__main__":
    main()  # pylint: disable=no-value-for-parameter
