"""
Fixtures that more than one test module uses.
"""

import pytest

from test_module_templates import SELF_TEST, Workflow


@pytest.fixture(name="self_test")
def fixture_self_test() -> Workflow:
    """self-test.yml, parsed."""
    return Workflow(SELF_TEST)
