"""The one shared primitive of every presigned URL: the key.

Each presigned surface (skill-archive uploads, task-file downloads,
task-attachment uploads) signs with an HMAC key DERIVED from the
install's JWT secret and a domain tag of its own. The derivation
lives here, once, so domain separation is a property of the system
rather than of each module's copy of the same three lines — and a
key leaked from one domain forges nothing in any other (a session
cookie, a different surface's URL).
"""

import hashlib
import hmac

from app.config import JWT_SECRET


def derived_key(domain: bytes) -> bytes:
    """The HMAC key for one presigned domain.

    *domain* is a stable, versioned tag unique to its surface, e.g.
    ``b'vibe-seller.task-download.v2'``. Bump the version in the tag
    when a domain's PAYLOAD framing changes — the new key then does
    not validate anything signed by the old one.
    """
    return hmac.new(JWT_SECRET.encode('utf-8'), domain, hashlib.sha256).digest()
