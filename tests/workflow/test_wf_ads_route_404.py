"""A missing route is not a missing entity.

The service answers 404 for both, and the agent is told "no such path" —
and only the first is counted against the task. Counting the second is
what closed a route that works and pushed the agent off it.
"""

from __future__ import annotations

import json

import pytest

from app import ads_client, ads_path_guard, ads_served, ads_skill
from app.config import VIBE_SELLER_DIR

pytestmark = pytest.mark.workflow


class _Service:
    """The service at the HTTP layer, answering with one canned body."""

    def __init__(self):
        self.status = 404
        self.body = json.dumps({'detail': 'Not Found'})
        self.requests: list[str] = []

    def answer(self, status: int, body) -> None:
        self.status = status
        self.body = body if isinstance(body, str) else json.dumps(body)

    def client(self, *args, **kwargs):
        service = self

        class Response:
            def __init__(self):
                self.status_code = service.status
                self.content = service.body.encode()
                self.text = service.body
                self.headers: dict = {}

            def json(self):
                return json.loads(self.content)

        class Client:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def request(self, method, url, **kwargs):
                service.requests.append(url)
                return Response()

        return Client()


@pytest.fixture
def service(monkeypatch):
    """A service that answers 404, with the body each test chooses."""

    async def fake_credentials(_session):
        return 'https://ads.example', 'vas_secret'

    fake = _Service()
    monkeypatch.setattr(ads_client, '_credentials', fake_credentials)
    monkeypatch.setattr(ads_client.httpx, 'AsyncClient', fake.client)
    return fake


@pytest.fixture
async def authorized_store(async_db_session, test_store):
    """A store the service knows, so the call gets that far: a service
    that names the store a task acts for (``acting_store``)."""
    test_store.ads_store_keys = json.dumps({'SA': 'sk_sa'})
    test_store.ads_authorized = True
    await ads_served.record_installation(
        async_db_session, {'acting_store': True}
    )
    await async_db_session.commit()
    return test_store


async def _call(client, task_id, path):
    return await client.post(
        '/api/ads/call', json={'path': path, 'task_id': task_id}
    )


class TestWhatTheAgentIsTold:
    async def test_the_body_tells_a_missing_route_from_a_missing_entity(
        self, authenticated_client, test_task, service, authorized_store
    ):
        """Same status, same call — the body decides what the agent hears.

        A route the service does not have is the agent's own guess, and
        it is told so. A route that has nothing to say — the store is
        not there — is the service's own answer, and it passes through
        as it is.
        """
        service.answer(404, {'detail': 'Not Found'})
        route = await _call(authenticated_client, test_task.id, '/facts/rollup')
        assert route.status_code == 400
        assert 'do not guess' in route.json()['detail']

        service.answer(404, {'detail': "No store 'sk_x'."})
        entity = await _call(
            authenticated_client, test_task.id, '/facts/rollup'
        )
        assert entity.status_code == 400
        detail = entity.json()['detail']
        assert "No store 'sk_x'." in detail
        assert 'do not guess' not in detail

    async def test_the_body_that_names_the_route_is_a_missing_route(
        self, authenticated_client, test_task, service, authorized_store
    ):
        """The service's newer unrouted-404 names the missing route and
        points at its own list of them. The pointer reaches the agent
        in the error text, and the guess still counts — the body was
        matched only by the FastAPI spelling before, so these stopped
        counting against the task."""
        service.answer(
            404,
            {
                'detail': (
                    'No route GET /facts/trend. The full list of routes '
                    'and how to call them: GET /routes.'
                )
            },
        )
        response = await _call(
            authenticated_client, test_task.id, '/facts/trend'
        )
        assert response.status_code == 400
        detail = response.json()['detail']
        assert 'No route GET /facts/trend.' in detail
        assert 'GET /routes' in detail
        assert 'do not guess' in detail

    async def test_the_named_route_body_counts_against_the_task(
        self, authenticated_client, test_task, service, authorized_store
    ):
        service.answer(
            404,
            {
                'detail': (
                    'No route GET /x. The full list of routes and how '
                    'to call them: GET /routes.'
                )
            },
        )
        for n in range(ads_path_guard.MAX_UNKNOWN):
            response = await _call(
                authenticated_client, test_task.id, f'/guess/{n}'
            )
            assert 'do not guess' in response.json()['detail']
        blocked = await _call(authenticated_client, test_task.id, '/guess/more')
        assert blocked.status_code == 400
        assert 'Blocked' in blocked.json()['detail']

    async def test_a_400_names_this_installs_ads_skill_correction_file(
        self, authenticated_client, test_task, service, authorized_store
    ):
        """A refused call can mean the shipped skill describes it
        wrongly: the 400 names the install's correction file when the
        ads skill and its correction are present, and stays the
        service's own text when they are not."""
        service.answer(
            400, {'detail': "kind 'product' is not asin, category or brand."}
        )
        plain = await _call(authenticated_client, test_task.id, '/facts/rollup')
        assert plain.status_code == 400, plain.text
        detail = plain.json()['detail']
        assert "kind 'product' is not asin" in detail
        assert 'correction file' not in detail

        skill = VIBE_SELLER_DIR / '.claude' / 'skills' / 'amazon-ads-api'
        skill.mkdir(parents=True, exist_ok=True)
        correction = (
            VIBE_SELLER_DIR / 'knowledge' / 'skills' / 'amazon-ads-api.md'
        )
        correction.parent.mkdir(parents=True, exist_ok=True)
        correction.write_text('# Correction\n', encoding='utf-8')

        pointed = await _call(
            authenticated_client, test_task.id, '/facts/rollup'
        )
        assert pointed.status_code == 400, pointed.text
        detail = pointed.json()['detail']
        assert "kind 'product' is not asin" in detail
        assert 'knowledge/skills/amazon-ads-api.md' in detail
        assert 'correction file' in detail


