"""The fixture's pytest options: the Google inputs of the self-test that runs it (see the fixture's Makefile)."""

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    """Add the Google inputs' options. The fixture's test-google target passes them."""
    parser.addoption("--google-provider", help="The self-test's gcp-workload-identity-provider")
    parser.addoption("--google-service-account", help="The self-test's gcp-service-account")
    parser.addoption("--google-project", help="The self-test's gcp-project")
