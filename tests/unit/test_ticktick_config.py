"""The TickTick connection config keeps its historical file contract.

An install that connected TickTick before the event-sync subsystem was
removed has its OAuth tokens in ``config/event_backends.json`` under
the ``dida365`` key. The config module must keep loading, refreshing
and saving through that exact path and format, and must not disturb
other keys a legacy install may still carry in the same file.
"""

import json

import pytest

from app import ticktick_config

pytestmark = pytest.mark.unit


def _write_legacy_file(tmp_path):
    """An existing install's event_backends.json (dida365 + leftovers)."""
    path = tmp_path / 'event_backends.json'
    path.write_text(
        json.dumps(
            {
                'dida365': {
                    'service_type': 'dida365',
                    'client_id': 'cid',
                    'client_secret_enc': 'enc-secret',
                    'access_token_enc': 'enc-access',
                    'refresh_token_enc': 'enc-refresh',
                    'expires_at': 1,
                },
                # Left over from the removed event-sync backends; a save
                # must keep it untouched on disk.
                'google_calendar': {'credentials_path': '/old/path'},
            },
            indent=2,
        ),
        encoding='utf-8',
    )
    return path


@pytest.fixture
def legacy_config(tmp_path, monkeypatch):
    path = _write_legacy_file(tmp_path)
    monkeypatch.setattr(ticktick_config, 'DIDA365_CONFIG_PATH', path)
    return path


def test_loads_existing_dida365_entry(legacy_config):
    config = ticktick_config.load_dida365_config()
    assert config['client_id'] == 'cid'
    assert config['access_token_enc'] == 'enc-access'
    assert config['refresh_token_enc'] == 'enc-refresh'


def test_token_refresh_round_trips_and_keeps_other_keys(legacy_config):
    """A token refresh rewrites dida365 and leaves other keys alone."""
    config = ticktick_config.load_dida365_config()
    config['access_token_enc'] = 'enc-new-access'
    ticktick_config.save_dida365_config(config)

    on_disk = json.loads(legacy_config.read_text(encoding='utf-8'))
    assert on_disk['dida365']['access_token_enc'] == 'enc-new-access'
    assert on_disk['google_calendar'] == {'credentials_path': '/old/path'}
    # The next boot loads what the refresh wrote.
    assert ticktick_config.load_dida365_config()['access_token_enc'] == (
        'enc-new-access'
    )


def test_missing_file_loads_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(
        ticktick_config,
        'DIDA365_CONFIG_PATH',
        tmp_path / 'event_backends.json',
    )
    assert ticktick_config.load_dida365_config() == {}


def test_save_creates_missing_file(tmp_path, monkeypatch):
    """First connection on a fresh install writes the historical file."""
    monkeypatch.setattr(
        ticktick_config,
        'DIDA365_CONFIG_PATH',
        tmp_path / 'event_backends.json',
    )
    ticktick_config.save_dida365_config({'client_id': 'cid'})
    on_disk = json.loads(
        (tmp_path / 'event_backends.json').read_text(encoding='utf-8')
    )
    assert on_disk == {'dida365': {'client_id': 'cid'}}