class TestWhatCountsAgainstTheTask:
    async def test_only_missing_routes_count_against_the_task(
        self, authenticated_client, test_task, service, authorized_store
    ):
        """Three entities the service does not have are not three guesses.

        They leave the service open, and the routes that work stay open
        with it. Three missing routes do close it — that is the case the
        guard was written for.
        """
        service.answer(404, {'detail': "No store 'sk_x'."})
        for n in range(ads_path_guard.MAX_UNKNOWN):
            response = await _call(
                authenticated_client, test_task.id, f'/facts/{n}'
            )
            assert 'Blocked' not in response.json()['detail']

        fourth = await _call(
            authenticated_client, test_task.id, '/facts/rollup'
        )
        assert fourth.status_code == 400
        assert 'Blocked' not in fourth.json()['detail']
        assert len(service.requests) == ads_path_guard.MAX_UNKNOWN + 1

        service.answer(404, {'detail': 'Not Found'})
        for n in range(ads_path_guard.MAX_UNKNOWN):
            response = await _call(
                authenticated_client, test_task.id, f'/guess/{n}'
            )
            assert 'do not guess' in response.json()['detail']

        blocked = await _call(authenticated_client, test_task.id, '/guess/more')
        assert blocked.status_code == 400
        assert 'Blocked' in blocked.json()['detail']
        assert len(service.requests) == 2 * ads_path_guard.MAX_UNKNOWN + 1


class TestTheCapNeverClosesADocumentedDoor:
    """The skill bundle the service ships IS its declared path list.

    A documented path the task has not called yet is not a guess; the
    budget refused one anyway once three other paths had 404'd, which
    punished the documented procedure for earlier probing.
    """

    async def test_documented_path_passes_after_the_cap(
        self,
        authenticated_client,
        test_task,
        service,
        authorized_store,
        tmp_path,
        monkeypatch,
    ):
        bundle = tmp_path / 'skill'
        bundle.mkdir()
        (bundle / 'SKILL.md').write_text(
            'Reads: `GET /facts/rollup` totals per campaign.\n',
            encoding='utf-8',
        )
        monkeypatch.setattr(ads_skill, 'skill_dir', lambda: bundle)

        service.answer(404, {'detail': 'Not Found'})
        for n in range(ads_path_guard.MAX_UNKNOWN):
            await _call(authenticated_client, test_task.id, f'/guess/{n}')
        blocked = await _call(authenticated_client, test_task.id, '/guess/x')
        assert 'Blocked' in blocked.json()['detail']

        service.answer(200, {'rows': []})
        documented = await _call(
            authenticated_client, test_task.id, '/facts/rollup'
        )
        assert documented.status_code == 200
        assert 'Blocked' not in (documented.json().get('detail') or '')
        assert service.requests.count('https://ads.example/facts/rollup') == 1
