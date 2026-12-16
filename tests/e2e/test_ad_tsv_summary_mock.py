"""E2E against the mock CLI — the nightly tidy's correction bookkeeping.

What a recorded correction owes the NEXT global tidy is server
mechanism, not agent judgment:

- a completed global run records where every correction's shipped
  target stands (``data/correction-targets.json`` —
  ``corrections.record_checked``, wired after the run in
  ``task_runner_auto``), so an upgrade that changes a skill on the
  point a correction covers is noticed;
- a target that changed since names its correction for re-checking
  (``corrections.changed_targets`` — the input the global tidy's
  prompt and the fanout's staleness check read).

The mock CLI plays the tidy: the run completes, and the assertions
read what the server did around it. The judgment half — a tidy that
keeps a correction whose bug still holds and drops an orphan — stays
on real agents in the knowledge modules' tidy e2e
(``test_knowledge_cleanup_e2e.py``, ``test_knowledge_promotion_e2e.py``).

This replaced the catalog-sync tail ``test_ad_tsv_summary_local.py``
once paid for (~10 min of real tidy agents) to learn the same
bookkeeping had happened.

**This module owns its server**: the catalog sync is ONE system
schedule whose fanout rebuilds the catalog of EVERY store on the
server.
"""

import json
import os

import httpx
import pytest

from app.workspace import corrections
from tests.e2e.e2e_helpers import create_store, login_client
from tests.e2e.own_server import owned_agent_stack
from tests.e2e.test_catalog_sync import trigger_catalog_sync

MOCK_CLI = os.environ.get('MOCK_CLI', '')
if not MOCK_CLI:
    pytest.skip(
        'MOCK_CLI not set — the correction bookkeeping mock e2e needs '
        'the mock CLI',
        allow_module_level=True,
    )

pytestmark = [pytest.mark.e2e]

CORRECTION_REL = 'knowledge/skills/amazon-ads.md'


@pytest.fixture(scope='module')
def own_stack():
    with owned_agent_stack(
        env={
            'MOCK_CLI': MOCK_CLI,
            # What the scripted tidy answers; nothing here reads it.
            'MOCK_CLI_SCENARIO': '{"result": "Tidied."}',
        },
    ) as server:
        yield server


@pytest.fixture
def api(own_stack):
    client = httpx.Client(timeout=30)
    login_client(client, own_stack.base_url)
    yield client
    client.close()


def test_a_completed_global_tidy_records_where_corrections_stand(
    own_stack, api
):
    home = own_stack.home
    # The shipped amazon-ads skill is installed on this home — the
    # correction below names a real target.
    assert CORRECTION_REL in corrections.targets(home), (
        'the owned home ships no amazon-ads skill for a correction to name'
    )
    # A correction a task agent recorded against a shipped skill (the
    # write path is the real agents' to exercise —
    # test_ad_tsv_summary_local.py scenario 5).
    correction = home / CORRECTION_REL
    correction.parent.mkdir(parents=True, exist_ok=True)
    correction.write_text(
        '# Correction — amazon-ads\n\n'
        'ads_tsv.py summary: the per-row ACOS crashed on a bad name; '
        'fixed in the task copy.\n',
        encoding='utf-8',
    )
    store = create_store(api, f'e2e-adsum-mock-{os.getpid()}')

    relevant, _others = trigger_catalog_sync(
        api, {store['id']}, own_stack.base_url
    )
    assert relevant, 'the catalog sync fired no tasks'
    for t in relevant:
        assert t['status'] == 'completed', (t['title'], t.get('error'))

    # The completed global run recorded where the correction's target
    # stands — the fingerprint the next change is compared against.
    seen = json.loads(
        (home / 'data' / 'correction-targets.json').read_text(encoding='utf-8')
    )
    assert CORRECTION_REL in seen, sorted(seen)
    # Nothing changed since: no correction is owed a re-check.
    assert corrections.changed_targets(home) == []

    # A change to the shipped skill the correction covers is exactly
    # what owes the re-check — the input the next global tidy's prompt
    # and the fanout's staleness read.
    shipped = home / '.claude' / 'skills' / 'amazon-ads' / 'SKILL.md'
    shipped.write_text(
        shipped.read_text(encoding='utf-8') + '\n<!-- vendor refresh -->\n',
        encoding='utf-8',
    )
    assert corrections.changed_targets(home) == [CORRECTION_REL]
