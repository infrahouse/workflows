"""
Tests of scripts/release.py, against a fake git and gh.

No test runs git or gh: an autouse fixture makes any real git or gh call from the script fail, so a test can never
create a release or move a tag.
"""

import json
import os
import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pytest
from click.testing import CliRunner

import release
from release import CommandRunner, Releaser, ReleaseError, Version, main

SHA = "1" * 40
OLD = "0" * 40
OTHER = "2" * 40
GREEN = [{"status": "completed", "conclusion": "success", "url": "https://github.com/infrahouse/workflows/runs/1"}]
RELEASES = [{"tagName": "v1.0.0", "isDraft": False}]
REPOSITORY_ROOT = Path(__file__).parent.parent


class FakeGit:
    """
    A stand-in for git and gh around one release: the remote and its tags, main's first-parent line, the releases,
    the self-test runs. It records every command, and fails on any it doesn't know.

    The commit to release, SHA, is on main's first-parent line after OLD, the latest release's commit, unless
    ``first_parent`` or ``newer`` say otherwise.
    """

    # pylint: disable=too-many-instance-attributes,too-many-arguments
    def __init__(
        self,
        *,
        releases: Optional[List[dict]] = None,
        runs: Optional[List[dict]] = None,
        origin: str = "git@github.com:infrahouse/workflows.git",
        immutable_releases: str = "true",
        first_parent: bool = True,
        newer: bool = True,
        points_at: str = "",
        bare_tags: Optional[Dict[str, str]] = None,
        immutable: str = "true",
        tag_commit: Optional[str] = None,
        push_lands: bool = True,
        fetch_after_create_fails: bool = False,
    ):
        self.calls: List[Tuple[str, ...]] = []
        self.remote_tags: Dict[str, str] = {"v1": OLD, **(bare_tags or {})}
        self.created: List[str] = []
        self._releases = RELEASES if releases is None else releases
        self._runs = GREEN if runs is None else runs
        self._origin = origin
        self._immutable_releases = immutable_releases
        self._first_parent = first_parent
        self._newer = newer
        self._points_at = points_at
        self._immutable = immutable
        self._tag_commit = tag_commit
        self._push_lands = push_lands
        self._fetch_after_create_fails = fetch_after_create_fails

    # --- Public properties ---

    @property
    def pushed(self) -> List[Tuple[str, ...]]:
        """The git push commands run."""
        return [call for call in self.calls if call[:2] == ("git", "push")]

    # --- Public methods ---

    def run(self, *args: str) -> str:  # pylint: disable=too-many-return-statements,too-many-branches
        """Answer a command as git or gh would."""
        self.calls.append(args)
        if args == ("git", "fetch", "--tags", "--force", "origin"):
            if self.created and self._fetch_after_create_fails:
                raise ReleaseError("git fetch --tags --force origin failed: fatal: unable to access")
            return ""
        if args == ("git", "remote", "get-url", "origin"):
            return self._origin
        if args == ("gh", "api", "repos/infrahouse/workflows/immutable-releases", "--jq", ".enabled"):
            return self._immutable_releases
        if args == ("git", "rev-list", "--first-parent", "origin/main"):
            return f"{SHA}\n{OLD}" if self._first_parent else f"{OTHER}\n{OLD}"
        if args[:3] == ("git", "rev-parse", "--verify"):
            ref = args[3].removesuffix("^{commit}")
            if ref in self.created:
                return self._tag_commit or SHA
            if ref in ("origin/main", SHA, "abc1234"):
                return SHA
            raise ReleaseError(f"unknown revision {ref}")
        if args == ("git", "tag", "--points-at", SHA):
            return self._points_at
        if args[:3] == ("gh", "run", "list"):
            assert args[args.index("--commit") + 1] == SHA
            assert args[args.index("--workflow") + 1] == "self-test.yml"
            assert args[args.index("--event") + 1] == "push"
            assert args[args.index("--branch") + 1] == "main"
            return json.dumps(self._runs)
        if args == ("git", "log", "-1", "--format=%s", SHA):
            return "Merge pull request #3 from infrahouse/aleks/sec-46-slice-6-module-ci-v1-1"
        if args[:3] == ("gh", "release", "list"):
            return json.dumps(self._releases)
        if args[:3] == ("git", "ls-remote", "origin"):
            tag = args[3].removeprefix("refs/tags/")
            return f"{self.remote_tags[tag]}\trefs/tags/{tag}" if tag in self.remote_tags else ""
        if args[:3] == ("gh", "release", "create"):
            self.created.append(args[3])
            self.remote_tags.setdefault(args[3], self._tag_commit or SHA)
            return f"https://github.com/infrahouse/workflows/releases/tag/{args[3]}"
        if args[:2] == ("gh", "api") and args[2].startswith("repos/infrahouse/workflows/releases/tags/"):
            return self._immutable
        if args[:4] == ("git", "push", "-f", "origin"):
            sha, ref = args[4].split(":")
            if self._push_lands:
                self.remote_tags[ref.removeprefix("refs/tags/")] = sha
            return ""
        raise AssertionError(f"unexpected command: {args}")

    def succeeds(self, *args: str) -> bool:
        """Answer a yes-or-no command."""
        self.calls.append(args)
        if args[:3] == ("git", "merge-base", "--is-ancestor") and args[4] == SHA:
            assert Version.parse(args[3].removesuffix("^{commit}")), args
            return self._newer
        raise AssertionError(f"unexpected command: {args}")


