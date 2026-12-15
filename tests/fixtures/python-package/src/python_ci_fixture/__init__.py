"""
The python-ci self-test's fixture library: one function, which its test calls.
"""

import sys


def python_version() -> str:
    """
    The running Python's version.

    :return: ``major.minor``, as python-ci's matrix names it.
    """
    return f"{sys.version_info.major}.{sys.version_info.minor}"
