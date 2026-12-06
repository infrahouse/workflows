"""
Release a new version of the shared workflows and move its major tag, as RELEASING.md describes.

A maintainer runs it from a clone of infrahouse/workflows, after a pull request merges::

    make release-patch      # vX.Y.Z+1
    make release-minor      # vX.Y+1.0
    make release-major      # vX+1.0.0, with a new major tag vX+1

or ``python scripts/release.py {patch,minor,major} [--commit SHA]``. It:

1. checks that ``origin`` is infrahouse/workflows and that its immutable releases are on, fetches it, and takes
   ``origin/main``, or ``--commit``, which must be on main's first-parent line (a merge commit, not a pull request's);
2. checks that the commit has no release tag, that the latest release's commit is an ancestor of it (a release never
   goes backwards), that the new version's tag doesn't exist yet, and that the newest self-test run of a push to main
   on that commit completed with success;
3. computes the version from the latest release, shows the plan, and asks for confirmation;
4. creates the immutable release on the commit (``gh release create``), and checks the tag's commit and that the
   release is immutable;
5. moves the major tag (``v1``) to the commit with ``git push -f``, never by deleting it, and checks it.

It stops at the first failed check: nothing is released before the confirmation, and the major tag doesn't move
unless the release is right. If anything fails after the release is created, the error says so and gives the command
that moves the major tag by hand. A major release starts its own major tag (``v2``); ``v1`` stays where it is.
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
# The remote's URL, as GitHub prints it for HTTPS and SSH clones.
ORIGIN_URL = re.compile(
    r"^(https://github\.com/|git@github\.com:|ssh://git@github\.com/)infrahouse/workflows(\.git)?/?$"
)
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

    def __init__(self, timeout: float = 300):
        """
        :param timeout: Seconds a command may take, so that a stalled connection fails the release instead of
            hanging it.
        """
        self._timeout = timeout

    # --- Public methods ---

    def run(self, *args: str) -> str:
        """
        Run a command and return its standard output, stripped.

        :param args: The command and its arguments.
        :return: The command's standard output.
        :raises ReleaseError: If the command fails; the message has its standard error.
        """
        try:
            result = subprocess.run(args, capture_output=True, text=True, check=True, timeout=self._timeout)
        except subprocess.CalledProcessError as err:
            raise ReleaseError(f"{' '.join(args)} failed: {err.stderr.strip() or err.returncode}") from err
        except subprocess.TimeoutExpired as err:
            raise ReleaseError(f"{' '.join(args)} took more than {self._timeout:g} s") from err
        return result.stdout.strip()

    def succeeds(self, *args: str) -> bool:
        """
        Run a command that answers yes or no with its exit code.

        :param args: The command and its arguments.
        :return: True when it exits 0.
        :raises ReleaseError: If the command takes longer than the timeout.
        """
        try:
            return (
                subprocess.run(args, capture_output=True, text=True, check=False, timeout=self._timeout).returncode == 0
            )
        except subprocess.TimeoutExpired as err:
            raise ReleaseError(f"{' '.join(args)} took more than {self._timeout:g} s") from err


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
        self._created = False

    # --- Public properties ---

    @cached_property
    def commit(self) -> str:
        """The full SHA of the commit to release."""
        sha = self._runner.run("git", "rev-parse", "--verify", f"{self._ref}^{{commit}}")
        if not FULL_SHA.match(sha):
            raise ReleaseError(f"{self._ref} isn't a commit: git rev-parse printed {sha!r}")
        return sha

    @property
    def created(self) -> bool:
        """Whether ``release()`` created the release, so that a later failure leaves it without its major tag."""
        return self._created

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

    @property
    def recovery(self) -> str:
        """What to do when a step after the release's creation failed: the release exists, its major tag may not."""
        major = self.next.major_tag
        return (
            f"The release {self.next.tag} exists, and {major} may not be at {self.commit}. Check the release on "
            f"https://github.com/{REPOSITORY}/releases/tag/{self.next.tag} (its tag at {self.commit}, immutable), "
            f"then move {major} by hand (RELEASING.md, step 4): "
            f'git push -f {REMOTE} "{self.commit}:refs/tags/{major}"; git ls-remote {REMOTE} refs/tags/{major}'
        )

    # --- Public methods ---

    def check(self) -> None:
        """
        Check the remote, then the commit: on main's first-parent line, newer than the latest release, without a
        release tag, a free tag for the new version, and a green self-test run of the push to main.

        :raises ReleaseError: If a check fails.
        """
        self._check_remote()
        self._runner.run("git", "fetch", "--tags", "--force", REMOTE)
        if self.commit not in self._runner.run("git", "rev-list", "--first-parent", MAIN).split():
            raise ReleaseError(
                f"{self.commit} isn't on {MAIN}'s first-parent line: release the merge commit on main, not a pull "
                "request's commit, whose self-test run tested another tree"
            )
        tagged = [
            tag for tag in self._runner.run("git", "tag", "--points-at", self.commit).split() if Version.parse(tag)
        ]
        if tagged:
            raise ReleaseError(
                f"{self.commit} is already tagged {', '.join(tagged)}. If that release exists and only its major tag "
                f'didn\'t move, move it by hand: git push -f {REMOTE} "{self.commit}:refs/tags/v<major>"'
            )
        if not self._runner.succeeds(
            "git", "merge-base", "--is-ancestor", f"{self.current.tag}^{{commit}}", self.commit
        ):
            raise ReleaseError(
                f"{self.commit} isn't newer than the latest release, {self.current.tag}: a release never goes "
                f"backwards. To move {self.current.major_tag} back, roll back by hand (RELEASING.md, Rollback)"
            )
        existing = self._remote_tag(self.next.tag)
        if existing:
            raise ReleaseError(
                f"The tag {self.next.tag} already exists, at {existing}, without a release: GitHub would release it "
                "there and ignore the commit. A maintainer must look at it first"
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
        self._created = True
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

    def _check_remote(self) -> None:
        url = self._runner.run("git", "remote", "get-url", REMOTE)
        if not ORIGIN_URL.match(url):
            raise ReleaseError(f"{REMOTE} is {url}, not {REPOSITORY}: run this in a clone of {REPOSITORY}")
        enabled = self._runner.run("gh", "api", f"repos/{REPOSITORY}/immutable-releases", "--jq", ".enabled")
        if enabled != "true":
            raise ReleaseError(
                f"Immutable releases are off for {REPOSITORY} (the API says {enabled!r}): a release's tag could move"
            )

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
                "--event",
                "push",
                "--branch",
                "main",
                "--json",
                "status,conclusion,url",
            )
        )
        if not runs:
            raise ReleaseError(
                f"No self-test run of a push to main on {self.commit} yet: wait for the run that the merge started"
            )
        newest = runs[0]
        if newest["status"] != "completed" or newest["conclusion"] != "success":
            raise ReleaseError(
                f"The newest self-test run of the push to main on {self.commit} is {newest['status']}"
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
        message = f"{err}\n{releaser.recovery}" if releaser.created else str(err)
        raise click.ClickException(message) from err


if __name__ == "__main__":
    main()  # pylint: disable=no-value-for-parameter
