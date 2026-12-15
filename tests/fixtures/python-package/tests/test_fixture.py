"""
The fixture library's test, in the virtualenv that ``make bootstrap`` made with the step's python3.
"""

import sys

from python_ci_fixture import python_version


def test_python_version():
    """The library runs, on the virtualenv's Python."""
    assert python_version() == f"{sys.version_info[0]}.{sys.version_info[1]}"
    assert sys.prefix != sys.base_prefix
