"""The release publishes only an installer of the planned version."""

import pytest

from scripts import check_installer_version as check

pytestmark = pytest.mark.unit


def _setup_exe(tmp_path, version):
    """A file holding the version string the way Inno Setup writes it."""
    path = tmp_path / 'VibeSeller-Setup.exe'
    entry = f'ProductVersion\0{version:<48}\0\0'
    path.write_bytes(b'MZ\0\0' + entry.encode('utf-16-le') + b'payload')
    return path


def test_the_planned_version_passes(tmp_path):
    exe = _setup_exe(tmp_path, '1.2.3')
    assert check.main([str(exe), '1.2.3']) == 0


@pytest.mark.parametrize('version', ['99.0.7', '1.2.30', ''])
def test_any_other_version_fails(tmp_path, version):
    exe = _setup_exe(tmp_path, version)
    assert check.main([str(exe), '1.2.3']) == 1


def test_a_file_without_a_version_fails(tmp_path):
    exe = tmp_path / 'VibeSeller-Setup.exe'
    exe.write_bytes(b'MZ not an installer')
    assert check.main([str(exe), '1.2.3']) == 1