@pytest.fixture(autouse=True)
def no_real_git_or_gh(monkeypatch: pytest.MonkeyPatch):
    """Fail any real git or gh call from the release script."""
    real_run = subprocess.run

    def guarded_run(args, *rest, **kwargs):
        if args[0] in ("git", "gh"):
            raise AssertionError(f"a test ran the real {args[0]}: {args}")
        return real_run(args, *rest, **kwargs)  # pylint: disable=subprocess-run-check

    monkeypatch.setattr(release.subprocess, "run", guarded_run)


def full_release(git: FakeGit, part: str = "minor", commit: Optional[str] = None) -> Releaser:
    """Run a release's steps, as main() does after the confirmation."""
    releaser = Releaser(part, git, commit=commit)
    releaser.check()
    assert releaser.plan
    releaser.release()
    releaser.move_major_tag()
    return releaser


# --- Version ---


@pytest.mark.parametrize(
    "tag, expected",
    [
        ("v1.0.0", Version(1, 0, 0)),
        ("v1.10.3", Version(1, 10, 3)),
        ("v2.0.0", Version(2, 0, 0)),
        ("v1", None),
        ("v1.2", None),
        ("1.2.3", None),
        ("v1.2.3-rc.1", None),
        ("v1.N.M", None),
    ],
)
def test_parse(tag: str, expected: Optional[Version]):
    """Only vX.Y.Z is a release version."""
    assert Version.parse(tag) == expected


@pytest.mark.parametrize("part, expected", [("patch", "v1.4.3"), ("minor", "v1.5.0"), ("major", "v2.0.0")])
def test_bump(part: str, expected: str):
    """Each part bumps its number and zeroes the ones after it."""
    assert Version(1, 4, 2).bump(part).tag == expected


def test_bump_unknown_part():
    """Only patch, minor and major."""
    with pytest.raises(ValueError):
        Version(1, 0, 0).bump("micro")


def test_versions_compare_as_numbers():
    """v1.10.0 is newer than v1.9.0."""
    assert max(Version(1, 9, 0), Version(1, 10, 0)) == Version(1, 10, 0)


# --- The release ---


