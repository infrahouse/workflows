# Releasing

Callers reference the shared workflows at `@v1`. `v1` is a tag that the maintainers move, and only to a commit that
is already an immutable release `v1.N.M` with a green self-test run. A rollback moves `v1` back to an earlier
release. Both run on a maintainer's machine from a clone of `infrahouse/workflows`: a promotion with
`make release-patch`, `make release-minor` or `make release-major`, a rollback with Git alone.

Tag rulesets (managed by github-control) let only the `maintainers` team create, move or delete `v*` tags, and let
nobody move or delete a release tag `vX.Y.Z`. Immutable releases are on, so a published release and its tag can't
change.

**`v1` is a plain tag, never a release.** Never publish a GitHub release named `v1` (or `v2`): it would be immutable,
and its tag could no longer move.

The commands work in bash and in zsh (the macOS default). Each `${VAR:?}` stops the command when the variable is
empty, for example in a new terminal: `git push -f origin ":refs/tags/v1"` would delete `v1`.

## Promotion

After a pull request merges into `main`, choose the version (see [When to bump](#when-to-bump)) and run one target,
in the clone's virtualenv (`make bootstrap`), with Git and `gh` signed in as a maintainer:

```bash
make release-minor
```

`make release-patch`, `make release-minor` and `make release-major` run
[`scripts/release.py`](scripts/release.py), which does the steps below and stops at the first that fails:

1. checks that `origin` is `infrahouse/workflows` and that its immutable releases are on, fetches it, and takes
   `origin/main`;
2. checks the commit: on `main`'s first-parent line (a merge commit, not a pull request's own commit), without a
   release tag, newer than the latest release's commit (a release never goes backwards; that is a rollback), and the
   new version's tag not taken;
3. checks that the newest self-test run of a push to `main` on that commit completed with success;
4. computes the version from the latest release (`vX.Y.Z+1`, `vX.Y+1.0` or `vX+1.0.0`), prints the commit, the run,
   both versions and the major tag's move, and asks; anything but `y` stops it;
5. creates the immutable release on the commit, and checks the tag's commit and that the release is immutable;
6. moves the major tag to the commit with `git push -f`, and checks `git ls-remote`.

If `main` has moved on since the merge, release the merge commit:
`make release-minor RELEASE_COMMIT=<sha>`. `make release-major` creates `v2.0.0` and a new `v2`, and leaves `v1`
where it is (see [When to bump](#when-to-bump)).

Nothing is written before step 5. If anything fails after the release is created, including a git or gh command or
one that takes more than five minutes, the error says the release exists, and gives the commands of step 4 below
that move the major tag once the release is right. A wrong tag or a mutable release never moves it.

### By hand

The same steps, as commands:

1. Find the merge commit and check that its own self-test run passed (the self-test runs on every push to `main`):

   ```bash
   git fetch origin
   SHA=$(git rev-parse origin/main)
   gh run list --repo infrahouse/workflows --workflow self-test.yml --commit "$SHA" --event push --branch main \
     --json status,conclusion,url
   ```

   Go on only when the newest run is `completed` with `success`. If `main` has moved on since the merge, set `SHA` to
   the merge commit instead: a commit of `main`'s first-parent line (`git log --first-parent origin/main`), never a
   pull request's own commit, whose run tested the pull request's merge with `main` instead.

2. Choose the version (see [When to bump](#when-to-bump)) from the latest release:

   ```bash
   gh release list --repo infrahouse/workflows --limit 5
   ```

3. Create the immutable release on that commit. `gh` creates the tag `v1.N.M` with it:

   ```bash
   VERSION=v1.N.M
   [[ "$VERSION" =~ ^v1[.][0-9]+[.][0-9]+$ ]] && gh release create "$VERSION" --repo infrahouse/workflows \
     --target "${SHA:?}" --title "$VERSION" --generate-notes
   git fetch --tags --force origin
   git rev-parse "$VERSION^{commit}"
   gh api "repos/infrahouse/workflows/releases/tags/$VERSION" --jq .immutable
   ```

   Replace `v1.N.M` with the version: the `[[ ... ]]` test refuses anything that isn't `v1.<minor>.<patch>`, so the
   placeholder, or `v1`, never becomes a release, which couldn't be removed. `git rev-parse` must print `$SHA`, and the
   API `true`.

4. Move `v1` to it:

   ```bash
   git push -f origin "${SHA:?}:refs/tags/v1"
   git ls-remote origin refs/tags/v1
   ```

   `git ls-remote` must print `$SHA`. The first promotion creates `v1` the same way.

Callers use the new commit from their next run: GitHub resolves `@v1` when a run starts.

## Rollback

Move `v1` back to the previous release's commit. It needs only Git, not Actions, so it works even when the shared
workflows are what broke:

```bash
git fetch --tags --force origin
PREVIOUS=v1.N.M
PREVIOUS_SHA=$(git rev-parse --verify "${PREVIOUS:?}^{commit}")
git push -f origin "${PREVIOUS_SHA:?}:refs/tags/v1"
git ls-remote origin refs/tags/v1
```

`PREVIOUS` is the last good release; `git ls-remote` must print `$PREVIOUS_SHA`. If `PREVIOUS` names no release,
`git rev-parse` fails, and the push stops instead of deleting `v1`.

**Never delete and recreate `v1`.** Between the two, every caller's run fails to resolve `@v1`. Always move it with
`git push -f`.

The broken release stays: release tags can't be deleted or moved. Fix forward in a new pull request and promote a new
release.

## When to bump

- **Minor**, `v1.N+1.0`: a new workflow, or a new optional input or secret whose default keeps today's behavior.
  Also a changed default that no caller relies on: every caller of the workflow passes that input itself, so no run
  changes. The pull request, which the generated release notes link, names the default, its old value and the callers
  it checked. v1.3.0 changed module CD's `python-version` from `"3.14"` to `"3.13"` this way: its only caller,
  terraform-aws-state-bucket, passes `"3.13"`.
  Also a raised limit, even one that callers rely on: a longer `timeout-minutes`, or a longer `role-duration-seconds`
  that every role the callers assume allows (AWS refuses a session longer than the role's maximum session duration).
  A run that finished within the old limit runs the same, and one that the old limit cut off runs on. The pull request
  names the limit, its old and new values, the callers it checked and their roles' maximums. v1.4.0 raised module
  CI's `timeout-minutes` from 120 to 240 and its `role-duration-seconds` from 7200 to 28800 this way: its only caller,
  terraform-aws-state-bucket, passes neither, and its role, like every module tester role, allows 43200.
- **Patch**, `v1.N.M+1`: a fix, or Renovate's pin updates, that changes no input. If an updated action changes what
  callers see (for example a newer runner it requires), say so in the release notes.
- **Major**, `v2.0.0`: anything that can break a caller. A removed or renamed input, a changed default that a caller
  relies on (a lowered limit included; a raised one is minor, as above), a changed meaning, a new required input, more
  `permissions`, or a renamed workflow file or job, which renames the callers' checks.

A major release gets its own moving tag, `v2`, promoted and rolled back the same way (`make release-major`, or
`git push -f origin "${SHA:?}:refs/tags/v2"` by hand). `v1` stays where it is, and callers move to `@v2`
deliberately, with their required checks updated in github-control.
