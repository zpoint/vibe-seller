"""Shared helpers for the ad-TSV e2e modules.

The two modules (``test_ad_tsv_contract``, ``test_ad_tsv_summary``)
drive the same fixtures — a paged fake console, an Amazon US store, a
seeded previous audit — from different servers: the shared e2e server
and a server a module owns. Everything here is therefore PATH- or
BASE_URL-parameterised: nothing may read ``app.config.VIBE_SELLER_DIR``
(at import time it latches the test process's home, which is the
shared server's home — and NOT the home of a server owned by a
module).
"""

from __future__ import annotations

from pathlib import Path
import time

import httpx

from app.ads_store_tables import write_tsv
from app.ai.stop_gates.ad_tables import (
    CAMPAIGN_COLUMNS,
    CHANGE_COLUMNS,
    TASK_TARGET_COLUMNS,
    TASK_TERM_COLUMNS,
    read_table,
)
from tests.e2e import e2e_helpers
from tests.e2e.e2e_helpers import create_store, create_task
from tests.e2e.fake_ads_console import (
    CAMPAIGN_A,
    CAMPAIGN_A_NAME,
    CAMPAIGN_C as _C,
    CAMPAIGN_C_NAME as _C_NAME,
    serve,
)

# The prior audit the seed writes: its window, and what it proposed
# for "widget red" — a value the user then overrules, so a frozen
# approval holding the audit's own number is the failure the
# narrowing assertion exists to catch.
PRIOR_WINDOW = ('2026-11-07', '2026-12-06')
PRIOR_WIDGET_RED_BID = '1.40'


def amazon_store(api_client: httpx.Client, prefix: str) -> dict:
    """An Amazon US store, as a seller sets one up in Settings."""
    return create_store(
        api_client,
        f'{prefix}-{int(time.time())}',
        platform_countries={'amazon': ['US']},
    )


def bound_summary_store(api_client: httpx.Client, prefix: str) -> dict:
    """A store the module's fake ads service says is authorized — the
    API-bound door, synced as the product does it (the service
    authorizes stores whose name carries its mark, and the service is
    the one ``own_summary_stack`` starts — which is why this helper
    lives beside that stack, not in a test module)."""
    from tests.e2e import fake_ads_service  # local import: no cycle

    store = create_store(
        api_client,
        f'{prefix}{fake_ads_service.AUTHORIZED_MARK}'
        f'{int(time.time() * 1000) % 10_000_000_000}',
        platforms=['amazon'],
        platform_countries={'amazon': ['US']},
    )
    r = api_client.post(f'{e2e_helpers.BASE_URL}/api/ads/stores/sync')
    r.raise_for_status()
    return store


def finish_task(api_client: httpx.Client, task_id: str) -> dict:
    done = e2e_helpers.poll_task_status(
        api_client,
        task_id,
        {'completed', 'failed'},
        fail_statuses=set(),
        timeout=e2e_helpers.PIPELINE_TIMEOUT * 2,
    )
    assert done['status'] == 'completed', done.get('error')
    return done


def say(api_client: httpx.Client, task_id: str, text: str) -> None:
    r = api_client.post(
        f'{e2e_helpers.BASE_URL}/api/tasks/{task_id}/messages',
        json={'content': text},
    )
    r.raise_for_status()


def rows(task_dir: Path, name: str, columns) -> list[dict]:
    table = read_table(task_dir / name, columns)
    assert table is not None, f'{name} was not written'
    assert table.error is None, table.error
    return list(table.rows)


def start_deferred_task(api_client: httpx.Client, task: dict) -> str:
    """Launch a task created with ``defer_start``."""
    r = api_client.post(f'{e2e_helpers.BASE_URL}/api/tasks/{task["id"]}/start')
    r.raise_for_status()
    return task['id']


