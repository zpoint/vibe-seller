#!/usr/bin/env python3
"""Fail unless a Windows installer carries the expected version.

    python3 scripts/check_installer_version.py <Setup.exe> <version>

Inno Setup writes ``AppVersion`` into the ``ProductVersion`` string of
the Setup.exe version resource, padded with spaces. Reading it needs no
Windows and no unpacking, so the job that publishes the installer checks
the very file it is about to attach.
"""

import mmap
from pathlib import Path
import sys

_KEY = 'ProductVersion\0'.encode('utf-16-le')
# Room for the padded value after the key.
_VALUE_BYTES = 256


def installer_version(path: Path) -> str | None:
    """The ``ProductVersion`` string of *path*, or None without one."""
    with path.open('rb') as handle:
        with mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data:
            start = data.find(_KEY)
            if start < 0:
                return None
            start += len(_KEY)
            raw = data[start : start + _VALUE_BYTES]
    text = raw.decode('utf-16-le', errors='replace')
    # Alignment padding may precede the value.
    return text.lstrip('\0').split('\0', 1)[0].strip() or None


def main(argv: list[str]) -> int:
    path, expected = Path(argv[0]), argv[1]
    found = installer_version(path)
    if found != expected:
        print(
            f'::error::{path} carries version {found!r}, '
            f'this release is {expected!r}; not publishing it'
        )
        return 1
    print(f'{path} carries version {found}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
