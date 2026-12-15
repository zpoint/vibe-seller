"""The fake ads service answers what its e2e asserts it answers.

``test_ads_api_first_routing`` e1 sends a real agent for the
placements report and asserts the reply carries figures the helpers
name as plain strings. A drift between the two — the route refusing
what the skill teaches, or a fixture edit changing a figure without
its helper — surfaces there only as a full provider run failing
honestly. Pinned here, both are seconds-long failures.
"""

import httpx

from tests.e2e import ads_api_first_helpers as h, fake_ads_service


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
