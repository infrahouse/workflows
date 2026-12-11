"""
Runs the script of an ``actions/github-script`` step with ``node``, as the action runs it, against fakes.

actions/github-script v7 runs its ``script`` as the body of an async function of ``require``, ``github``,
``context`` and ``core`` (and more, which the scripts here don't use). The fakes record every call to the GitHub API
and every output, and answer with what the test gives: the pull request and the issue's comments.
"""

import json
import subprocess
from pathlib import Path
from typing import List, Optional

# The harness, in JavaScript. argv: the state file (what the fakes answer, and the context), the script file, and the
# file the result is written to: the API calls in order, the outputs, and the script's return value.
HARNESS = """
const fs = require('fs');
const state = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const script = fs.readFileSync(process.argv[3], 'utf8');
const calls = [];
const outputs = {};

function record(method, answer) {
  return async (args) => {
    calls.push({ method, args });
    return { data: answer(args) };
  };
}

const github = {
  rest: {
    pulls: { get: record('pulls.get', () => state.pull) },
    issues: {
      listComments: record('issues.listComments', () => state.comments),
      createComment: record('issues.createComment', () => ({})),
      updateComment: record('issues.updateComment', () => ({})),
    },
  },
};
const core = { setOutput: (name, value) => { outputs[name] = value; } };
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;

(async () => {
  const run = new AsyncFunction('require', 'github', 'context', 'core', script);
  const result = await run(require, github, state.context, core);
  fs.writeFileSync(process.argv[4], JSON.stringify({ calls, outputs, result: result === undefined ? null : result }));
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
"""

OWNER = "infrahouse"
REPOSITORY = "terraform-aws-a-module"


def context(number: Optional[int] = None, payload: Optional[dict] = None) -> dict:
    """
    The ``context`` of a module repository's run, as github-script gives it.

    :param number: The issue's or pull request's number, for ``context.issue``.
    :param payload: The event's payload, for ``context.payload``.
    :return: The context, with ``repo``, ``issue`` and ``payload``.
    """
    return {
        "repo": {"owner": OWNER, "repo": REPOSITORY},
        "issue": {"owner": OWNER, "repo": REPOSITORY, "number": number},
        "payload": payload or {},
    }


def run_github_script(
    script: str,
    directory: Path,
    run_context: dict,
    pull: Optional[dict] = None,
    comments: Optional[List[dict]] = None,
) -> dict:
    """
    Run a github-script step's script with node, in ``directory``.

    :param script: The step's ``script``.
    :param directory: The working directory, as the job's workspace. The harness's files are written beside it.
    :param run_context: The ``context`` (see :func:`context`).
    :param pull: What ``github.rest.pulls.get`` answers.
    :param comments: What ``github.rest.issues.listComments`` answers.
    :return: ``calls`` (each ``{"method", "args"}``, in order), ``outputs`` and ``result``, the script's return value.
    :raises subprocess.CalledProcessError: If the script throws.
    """
    harness = directory.parent / f"{directory.name}-harness.js"
    harness.write_text(HARNESS, encoding="utf-8")
    state = directory.parent / f"{directory.name}-state.json"
    state.write_text(json.dumps({"context": run_context, "pull": pull, "comments": comments or []}), encoding="utf-8")
    script_file = directory.parent / f"{directory.name}-script.js"
    script_file.write_text(script, encoding="utf-8")
    result = directory.parent / f"{directory.name}-result.json"
    subprocess.run(
        ["node", str(harness), str(state), str(script_file), str(result)],
        cwd=directory,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(result.read_text(encoding="utf-8"))
