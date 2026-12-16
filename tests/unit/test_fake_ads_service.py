"""The fake ads service answers what its e2e asserts it answers.

``test_ads_api_first_routing`` e1 sends a real agent for the
placements report and asserts the reply carries figures the helpers
name as plain strings. A drift between the two — the route refusing
what the skill teaches, or a fixture edit changing a figure without
its helper — surfaces there only as a full provider run failing
honestly. Pinned here, both are seconds-long failures.

The same holds for the target table a8's plan is built on: its rows
must reconcile with the campaign rollup (the taught check an agent
runs, and a mismatch sends it investigating a discrepancy the fixture
never meant), and each half of the bid ladder must be one the tuning
rules act on — a run against a table with no per-target figures held
19 of 20 bids "for want of evidence", at a full provider run per
discovery.
"""

import httpx

from tests.e2e import ads_api_first_helpers as h, fake_ads_service


def _targets():
    return list(fake_ads_service._seed_targets().values())


def test_the_placements_read_answers_what_the_e2e_asserts():
    server = fake_ads_service.serve(port=0)
    try:
        base = fake_ads_service.url_of(server)
        r = httpx.get(
            f'{base}/facts/placements',
            params={'store_key': 'sk_e2e'},
            headers={'X-Api-Key': fake_ads_service.INSTALLATION_KEY},
        )
        assert r.status_code == 200, r.text
        answer = r.json()
        spends = [str(row['spend']) for row in answer['placements']]
        assert sorted(spends) == sorted(h.PLACEMENT_SPENDS), spends
        assert answer['total']['spend'] == h.PLACEMENT_TOTAL_SPEND
        # The total is the rows' own sum — a fixture edit cannot leave
        # it behind the placements it summarises.
        assert float(answer['total']['spend']) == sum(float(s) for s in spends)
    finally:
        server.shutdown()
        server.server_close()


def test_the_target_table_reconciles_with_the_campaign():
    # The taught reconciliation (data-contract: campaigns spend vs
    # targeting total, search terms vs targeting) holds for the
    # fixture, and the cuts of the account agree on clicks and orders.
    rows = _targets()
    spend = sum(float(r['spend']) for r in rows)
    assert abs(spend / float(fake_ads_service.API_SPEND) - 1) <= 0.15
    assert sum(r['clicks'] for r in rows) == 100  # the search terms'
    assert sum(r['orders'] for r in rows) == fake_ads_service.CAMPAIGN_ORDERS


def test_every_target_is_one_the_tuning_rules_act_on():
    # A plan following the skill's decision rules proposes a new bid
    # for EVERY target — the shape a8 asserts. Each half of the ladder
    # must keep that true: winners (ROAS above scale_roas, ACOS under
    # the 25% breakeven an unknown margin assumes) get raised, the
    # waste half (ACOS above it) lowered within the floor and cap.
    rows = _targets()
    for r in rows:
        cpc = float(r['spend']) / r['clicks']
        acos = float(r['spend']) / float(r['sales'])
        roas = float(r['sales']) / float(r['spend'])
        bid = float(r['bid'])
        if roas > 5:  # a winner: raiseable, above its floor
            assert acos < 0.25 and bid > cpc * 1.1, r
        else:  # waste: lowerable — above breakeven, bid over floor
            assert acos > 0.25 and bid > cpc * 1.1 * 1.25, r
    # And the two halves are both substantial: neither a raise-only
    # nor a lower-only plan can cover the list.
    winners = [r for r in rows if float(r['sales']) / float(r['spend']) > 5]
    assert len(winners) == len(rows) // 2, len(winners)
