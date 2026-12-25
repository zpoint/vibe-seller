"""Which servers a mailbox address leads to."""

import dns.exception
import dns.resolver
import dns.rrset
import pytest

from app.channels import email_discovery
from app.channels.email_discovery import discover_servers

pytestmark = pytest.mark.unit

# Captured at import: conftest stubs it for every test.
real_mx_hosts = email_discovery.mx_hosts


def _mx(monkeypatch, *hosts):
    monkeypatch.setattr(email_discovery, 'mx_hosts', lambda domain: list(hosts))


@pytest.mark.parametrize(
    ('mx', 'imap', 'smtp'),
    [
        ('mxbiz1.qq.com', 'imap.exmail.qq.com', 'smtp.exmail.qq.com'),
        (
            'mx1.qiye.aliyun.com',
            'imap.qiye.aliyun.com',
            'smtp.qiye.aliyun.com',
        ),
        ('mxn.mxhichina.com', 'imap.qiye.aliyun.com', 'smtp.qiye.aliyun.com'),
        (
            'hzmx01.mxmail.netease.com',
            'imaphz.qiye.163.com',
            'smtphz.qiye.163.com',
        ),
        (
            'qiye163mx01.mxmail.netease.com',
            'imap.qiye.163.com',
            'smtp.qiye.163.com',
        ),
        ('smtp.google.com', 'imap.gmail.com', 'smtp.gmail.com'),
        ('aspmx.l.google.com', 'imap.gmail.com', 'smtp.gmail.com'),
        ('alt1.aspmx.l.google.com', 'imap.gmail.com', 'smtp.gmail.com'),
        ('aspmx2.googlemail.com', 'imap.gmail.com', 'smtp.gmail.com'),
    ],
)
def test_company_domain_is_found_by_its_mx(monkeypatch, mx, imap, smtp):
    _mx(monkeypatch, mx)
    found = discover_servers('ops@example.com')
    assert (found.imap_host, found.imap_port) == (imap, 993)
    assert found.smtp_host == smtp
    # Google documents STARTTLS on 587; the others SSL on 465.
    google = smtp == 'smtp.gmail.com'
    assert (found.smtp_port, found.smtp_use_starttls) == (
        (587, True) if google else (465, False)
    )
    assert found.source == 'mx'


@pytest.mark.parametrize(
    'mx',
    [
        'mx1.qq.com',  # qq.com itself, not Exmail
        'yeahmx01.mxmail.netease.com',  # NetEase, not company mail
        'mxbiz1.qq.com.example.net',  # only looks like it
        'gateway.example.net',
    ],
)
def test_an_unrecognised_mx_is_a_guess(monkeypatch, mx):
    _mx(monkeypatch, mx)
    found = discover_servers('ops@example.com')
    assert found.imap_host == 'imap.example.com'
    assert found.source == 'heuristic'


def test_a_listed_provider_asks_no_dns(monkeypatch):
    def refuse(domain):
        raise AssertionError('looked up MX for a listed provider')

    monkeypatch.setattr(email_discovery, 'mx_hosts', refuse)
    assert discover_servers('User@QQ.com').imap_host == 'imap.qq.com'


def test_mx_hosts_come_most_preferred_first(monkeypatch):
    answer = dns.rrset.from_text(
        'example.com.', 60, 'IN', 'MX', '10 B.example.net.', '5 a.example.net.'
    )
    monkeypatch.setattr(
        dns.resolver.Resolver, 'resolve', lambda *a, **k: answer
    )
    assert real_mx_hosts('example.com') == ['a.example.net', 'b.example.net']


@pytest.mark.parametrize(
    'error',
    [
        dns.resolver.NXDOMAIN(),
        dns.resolver.NoAnswer(),
        dns.exception.Timeout(),
        dns.resolver.NoResolverConfiguration(),
        OSError('network unreachable'),
    ],
)
def test_a_failed_lookup_is_no_mx(monkeypatch, error):
    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(dns.resolver.Resolver, 'resolve', fail)
    assert real_mx_hosts('example.com') == []


@pytest.mark.parametrize('domain', ['', 'a..b', 'x' * 70 + '.com'])
def test_a_malformed_domain_is_no_mx(domain):
    """dnspython rejects these before sending anything."""
    if domain:
        assert real_mx_hosts(domain) == []
    else:
        assert discover_servers('ops@').source == 'heuristic'
