"""IMAP and SMTP server auto-discovery from an email address.

A provider's own domain (``qq.com``) is in the tables below. A company
mailbox uses the company's domain, which says nothing about who hosts
it, so the domain's MX record is looked up: it names the mail service.
"""

from dataclasses import dataclass
import logging
import os
import re

import dns.exception
import dns.resolver

logger = logging.getLogger(__name__)

KNOWN_IMAP_SERVERS: dict[str, tuple[str, int]] = {
    # NetEase
    '163.com': ('imap.163.com', 993),
    '126.com': ('imap.126.com', 993),
    'yeah.net': ('imap.yeah.net', 993),
    # Google
    'gmail.com': ('imap.gmail.com', 993),
    'googlemail.com': ('imap.gmail.com', 993),
    # Microsoft
    'outlook.com': ('outlook.office365.com', 993),
    'hotmail.com': ('outlook.office365.com', 993),
    'live.com': ('outlook.office365.com', 993),
    # Chinese providers
    'qq.com': ('imap.qq.com', 993),
    'foxmail.com': ('imap.qq.com', 993),
    'sina.com': ('imap.sina.com', 993),
    'sohu.com': ('imap.sohu.com', 993),
    'aliyun.com': ('imap.aliyun.com', 993),
    # Yahoo
    'yahoo.com': ('imap.mail.yahoo.com', 993),
    'yahoo.co.jp': ('imap.mail.yahoo.co.jp', 993),
}

# (host, port, use_starttls)
# use_starttls=True means SMTP+STARTTLS; False means SMTP_SSL
KNOWN_SMTP_SERVERS: dict[str, tuple[str, int, bool]] = {
    # NetEase
    '163.com': ('smtp.163.com', 465, False),
    '126.com': ('smtp.126.com', 465, False),
    'yeah.net': ('smtp.yeah.net', 465, False),
    # Google
    'gmail.com': ('smtp.gmail.com', 587, True),
    'googlemail.com': ('smtp.gmail.com', 587, True),
    # Microsoft
    'outlook.com': ('smtp.office365.com', 587, True),
    'hotmail.com': ('smtp.office365.com', 587, True),
    'live.com': ('smtp.office365.com', 587, True),
    # Chinese providers
    'qq.com': ('smtp.qq.com', 465, False),
    'foxmail.com': ('smtp.qq.com', 465, False),
    'sina.com': ('smtp.sina.com', 465, False),
    'sohu.com': ('smtp.sohu.com', 465, False),
    'aliyun.com': ('smtp.aliyun.com', 465, False),
    # Yahoo
    'yahoo.com': ('smtp.mail.yahoo.com', 465, False),
    'yahoo.co.jp': ('smtp.mail.yahoo.co.jp', 465, False),
}


@dataclass(frozen=True)
class MailServers:
    """Where a mailbox receives and sends, and how that was found.

    ``source``: ``known`` (the provider's own domain), ``mx`` (a company
    domain whose MX record names the provider) or ``heuristic`` (a guess
    from the domain name).
    """

    imap_host: str
    imap_port: int
    smtp_host: str
    smtp_port: int
    # True = STARTTLS (port 587), False = SMTP_SSL (port 465)
    smtp_use_starttls: bool
    source: str


# Hosted company mail: MX host -> its servers. Every row comes from the
# provider's documentation; add one only with the same evidence.
#   Tencent Exmail  open.work.weixin.qq.com/help2/pc/15333 (MX), /19886
#   Alibaba Mail    help.aliyun.com/zh/document_detail/36723.html (MX,
#                   current and older), /36576.html
#   NetEase         office.163.com/helpCenter/mail/d/1892497169465356290
#                   (MX, East China), /1967405873862115330 (servers);
#                   North China: qiye.163.com client manual (servers),
#                   support.huaweicloud.com/dns_faq/dns_faq_044.html (MX)
#   Google          support.google.com/a/answer/174125 (MX, legacy names
#                   start with "aspmx"), /9003945
_HOSTED_BY_MX: tuple[tuple[re.Pattern[str], MailServers], ...] = (
    (
        re.compile(r'mxbiz[12]\.qq\.com'),
        MailServers(
            'imap.exmail.qq.com', 993, 'smtp.exmail.qq.com', 465, False, 'mx'
        ),
    ),
    (
        re.compile(r'mx[123]\.qiye\.aliyun\.com|mx[nw]\.mxhichina\.com'),
        MailServers(
            'imap.qiye.aliyun.com',
            993,
            'smtp.qiye.aliyun.com',
            465,
            False,
            'mx',
        ),
    ),
    (
        re.compile(r'hzmx0[12]\.mxmail\.netease\.com'),
        MailServers(
            'imaphz.qiye.163.com', 993, 'smtphz.qiye.163.com', 465, False, 'mx'
        ),
    ),
    (
        re.compile(r'qiye163mx0[12]\.mxmail\.netease\.com'),
        MailServers(
            'imap.qiye.163.com', 993, 'smtp.qiye.163.com', 465, False, 'mx'
        ),
    ),
    (
        re.compile(
            r'smtp\.google\.com'
            r'|(alt\d\.)?aspmx\.l\.google\.com'
            r'|aspmx\d\.googlemail\.com'
        ),
        MailServers('imap.gmail.com', 993, 'smtp.gmail.com', 587, True, 'mx'),
    ),
)

# A healthy lookup takes well under a second; the add-mailbox form waits
# for this one, so a dead DNS server must not hold it for long.
_MX_TIMEOUT_S = 3.0


def _resolver() -> dns.resolver.Resolver:
    """The machine's DNS, or the ``ip:port`` in ``VIBE_MAIL_DNS_SERVER``."""
    server = os.environ.get('VIBE_MAIL_DNS_SERVER', '').strip()
    if not server:
        return dns.resolver.get_default_resolver()
    resolver = dns.resolver.Resolver(configure=False)
    host, _, port = server.rpartition(':')
    resolver.nameservers = [host]
    resolver.port = int(port)
    return resolver


def mx_hosts(domain: str) -> list[str]:
    """The domain's MX hosts, most preferred first ([] when unknown)."""
    try:
        answer = _resolver().resolve(
            domain, 'MX', lifetime=_MX_TIMEOUT_S, search=False
        )
    except (dns.exception.DNSException, OSError) as e:
        logger.info('No MX answer for a mailbox domain: %s', type(e).__name__)
        return []
    records = sorted(answer, key=lambda r: r.preference)
    return [r.exchange.to_text(omit_final_dot=True).lower() for r in records]


def discover_servers(email: str) -> MailServers:
    """The mailbox's servers. Blocks on DNS: call it off the event loop."""
    domain = email.rsplit('@', 1)[-1].strip().lower()
    imap = KNOWN_IMAP_SERVERS.get(domain)
    smtp = KNOWN_SMTP_SERVERS.get(domain)
    if imap and smtp:
        return MailServers(*imap, *smtp, 'known')
    for host in mx_hosts(domain) if '.' in domain else ():
        for pattern, servers in _HOSTED_BY_MX:
            if pattern.fullmatch(host):
                return servers
    return MailServers(
        f'imap.{domain}', 993, f'smtp.{domain}', 465, False, 'heuristic'
    )
