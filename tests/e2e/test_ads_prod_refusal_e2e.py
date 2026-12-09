"""A spawned e2e server never reaches the production ads service.

Every harness protection (demo mode on owned servers, the conftest's
dead-port pin) lives at a call site that can be forgotten; the guard in
``app/ads_client.py`` is the floor under them. This module proves it
the way the harness actually loses: a server whose environment forgot
``VIBE_DEMO_MODE`` and ``VIBE_ADS_SERVICE_URL`` — so its ads client
resolves the PRODUCTION url, exactly what a forgotten switch leaves —
still refuses to register, loudly, naming the variables to set.

The refusal is asserted through the same route the settings panel
drives (``POST /api/ads/stores/sync``), whose first call would register
the installation and upload the store names.
"""

from __future__ import annotations

import pytest

from tests.e2e import e2e_helpers
from tests.e2e.own_server import owned_agent_stack

pytestmark = [pytest.mark.e2e]

#: A dead local proxy, in every spelling urllib/httpx read (lowercase
#: wins over uppercase, and a developer shell may export either): even
#: if the guard were removed, a request for the production host leaves
#: this machine only as a refused CONNECT to 127.0.0.1:9 — the test
#: can fail without ever reaching the service. Loopback stays direct
#: (``NO_PROXY``): the health probe and the test's own API calls must
#: not go through it.
_PROD_KEPT_LOCAL = {
    'HTTP_PROXY': 'http://127.0.0.1:9',
    'HTTPS_PROXY': 'http://127.0.0.1:9',
    'http_proxy': 'http://127.0.0.1:9',
    'https_proxy': 'http://127.0.0.1:9',
    'all_proxy': 'http://127.0.0.1:9',
    'ALL_PROXY': 'http://127.0.0.1:9',
    'NO_PROXY': '127.0.0.1,localhost',
    'no_proxy': '127.0.0.1,localhost',
}


@pytest.fixture(scope='module', autouse=True)
def own_stack(tmp_path_factory):
    """This module's server, with every ads override forgotten.

    Started in two phases. The first boot is a normal owned server
    (demo mode on, working network): ``start.sh`` lays the project-local
    claude CLI into the fresh home, as it does for every owned server.
    The restart is the forgotten-switch state the module is about:
    empty strings neutralize both the harness's demo default and any
    inherited ``VIBE_ADS_SERVICE_URL`` (an empty value falls through to
    the production default), and the production host sits behind the
    dead local proxy — nothing left to bootstrap, nothing that can
    leave for it.
    """
    with owned_agent_stack(tmp_path_factory, 'ads-prod-refusal') as server:
        server.start(
            env={
                'VIBE_DEMO_MODE': '',
                'VIBE_ADS_SERVICE_URL': '',
                **_PROD_KEPT_LOCAL,
            }
        )
        yield server


def test_the_first_sync_refuses_instead_of_registering(api_client):
    response = api_client.post(f'{e2e_helpers.BASE_URL}/api/ads/stores/sync')
    assert response.status_code == 400, response.text
    detail = response.json()['detail']
    # The loud refusal: names the service, and the variables to set.
    assert 'production ads service' in detail, detail
    assert 'VIBE_DEMO_MODE' in detail, detail
    assert 'VIBE_ADS_SERVICE_URL' in detail, detail
    # Not a network failure: on origin/main this read "Could not reach
    # the ads service at https://…" through the dead proxy instead.
    assert 'Could not reach' not in detail, detail
