"""A trivial test of the fixture module, run by `make test` after `terraform init` and `terraform validate`."""

import json
import subprocess
from pathlib import Path

MODULE = Path(__file__).parent.parent


def test_module_is_valid():
    """Terraform validates the module."""
    result = subprocess.run(["terraform", "validate", "-json"], cwd=MODULE, capture_output=True, text=True, check=False)
    assert json.loads(result.stdout)["valid"] is True, result.stdout


def test_greeting():
    """The module builds its greeting from the name."""
    result = subprocess.run(
        ["terraform", "console", "-var", "name=self_test"],
        cwd=MODULE,
        input="local.greeting\n",
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == '"Hello, self_test!"'
