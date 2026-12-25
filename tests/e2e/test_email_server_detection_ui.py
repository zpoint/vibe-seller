"""Settings → Email → Add: the servers fill in from the address alone.

A real browser types an address and leaves the field; the app's own
server asks DNS for the domain's MX record and the form shows the mail
servers. The only stand-in is the DNS server, served by this test, so
the lookup itself (query, timeout, order of the answers) is the real one.

No model is involved. Nothing is saved: a saved mailbox would make the
server connect to the real mail host.
"""

import socket
import threading

import dns.flags
import dns.message
import dns.rcode
import dns.rrset
from playwright.sync_api import Page, expect
import pytest

from tests.e2e.own_server import owned_agent_stack

pytestmark = pytest.mark.e2e

# domain -> the MX records its owner publishes
ZONE = {
    'tencent.example': ['5 mxbiz1.qq.com.', '10 mxbiz2.qq.com.'],
    'alibaba.example': [
        '5 mx1.qiye.aliyun.com.',
        '10 mx2.qiye.aliyun.com.',
        '15 mx3.qiye.aliyun.com.',
    ],
    'netease-east.example': [
        '5 hzmx01.mxmail.netease.com.',
        '10 hzmx02.mxmail.netease.com.',
    ],
    'netease-north.example': [
        '5 qiye163mx01.mxmail.netease.com.',
        '10 qiye163mx02.mxmail.netease.com.',
    ],
    'google.example': [
        '10 alt3.aspmx.l.google.com.',
        '1 aspmx.l.google.com.',
    ],
    'gateway.example': ['10 mail-gateway.example.'],
}


class FakeDns:
    """Answers MX questions from ``ZONE`` over UDP; NXDOMAIN otherwise."""

    def __init__(self):
        self.asked: list[str] = []
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.bind(('127.0.0.1', 0))
        self.address = f'127.0.0.1:{self._sock.getsockname()[1]}'
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self):
        while True:
            wire, client = self._sock.recvfrom(4096)
            if not wire:
                return
            query = dns.message.from_wire(wire)
            name = query.question[0].name
            domain = name.to_text(omit_final_dot=True)
            self.asked.append(domain)
            reply = dns.message.make_response(query)
            reply.flags |= dns.flags.RA
            if domain in ZONE:
                reply.answer.append(
                    dns.rrset.from_text(name, 60, 'IN', 'MX', *ZONE[domain])
                )
            else:
                reply.set_rcode(dns.rcode.NXDOMAIN)
            self._sock.sendto(reply.to_wire(), client)

    def close(self):
        # An empty datagram ends the loop; closing alone would leave
        # recvfrom blocked.
        host, port = self._sock.getsockname()
        self._sock.sendto(b'', (host, port))
        self._thread.join(timeout=5)
        self._sock.close()


@pytest.fixture(scope='module')
def fake_dns():
    server = FakeDns()
    yield server
    server.close()


@pytest.fixture(scope='module', autouse=True)
def server(fake_dns):
    with owned_agent_stack(
        env={'VIBE_MAIL_DNS_SERVER': fake_dns.address}, auto_answer=False
    ) as owned:
        yield owned


@pytest.fixture
def form(authenticated_page: Page):
    page = authenticated_page
    page.get_by_test_id('nav-settings').click()
    page.get_by_role('button', name='Email', exact=True).click()
    page.get_by_role('button', name='Add Email').click()
    return page


def _type_address(page: Page, address: str):
    field = page.get_by_placeholder('user@example.com')
    field.fill(address)
    field.press('Tab')


def _expect_servers(page: Page, imap: str, smtp: str, smtp_port: str):
    expect(page.get_by_placeholder('imap.gmail.com')).to_have_value(imap)
    expect(page.get_by_placeholder('smtp.gmail.com')).to_have_value(smtp)
    ports = page.locator('input[type=number]')
    expect(ports.nth(0)).to_have_value('993')
    expect(ports.nth(1)).to_have_value(smtp_port)


@pytest.mark.parametrize(
    ('domain', 'imap', 'smtp', 'smtp_port'),
    [
        (
            'tencent.example',
            'imap.exmail.qq.com',
            'smtp.exmail.qq.com',
            '465',
        ),
        (
            'alibaba.example',
            'imap.qiye.aliyun.com',
            'smtp.qiye.aliyun.com',
            '465',
        ),
        (
            'netease-east.example',
            'imaphz.qiye.163.com',
            'smtphz.qiye.163.com',
            '465',
        ),
        (
            'netease-north.example',
            'imap.qiye.163.com',
            'smtp.qiye.163.com',
            '465',
        ),
        ('google.example', 'imap.gmail.com', 'smtp.gmail.com', '587'),
        # A mail gateway hides the provider: still only a guess.
        (
            'gateway.example',
            'imap.gateway.example',
            'smtp.gateway.example',
            '465',
        ),
    ],
)
def test_the_form_fills_in_a_company_mailbox(
    form: Page, fake_dns, domain, imap, smtp, smtp_port
):
    _type_address(form, f'ops@{domain}')
    _expect_servers(form, imap, smtp, smtp_port)
    assert domain in fake_dns.asked


def test_changing_the_address_changes_the_servers(form: Page):
    _type_address(form, 'ops@tencent.example')
    _expect_servers(form, 'imap.exmail.qq.com', 'smtp.exmail.qq.com', '465')
    _type_address(form, 'ops@google.example')
    _expect_servers(form, 'imap.gmail.com', 'smtp.gmail.com', '587')