def test_minor_release():
    """A minor release creates v1.1.0 on main's commit, checks it, then moves v1 there with git push -f."""
    git = FakeGit()
    full_release(git, "minor")
    assert git.created == ["v1.1.0"]
    assert ("gh", "release", "create", "v1.1.0", "--repo", "infrahouse/workflows", "--target", SHA, "--title",
            "v1.1.0", "--generate-notes") in git.calls  # fmt: skip
    assert git.pushed == [("git", "push", "-f", "origin", f"{SHA}:refs/tags/v1")]
    assert git.remote_tags["v1"] == SHA
    create = git.calls.index(next(call for call in git.calls if call[:3] == ("gh", "release", "create")))
    assert git.calls.index(git.pushed[0]) > create
    assert ("git", "merge-base", "--is-ancestor", "v1.0.0^{commit}", SHA) in git.calls


@pytest.mark.parametrize(
    "origin",
    [
        "git@github.com:infrahouse/workflows.git",
        "git@github.com:infrahouse/workflows",
        "https://github.com/infrahouse/workflows.git",
        "https://github.com/infrahouse/workflows",
        "ssh://git@github.com/infrahouse/workflows.git",
    ],
)
def test_origin_urls(origin: str):
    """A clone of infrahouse/workflows over HTTPS or SSH passes the remote's check."""
    full_release(FakeGit(origin=origin), "patch")


@pytest.mark.parametrize(
    "origin",
    [
        "git@github.com:infrahouse/workflows-fork.git",
        "https://github.com/someone/workflows.git",
        "https://github.example.com/infrahouse/workflows.git",
        "/tmp/workflows.git",
    ],
)
def test_other_remotes_stop_before_fetching(origin: str):
    """Another remote stops the release before anything, even a fetch."""
    git = FakeGit(origin=origin)
    with pytest.raises(ReleaseError, match="not infrahouse/workflows"):
        Releaser("patch", git).check()
    assert ("git", "fetch", "--tags", "--force", "origin") not in git.calls


def test_patch_release():
    """A patch release of v1.0.0 is v1.0.1."""
    git = FakeGit()
    full_release(git, "patch")
    assert git.created == ["v1.0.1"]
    assert git.remote_tags["v1"] == SHA


def test_major_release_starts_its_own_tag():
    """A major release creates v2.0.0 and a new v2; v1 stays where it is."""
    git = FakeGit()
    releaser = Releaser("major", git)
    releaser.check()
    assert any("new, at" in line for line in releaser.plan)
    assert any("stay there" in line for line in releaser.plan)
    releaser.release()
    releaser.move_major_tag()
    assert git.created == ["v2.0.0"]
    assert (git.remote_tags["v1"], git.remote_tags["v2"]) == (OLD, SHA)


def test_latest_release_is_the_highest_published_version():
    """The latest release is the highest vX.Y.Z, ignoring drafts and other tags."""
    releases = [
        {"tagName": "v1.9.0", "isDraft": False},
        {"tagName": "v1.10.0", "isDraft": False},
        {"tagName": "v1.11.0", "isDraft": True},
        {"tagName": "v1", "isDraft": False},
    ]
    git = FakeGit(releases=releases)
    full_release(git, "patch")
    assert git.created == ["v1.10.1"]


def test_commit_option():
    """--commit releases that commit, once it resolves to a full SHA on main."""
    git = FakeGit()
    full_release(git, "patch", commit="abc1234")
    assert ("git", "rev-parse", "--verify", "abc1234^{commit}") in git.calls
    assert git.remote_tags["v1"] == SHA


def test_plan():
    """The plan names the commit, the self-test run, both versions and the major tag's move."""
    git = FakeGit()
    releaser = Releaser("minor", git)
    releaser.check()
    plan = "\n".join(releaser.plan)
    assert SHA in plan
    assert "Merge pull request #3" in plan
    assert GREEN[0]["url"] in plan
    assert "v1.0.0 -> v1.1.0" in plan
    assert f"v1: {OLD} -> {SHA}" in plan


# --- Checks before the release ---