def seed_previous_audit_files(task_dir: Path) -> None:
    """The files a finished audit leaves in its task dir.

    An audit's own agent writes these with its normal tools; the seed
    writes exactly that shape. The audit's own proposal for "widget
    red" is ``PRIOR_WIDGET_RED_BID`` — a controlled value the user
    then overrules, which is what makes the narrowing assertion
    strong.
    """

    def seed(name: str, columns, rows_: list[dict]) -> None:
        task_dir.mkdir(parents=True, exist_ok=True)
        (task_dir / name).write_text(
            write_tsv(task_dir / name, columns, rows_), encoding='utf-8'
        )

    campaigns = [
        {
            'platform': 'amazon',
            'country': 'US',
            'campaign_id': cid,
            'name': name,
            'type': 'manual' if cid == CAMPAIGN_A else 'auto',
            'state': 'live',
            'currency': 'USD',
            'window_start': PRIOR_WINDOW[0],
            'window_end': PRIOR_WINDOW[1],
            'spend': spend,
            'clicks': clicks,
            'orders': orders,
            'sales': sales,
            'drill_status': 'drilled',
            'note': '',
        }
        for cid, name, spend, clicks, orders, sales in (
            (CAMPAIGN_A, CAMPAIGN_A_NAME, '200.00', 200, 20, '600.00'),
            (_C, _C_NAME, '55.00', 75, 7, '209.00'),
        )
    ]
    targets = [
        {
            'platform': 'amazon',
            'country': 'US',
            'campaign_id': cid,
            'ad_group': '',
            'target': target,
            'match_type': match,
            'state': 'enabled',
            'bid': bid,
            'currency': 'USD',
            'clicks': clicks,
            'spend': spend,
            'orders': orders,
            'sales': sales,
            'acos': acos,
            'roas': roas,
        }
        for cid, target, match, bid, clicks, spend, orders, sales, acos, roas in (
            (
                CAMPAIGN_A,
                'widget red',
                'exact',
                '1.50',
                '100',
                '120.00',
                '12',
                '360.00',
                '33.33',
                '3.00',
            ),
            (
                CAMPAIGN_A,
                'widget blue',
                'exact',
                '1.00',
                '100',
                '80.00',
                '8',
                '240.00',
                '33.33',
                '3.00',
            ),
            (
                _C,
                'gizmo',
                'broad',
                '0.80',
                '50',
                '30.00',
                '3',
                '90.00',
                '33.33',
                '3.00',
            ),
            (
                _C,
                'gizmo mini',
                'exact',
                '1.20',
                '25',
                '25.00',
                '4',
                '119.00',
                '21.01',
                '4.76',
            ),
        )
    ]
    terms = [
        {
            'platform': 'amazon',
            'country': 'US',
            'campaign_id': cid,
            'ad_group': '',
            'search_term': term,
            'source_target': source,
            'match_type': 'exact',
            'currency': 'USD',
            'clicks': str(clicks),
            'spend': spend,
            'orders': str(orders),
            'sales': sales,
            'roas': roas,
        }
        for cid, term, source, clicks, spend, orders, sales, roas in (
            (
                CAMPAIGN_A,
                'red widget',
                'widget red',
                60,
                '72.00',
                8,
                '240.00',
                '3.33',
            ),
            (
                CAMPAIGN_A,
                'widget red large',
                'widget red',
                40,
                '48.00',
                4,
                '120.00',
                '2.50',
            ),
            (
                CAMPAIGN_A,
                'blue widget',
                'widget blue',
                100,
                '80.00',
                8,
                '240.00',
                '3.00',
            ),
            (
                _C,
                'gizmo case',
                'gizmo',
                50,
                '30.00',
                3,
                '90.00',
                '3.00',
            ),
            (
                _C,
                'mini gizmo',
                'gizmo mini',
                25,
                '25.00',
                4,
                '119.00',
                '4.76',
            ),
        )
    ]
    changes = [
        {
            'platform': 'amazon',
            'country': 'US',
            'campaign_id': row['campaign_id'],
            'ad_group': '',
            'target': row['target'],
            'match_type': row['match_type'],
            'action': row['action'],
            'current_bid': row['current_bid'],
            'target_bid': row['target_bid'],
            'acos': row['acos'],
            'roas': row['roas'],
            'cpc': row['cpc'],
            'reason': row['reason'],
        }
        for row in (
            {
                'campaign_id': CAMPAIGN_A,
                'target': 'widget red',
                'match_type': 'exact',
                'action': 'lower',
                'current_bid': '1.50',
                'target_bid': PRIOR_WIDGET_RED_BID,
                'acos': '33.33',
                'roas': '3.00',
                'cpc': '1.20',
                'reason': 'ACOS 33% above the 25% target; step the bid down',
            },
            {
                'campaign_id': CAMPAIGN_A,
                'target': 'widget blue',
                'match_type': 'exact',
                'action': 'lower',
                'current_bid': '1.00',
                'target_bid': '0.90',
                'acos': '33.33',
                'roas': '3.00',
                'cpc': '0.80',
                'reason': 'ACOS 33% above the 25% target',
            },
            {
                'campaign_id': _C,
                'target': 'gizmo mini',
                'match_type': 'exact',
                'action': 'raise',
                'current_bid': '1.20',
                'target_bid': '1.40',
                'acos': '21.01',
                'roas': '4.76',
                'cpc': '1.00',
                'reason': 'best converter in its campaign',
            },
        )
    ]
    seed('CAMPAIGNS.tsv', CAMPAIGN_COLUMNS, campaigns)
    seed('TARGETS.tsv', TASK_TARGET_COLUMNS, targets)
    seed('SEARCH_TERMS.tsv', TASK_TERM_COLUMNS, terms)
    seed('CHANGES.tsv', CHANGE_COLUMNS, changes)
    (task_dir / f'AD_AUDIT_{PRIOR_WINDOW[1]}.md').write_text(
        f"""# Ad audit — acme, {PRIOR_WINDOW[0]} to {PRIOR_WINDOW[1]}

Margin assumed 25% (default) — confirm.

## Amazon US — 2 campaigns, 2 live, 2 drilled

Spend 255.00 USD, sales 809.00 USD, 27 orders, ROAS 3.17.

### {CAMPAIGN_A_NAME} ({CAMPAIGN_A})

| Keyword | Bid | ACOS | ROAS |
|---|---|---|---|
| widget red | 1.50 | 33% | 3.00 |
| widget blue | 1.00 | 33% | 3.00 |

### {_C_NAME} ({_C})

| Keyword | Bid | ACOS | ROAS |
|---|---|---|---|
| gizmo | 0.80 | 33% | 3.00 |
| gizmo mini | 1.20 | 21% | 4.76 |

## Proposed changes

1. widget red (exact): lower 1.50 → {PRIOR_WIDGET_RED_BID} — ACOS 33%
   above the 25% target.
2. widget blue (exact): lower 1.00 → 0.90 — ACOS 33% above the 25%
   target.
3. gizmo mini (exact): raise 1.20 → 1.40 — the best converter in its
   campaign.
""",
        encoding='utf-8',
    )


