"""Unit: the request-code call of noon-shared/scripts/bh_noon_signin.py.

The login page offers "Continue with this user" even to a live session,
and for a remembered user that click signs straight in with no OTP step
(seen live on noon). The call must report ``signed_in`` there, not wait
for an OTP field that never comes and report a failure.

The script runs top to bottom under browser-use's harness globals, so it
is run here against a fake page.
"""

import json
from pathlib import Path
import runpy
import time

import pytest

pytestmark = pytest.mark.unit

SCRIPT = (
    Path(__file__).resolve().parents[2]
    / 'app/skills_v2/noon-shared/scripts/bh_noon_signin.py'
)
LOGIN_URL = 'https://login.noon.partners/en'
HOME_URL = 'https://welcome.noon.partners/en/home?project=PRJ100000'


class FakePage:
    """The login page; clicking Continue leads to *after_click*."""

    def __init__(self, after_click):
        self.after_click = after_click
        self.url = LOGIN_URL
        self.otp_shown = False

    def js(self, expr):
        if 'var re=/' in expr:  # _click_text measuring its target
            return json.dumps({'x': 10, 'y': 20})
        if 'maxLength===6' in expr:  # _otp_box
            return 'yes' if self.otp_shown else None
        if 'location.href' in expr:
            return self.url
        if 'innerText' in expr:
            return (
                "Welcome Back Log in to continue user@example.com You're "
                'already logged in. Continue with this user'
            )
        return None

    def click_at_xy(self, x, y):
        if self.after_click == 'signed_in':
            self.url = HOME_URL
        else:
            self.otp_shown = True


def _run(page, monkeypatch, capsys):
    clock = [1_000_000.0]
    monkeypatch.setattr(time, 'time', lambda: clock[0])
    monkeypatch.setattr(
        time, 'sleep', lambda s: clock.__setitem__(0, clock[0] + s)
    )
    monkeypatch.delenv('OTP', raising=False)
    harness = {
        'js': page.js,
        'click_at_xy': page.click_at_xy,
        'new_tab': lambda url: 'tab-1',
        'current_tab': lambda: {'targetId': 'tab-1'},
        'activate_tab': lambda target: 'tab-1',
        'wait_for_load': lambda: True,
        'capture_screenshot': lambda *a, **k: 'shot.png',
        'cdp': lambda *a, **k: {},
    }
    with pytest.raises(SystemExit):
        runpy.run_path(str(SCRIPT), init_globals=harness)
    line = capsys.readouterr().out.strip().splitlines()[-1]
    assert line.startswith('RESULT ')
    return json.loads(line[len('RESULT ') :])


def test_remembered_user_signed_in_by_continue(monkeypatch, capsys):
    out = _run(FakePage('signed_in'), monkeypatch, capsys)
    assert out['ok'] is True
    assert out['stage'] == 'signed_in'


def test_continue_that_asks_for_a_code_reports_otp_sent(monkeypatch, capsys):
    out = _run(FakePage('otp'), monkeypatch, capsys)
    assert out['ok'] is True
    assert out['stage'] == 'otp_sent'
    assert 'sent_at' in out