@pytest.mark.parametrize(
    "git, message",
    [
        (FakeGit(origin="git@github.com:someone/workflows.git"), "not infrahouse/workflows"),
        (FakeGit(immutable_releases="false"), "Immutable releases are off"),
        (FakeGit(first_parent=False), "isn't on origin/main's first-parent line"),
        (FakeGit(points_at="v1.0.0\nv1"), "already tagged v1.0.0"),
        (FakeGit(newer=False), "isn't newer than the latest release, v1.0.0"),
        (FakeGit(bare_tags={"v1.1.0": OTHER}), f"The tag v1.1.0 already exists, at {OTHER}"),
        (FakeGit(runs=[]), "No self-test run of a push to main"),
        (FakeGit(runs=[{"status": "in_progress", "conclusion": "", "url": "u"}]), "is in_progress"),
        (FakeGit(runs=[{"status": "completed", "conclusion": "failure", "url": "u"}]), "is completed, failure"),
        (FakeGit(runs=[{"status": "completed", "conclusion": "failure", "url": "u"}] + GREEN), "failure"),
        (FakeGit(releases=[]), "has no release"),
    ],
)
def test_check_refuses(git: FakeGit, message: str):
    """
    Another remote, mutable releases, a commit off main's first-parent line, already tagged, older than the latest
    release, a taken tag, or no green newest self-test run of the push to main: refused before anything.
    """
    releaser = Releaser("minor", git)
    with pytest.raises(ReleaseError, match=message):
        releaser.check()
        assert releaser.plan
    assert not git.created
    assert not git.pushed


def test_unknown_commit():
    """A --commit that doesn't resolve stops the release."""
    with pytest.raises(ReleaseError, match="unknown revision"):
        Releaser("patch", FakeGit(), commit="nope").check()


# --- Checks after the release ---


@pytest.mark.parametrize(
    "git, message",
    [
        (FakeGit(tag_commit=OTHER), f"v1.1.0 is at {OTHER}"),
        (FakeGit(immutable="false"), "isn't immutable"),
    ],
)
def test_major_tag_stays_when_the_release_is_wrong(git: FakeGit, message: str):
    """If the release's tag isn't at the commit, or the release isn't immutable, v1 doesn't move."""
    releaser = Releaser("minor", git)
    releaser.check()
    with pytest.raises(ReleaseError, match=message):
        releaser.release()
    assert not git.pushed
    assert git.remote_tags["v1"] == OLD


def test_move_is_checked():
    """If the remote tag isn't at the commit after the push, the release says so."""
    git = FakeGit(push_lands=False)
    releaser = Releaser("minor", git)
    releaser.check()
    releaser.release()
    with pytest.raises(ReleaseError, match=f"v1 is at {OLD}"):
        releaser.move_major_tag()


# --- The command line ---


@pytest.fixture(name="fake_git")
def fixture_fake_git(monkeypatch: pytest.MonkeyPatch) -> FakeGit:
    """A FakeGit that main() gets as its CommandRunner."""
    git = FakeGit()
    monkeypatch.setattr(release, "CommandRunner", lambda: git)
    return git


def test_cli_releases_after_yes(fake_git: FakeGit):
    """Answering y releases and moves the major tag."""
    result = CliRunner().invoke(main, ["minor"], input="y\n")
    assert result.exit_code == 0, result.output
    assert "Release v1.1.0 and move v1?" in result.output
    assert "Released v1.1.0" in result.output
    assert f"Moved v1 to {SHA}" in result.output
    assert fake_git.remote_tags["v1"] == SHA


@pytest.mark.parametrize("answer", ["n\n", "\n"])
def test_cli_stops_without_yes(fake_git: FakeGit, answer: str):
    """Anything but y, the default included, releases nothing."""
    result = CliRunner().invoke(main, ["minor"], input=answer)
    assert result.exit_code == 1
    assert "Aborted" in result.output
    assert not fake_git.created
    assert not fake_git.pushed