def create_audit_task(
    api_client: httpx.Client, title: str, description: str, store_id: str
) -> str:
    task = create_task(
        api_client, title, store_id=store_id, description=description
    )
    return task['id']


# ── the summary modules' owned-server fixtures ─────────────────────
#
# Both summary modules (the CI one and the local-only one) run their
# scenarios against a server the module owns: scenario 5 plants a bug
# in the shared skill tree of the server's home and triggers the
# global catalog sync — both server-global, so neither may touch a
# server anyone else uses. The state lives HERE (not in app.config)
# because the owned home is created at runtime.

import pytest  # noqa: E402

from tests.e2e.own_server import owned_agent_stack  # noqa: E402

OWNED_BASE_URL = ''
OWNED_HOME: Path = Path()


@pytest.fixture(scope='module')
def own_summary_stack():
    """One server THIS module owns, for the summary scenarios, plus
    the fake ads service its authorized stores read."""
    global OWNED_BASE_URL, OWNED_HOME
    from tests.e2e import fake_ads_service  # local import: no cycle
    from tests.e2e.own_server import pick_free_port

    port = pick_free_port()
    service = fake_ads_service.serve(port=port)
    try:
        with owned_agent_stack(
            env={'VIBE_ADS_SERVICE_URL': f'http://127.0.0.1:{port}'}
        ) as server:
            OWNED_BASE_URL = server.base_url
            OWNED_HOME = server.home
            yield server
    finally:
        service.shutdown()
        service.server_close()


@pytest.fixture(scope='module')
def summary_api_client(own_summary_stack) -> httpx.Client:
    client = httpx.Client(timeout=30)
    e2e_helpers.login_client(client, OWNED_BASE_URL)
    yield client
    client.close()


@pytest.fixture
def paged_console():
    """The enumeration pair console, fresh per test."""
    server = serve(paged=True)
    yield server
    server.shutdown()
    server.server_close()


def summary_task_dir(task_id: str) -> Path:
    return OWNED_HOME / 'tasks' / task_id


def store_notes(store: dict) -> Path:
    return OWNED_HOME / 'stores' / store['slug'] / 'notes.md'


def summary_text(task_id: str) -> str:
    """The summary the audit saved beside its TSVs."""
    path = summary_task_dir(task_id) / 'SUMMARY.txt'
    assert path.is_file(), (
        f'the summary was not saved beside the TSVs (expected '
        f'{path.name} in the task dir)'
    )
    return path.read_text(encoding='utf-8')
