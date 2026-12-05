"""Supported app family, separate from exact source and SQL protocol guards.

An accepted library still needs its original DBID/schema, field/domain authority,
fresh transaction guards and readback. The witness app's minor version identifies
the recorded evidence; it does not exclude compatible rekordbox 6 patch releases.
"""
import re


_VERSION = re.compile(r'([1-9][0-9]*)\.[0-9]+\.[0-9]+(?:\.[0-9]+)?', re.ASCII)


def is_rekordbox_6(version):
    if type(version) is not str:
        return False
    match = _VERSION.fullmatch(version)
    return match is not None and match.group(1) == '6'


def native_versions_compatible(accepted, observed):
    """Application-family admission only; this never grants source permission."""
    return is_rekordbox_6(accepted) and is_rekordbox_6(observed)