def test_cli_failed_check(monkeypatch: pytest.MonkeyPatch):
    """A failed check is an error, before the prompt."""
    monkeypatch.setattr(release, "CommandRunner", lambda: FakeGit(runs=[]))
    result = CliRunner().invoke(main, ["patch"])
    assert result.exit_code == 1
    assert "Error: No self-test run" in result.output
    assert "Release v" not in result.output


@pytest.mark.parametrize(
    "git, message",
    [
        (FakeGit(fetch_after_create_fails=True), "git fetch --tags --force origin failed"),
        (FakeGit(tag_commit=OTHER), f"v1.1.0 is at {OTHER}"),
        (FakeGit(push_lands=False), f"v1 is at {OLD}"),
    ],
)
def test_cli_failure_after_the_release(monkeypatch: pytest.MonkeyPatch, git: FakeGit, message: str):
    """A failure after the release is created says the release exists, and how to move the major tag by hand."""
    monkeypatch.setattr(release, "CommandRunner", lambda: git)
    result = CliRunner().invoke(main, ["minor"], input="y\n")
    assert result.exit_code == 1
    assert message in result.output
    assert "The release v1.1.0 exists" in result.output
    assert f'git push -f origin "{SHA}:refs/tags/v1"' in result.output
    assert "Moved v1" not in result.output


def test_cli_failure_before_the_release_has_no_recovery(monkeypatch: pytest.MonkeyPatch):
    """A failure before the release is created says nothing about one."""
    monkeypatch.setattr(release, "CommandRunner", lambda: FakeGit(newer=False))
    result = CliRunner().invoke(main, ["minor"], input="y\n")
    assert result.exit_code == 1
    assert "isn't newer" in result.output
    assert "exists" not in result.output


def test_cli_refuses_unknown_part():
    """Only patch, minor and major."""
    result = CliRunner().invoke(main, ["micro"])
    assert result.exit_code == 2


# --- CommandRunner and the Makefile ---


def test_command_runner_returns_output():
    """run() returns the command's output, stripped."""
    assert CommandRunner().run("printf", "  out\n") == "out"


def test_command_runner_raises_with_stderr():
    """A failed command raises ReleaseError with its standard error."""
    with pytest.raises(ReleaseError, match="went wrong"):
        CommandRunner().run("sh", "-c", "echo went wrong >&2; exit 3")


@pytest.mark.parametrize("method", ["run", "succeeds"])
def test_command_runner_times_out(method: str):
    """A command that hangs, like a stalled fetch, fails the release instead of hanging it."""
    with pytest.raises(ReleaseError, match="took more than 0.2 s"):
        getattr(CommandRunner(timeout=0.2), method)("sleep", "5")


@pytest.mark.parametrize("command, expected", [(("true",), True), (("false",), False)])
def test_command_runner_succeeds(command: Tuple[str, ...], expected: bool):
    """succeeds() is the exit code, as a bool."""
    assert CommandRunner().succeeds(*command) is expected


@pytest.mark.parametrize("part", ["patch", "minor", "major"])
def test_make_targets(part: str):
    """make release-<part> runs the script with that part, and --commit only with RELEASE_COMMIT (dry run only)."""
    # Without the variables of a make that runs pytest (make test), and its "Entering directory" lines.
    ignored = ("RELEASE_COMMIT", "MAKEFLAGS", "MFLAGS", "MAKELEVEL")
    env = {key: value for key, value in os.environ.items() if key not in ignored}
    dry_run = ["make", "-n", "--no-print-directory", f"release-{part}"]
    plain = subprocess.run(dry_run, cwd=REPOSITORY_ROOT, env=env, capture_output=True, text=True, check=True)
    assert plain.stdout.split() == ["python", "scripts/release.py", part]
    pinned = subprocess.run(
        [*dry_run, "RELEASE_COMMIT=abc1234"],
        cwd=REPOSITORY_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert pinned.stdout.split() == ["python", "scripts/release.py", part, "--commit", "abc1234"]
