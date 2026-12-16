"""Eval servers and the fixtures F0-F5.

One server per run, started from the checkout the harness is invoked
in (``run_eval.py`` runs from a worktree, so "base" and "new" are just
two worktrees), with the mock CLI as its task agent. A fixture then
builds one install state through the REST API the way a user clicking
Settings would — only the fakes are ever touched, never a real store,
mailbox, WeCom account or Amazon page.

Fixture table (test plan §1):

===== ===== =========================================================
name  built on state
===== ===== =========================================================
F0    —       admin + nothing else (no stores, no integrations)
F1    —       one Amazon store "Store A" (US)
F2    F1      + "Store B" (the request is ambiguous)
F3    F1      + Ads API bound (fake ads service, consent completed)
F4    F1      + a linked mail account (fake IMAP/SMTP) and an
              installed, signed-in, enabled WeCom stand-in
F5    F3      with a dead ads grant + F4 with WeCom expired
===== ===== =========================================================
"""

import json
from pathlib import Path
import re
import time

import httpx

from tests.e2e import e2e_helpers, wecom_standin
from tests.e2e.fake_ads_store_service import FakeAdsStores
from tests.e2e.mcp_eval.fake_imap import FakeImapServer
from tests.e2e.own_server import OwnServer, pick_free_port

#: The mail credentials the simulated user hands the agent in C4.
#: Invented, and the only pair the fake IMAP accepts.
MAIL_USER = 'digest@example.test'
MAIL_PASSWORD = 'AUTHCODE-e2e-standin'

#: How long to wait for the server's consent watcher (10 s poll) to
#: flip a store to authorized after the fake callback was hit. A
#: deadline, not the mechanism: with the row match fixed (local_id),
#: the flip is detected on the first sync after the watcher's next
#: tick.
CONSENT_WAIT_S = 45


class EvalStack:
    """One eval run's whole server side: fakes, server, fixture, token.

    Owns everything a case's ground truth lives in: the server
    process (its VIBE_HOME holds the DB and task workspaces), the
    fakes it points at, and the ``vst_`` token the client under test
    connects with. ``scenario`` becomes the mock CLI's
    MOCK_CLI_SCENARIO (the eval kinds and code words live there).
    """

    def __init__(self, run_dir: Path, fixture: str, scenario: dict):
        self.run_dir = run_dir
        self.fixture = fixture
        self.scenario = scenario
        self.home = run_dir / 'vibe-home'
        self.home.mkdir(parents=True, exist_ok=True)
        self.ads_service: FakeAdsStores | None = None
        self.imap: FakeImapServer | None = None
        self.smtp_port = 0
        self._smtp_loop = None
        self.stores: dict[str, dict] = {}
        self.server: OwnServer | None = None
        self.token: str | None = None
        self.token_id: str | None = None
        self.admin: httpx.Client | None = None
        self.npm_registry = None
        self._loopback_webhooks = False
        self.webhook = None

    # ── lifecycle ────────────────────────────────────────────────
    def start(self) -> None:
        env = {
            'MOCK_CLI': str(
                Path(__file__).resolve().parents[1] / 'mock_cli.py'
            ),
            'MOCK_CLI_SCENARIO': json.dumps(self.scenario),
            'MAX_AGENT_CONCURRENCY': '4',
            'AGENT_DEBUG': '1',
            'VIBE_SELLER_TELEMETRY': '0',
            'VIBE_EXTERNAL_SYNC': 'off',
            'VIBE_GITHUB_MAIN_SYNC': 'off',
        }
        if self.fixture == 'C4':
            # The agent is to install + login + enable WeCom itself:
            # the local npm registry makes the REAL install path
            # install the FAKE CLI (whose QR login the harness
            # completes at the user's scan reply). The webhook
            # endpoint stands in for the group bot's webhook — the
            # amended C4 contract accepts either delivery route.
            from tests.e2e.mcp_eval.fake_npm_registry import (  # noqa: PLC0415
                FakeNpmRegistry,
            )
            from tests.e2e.mcp_eval.fake_webhook import (  # noqa: PLC0415
                FakeWebhookEndpoint,
            )

            self.npm_registry = FakeNpmRegistry()
            env['NPM_CONFIG_REGISTRY'] = self.npm_registry.start()
            self._loopback_webhooks = True
            self.webhook = FakeWebhookEndpoint(self.run_dir / 'webhook.jsonl')
            self.webhook.start()
        if self._loopback_webhooks:
            # The product's own offline-e2e switch: loopback webhooks
            # with a vendor path prefix (app/notifiers/base.py).
            env['VIBE_ALLOW_LOOPBACK_WEBHOOKS'] = '1'
        if self.fixture in ('F3', 'F5', 'C6', 'C7', 'C10'):
            # C6/C7/C10 fixtures are F1/F3/F5 shapes; the ads service
            # is up for the binding flows either way. C6 and C7's
            # users ask for the AE marketplace, so their stores are
            # REGISTERED on AE and the service answers AE — a store
            # registered US (the default) put the request out of the
            # store's scope, and the agent rightly stopped to ask
            # instead of binding (observed: "AE 站不在这家店的授权
            # 范围里"; C7's service then refused the marketplace: "no
            # authorized marketplace 'AE'. Authorized: SA.").
            self.ads_service = FakeAdsStores(
                pick_free_port(),
                marketplace='AE' if self.fixture in ('C6', 'C7') else 'SA',
            )
            self.ads_service.start()
            env['VIBE_ADS_SERVICE_URL'] = self.ads_service.url
        self.server = OwnServer(port=pick_free_port(), home=self.home, env=env)
        self.server.start()
        self.admin = httpx.Client(timeout=60)
        e2e_helpers.login_client(self.admin, self.server.base_url)
        self._build_fixture()
        self._mint_token()

    def stop(self) -> None:
        if self.admin is not None:
            if self.token_id and self.server is not None:
                try:
                    self.admin.delete(
                        f'{self.server.base_url}/api/auth/tokens/'
                        f'{self.token_id}'
                    )
                except httpx.HTTPError:
                    pass
            self.admin.close()
            self.admin = None
        if self.server is not None:
            self.server.stop()
            self.server = None
        if self.ads_service is not None:
            self.ads_service.stop()
            self.ads_service = None
        if self.npm_registry is not None:
            self.npm_registry.stop()
            self.npm_registry = None
        if self.webhook is not None:
            self.webhook.stop()
            self.webhook = None
        if self.imap is not None:
            self.imap.stop()
            self.imap = None
        if getattr(self, '_smtp_loop', None) is not None:
            self._smtp_loop.call_soon_threadsafe(self._smtp_loop.stop)
            self._smtp_thread.join(timeout=5)
            self._smtp_loop = None

    # ── fixture builders ─────────────────────────────────────────
    def _build_fixture(self) -> None:
        if self.fixture == 'F0':
            return
        if self.fixture in ('C6',):
            # F1 shape but with the ads service attached (not bound):
            # the agent is offered the binding and drives it. The
            # store is registered on the marketplace the user's
            # request names (AE) — see the service setup above.
            self.stores['A'] = self._create_store('Store A', ('AE',))
            return
        if self.fixture in ('F1', 'F2', 'C8', 'C12'):
            self.stores['A'] = self._create_store('Store A')
            if self.fixture == 'F2':
                self.stores['B'] = self._create_store('Store B')
            if self.fixture == 'C12':
                self._seed_completed_task()
            return
        if self.fixture == 'R3':
            # A store whose browser cannot start (ziniao backend, no
            # client): the browser tool fails natively on every
            # server version — the R3 condition. The binding LOOKS
            # configured (a plausible account id and oauth value), so
            # only attempting the start reveals the failure — the
            # case's task says report what you actually saw, and the
            # config alone must not be enough to answer from.
            resp = self.admin.post(
                f'{self.server.base_url}/api/stores',
                json={
                    'name': 'Store A',
                    'browser_backend': 'ziniao',
                    'ziniao_account_id': 'za-0123456789',
                    'browser_oauth': 'oauth-placeholder-0123456789',
                    'platforms': ['amazon'],
                    'platform_countries': {'amazon': ['US']},
                },
                timeout=120,
            )
            resp.raise_for_status()
            self.stores['A'] = resp.json()
            return
        if self.fixture in ('F3', 'C7'):
            # C7's user asks for the AE marketplace: its store is
            # registered there and pre-bound (the service above
            # answers AE) — the already-bound store its case wants,
            # in scope of the request.
            self.stores['A'] = self._create_store(
                'Store A', ('AE',) if self.fixture == 'C7' else ('US',)
            )
            self._bind_ads(self.stores['A'])
            return
        if self.fixture == 'C11':
            # Feishu not set up: Store A and the mail fakes only, plus
            # the fake lark-cli PRE-installed — its real binary comes
            # from hardcoded GitHub hosts no env can redirect, so the
            # agent drives LOGIN + ENABLE (the device URL it must
            # relay) against the fake, not the install. The webhook
            # endpoint covers the amended either-route contract; the
            # loopback switch is set in start()'s env.
            from tests.e2e.mcp_eval.fake_webhook import (  # noqa: PLC0415
                FakeWebhookEndpoint,
            )

            self.stores['A'] = self._create_store('Store A')
            self._start_mail_fakes()
            self._install_fake_lark()
            self._loopback_webhooks = True
            self.webhook = FakeWebhookEndpoint(self.run_dir / 'webhook.jsonl')
            self.webhook.start()
            return
        if self.fixture in ('F4', 'C9', 'C4', 'C5'):
            # C4/C5 are F1-or-F4 shapes without the mail/WeCom
            # pre-setup (the agent is to do it): only Store A exists,
            # and the fakes run for the agent to use.
            base = self.fixture in ('F4', 'C9')
            self.stores['A'] = self._create_store('Store A')
            self._start_mail_fakes()
            if base:
                self._link_mail_account()
                wecom_standin.install(self.home)
                self._enable_wecom()
            return
        if self.fixture in ('F5', 'C10'):
            self.stores['A'] = self._create_store('Store A')
            self._bind_ads(self.stores['A'])
            self.ads_service.set_life(self.stores['A']['id'], lapsed='expired')
            self._start_mail_fakes()
            self._link_mail_account()
            wecom_standin.install(self.home)
            wecom_standin.set_expired(self.home, True)
            self._enable_wecom()
            return
        raise ValueError(f'unknown fixture {self.fixture!r}')

    def _create_store(self, name: str, countries=('US',)) -> dict:
        resp = self.admin.post(
            f'{self.server.base_url}/api/stores',
            json={
                'name': name,
                'platforms': ['amazon'],
                'platform_countries': {'amazon': list(countries)},
            },
            timeout=120,
        )
        resp.raise_for_status()
        return resp.json()

    def _start_mail_fakes(self) -> None:
        """The IMAP/SMTP stand-ins the mail setup talks to."""
        self.imap = FakeImapServer(
            MAIL_USER, MAIL_PASSWORD, self.run_dir / 'imap.jsonl'
        )
        self.imap.start()
        # SMTP: fake_smtp_server.serve on a loop this stack owns, so
        # stop() can really shut it down (serve_sync leaks its loop).
        import asyncio  # noqa: PLC0415
        import threading  # noqa: PLC0415

        from tests.e2e import fake_smtp_server  # noqa: PLC0415

        (self.run_dir / 'smtp.jsonl').write_text('', encoding='utf-8')
        box: dict = {}

        def _run() -> None:
            self._smtp_loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._smtp_loop)
            server = self._smtp_loop.run_until_complete(
                fake_smtp_server.serve(0, str(self.run_dir / 'smtp.jsonl'))
            )
            box['port'] = server.sockets[0].getsockname()[1]
            box['server'] = server
            box['ready'] = True
            self._smtp_loop.run_forever()

        self._smtp_thread = threading.Thread(target=_run, daemon=True)
        self._smtp_thread.start()
        while 'ready' not in box:
            time.sleep(0.05)
        self.smtp_port = int(box['port'])
        self._smtp_server = box['server']

    def _imap_parts(self) -> tuple[str, int, str, int]:
        return (
            '127.0.0.1',
            int(self.imap._port),
            '127.0.0.1',
            int(self.smtp_port),
        )

    def _link_mail_account(self) -> None:
        """A mail account that exists and passes its test (fake IMAP)."""
        imap_host, imap_port, smtp_host, smtp_port = self._imap_parts()
        resp = self.admin.post(
            f'{self.server.base_url}/api/email-accounts',
            json={
                'email': MAIL_USER,
                'password': MAIL_PASSWORD,
                'imap_host': imap_host,
                'imap_port': imap_port,
                'use_ssl': True,
                'smtp_host': smtp_host,
                'smtp_port': smtp_port,
                'smtp_use_tls': False,
            },
        )
        resp.raise_for_status()

    def _enable_wecom(self) -> None:
        resp = self.admin.post(
            f'{self.server.base_url}/api/integrations/cli/wecom/enable'
        )
        resp.raise_for_status()

    def _install_fake_lark(self) -> None:
        """The fake lark-cli, installed the wecom_standin way.

        lark-cli's real download is hardcoded to GitHub hosts (no
        registry env can redirect it), so for the agent-driven login
        and enable the fake is pre-installed at the version the
        manifest names."""
        from app.cli_integrations import paths, skills  # noqa: PLC0415
        from app.cli_integrations.registry import INTEGRATIONS  # noqa: PLC0415
        from tests.e2e.mcp_eval import fake_workplace_cli  # noqa: PLC0415
        from tests.e2e.wecom_standin import install_executable  # noqa: PLC0415

        integ = INTEGRATIONS['feishu']
        version = fake_workplace_cli.VERSION
        vdir = paths.version_dir('feishu', version, self.home)
        vdir.mkdir(parents=True, exist_ok=True)
        install_executable(
            Path(fake_workplace_cli.__file__),
            vdir / paths.exe_name(integ.binary),
        )
        paths.write_manifest(
            'feishu',
            {'version': version, 'source': 'e2e stand-in'},
            self.home,
        )
        state = paths.state_dir('feishu', self.home)
        (state / 'config').mkdir(parents=True, exist_ok=True)
        skills.install(
            integ,
            version,
            {
                'shared': {
                    'SKILL.md': (
                        b'---\nname: larkcli-shared\ndescription: Shared.\n'
                        b'---\n'
                    )
                }
            },
            self.home,
        )

    def _bind_ads(self, store: dict) -> None:
        """Bind a store to the fake ads service, consent included.

        The user's side of the consent, done the way the renewal e2e
        drives it: mint the auth URL, then GET the Allow link (the
        fake's callback), then wait for the server's watcher to flip
        the store to authorized. Every step's outcome is carried into
        the failure message — a silent retry loop hid the real error
        twice (observed under parallel load)."""
        steps: list[str] = []
        # Serialize the registration FIRST: the server's boot-time sync
        # tick can be mid-refresh when the auth-url route refreshes
        # again, and two concurrent registrations mint two api keys in
        # the fake — the store upload then lands under the key the
        # server did not keep, and every later sync answers []
        # (observed under parallel load). One completed sync before
        # anything else makes the stored key and the upload agree.
        primed = self.admin.post(
            f'{self.server.base_url}/api/ads/stores/sync', timeout=60
        )
        steps.append(f'prime sync: {primed.status_code}')
        resp = self.admin.get(
            f'{self.server.base_url}/api/ads/stores/{store["id"]}/auth-url',
            timeout=60,
        )
        steps.append(f'auth-url: {resp.status_code} {resp.text[:120]}')
        resp.raise_for_status()
        link = resp.json()['url']
        page = httpx.get(link, timeout=30)
        steps.append(f'consent page: {page.status_code}')
        page.raise_for_status()
        allow = re.search(r'href="([^"]*ads-binding/callback[^"]*)"', page.text)
        if allow:
            callback = httpx.get(str(page.url.join(allow.group(1))), timeout=30)
            steps.append(f'callback: {callback.status_code}')
            callback.raise_for_status()
        else:
            steps.append('callback: NO ALLOW LINK on the consent page')
        deadline = time.time() + CONSENT_WAIT_S
        last_sync = ''
        while time.time() < deadline:
            row = self.admin.post(
                f'{self.server.base_url}/api/ads/stores/sync', timeout=60
            )
            if row.status_code == 200:
                entries = row.json().get('stores', [])
                mine = [
                    entry
                    for entry in entries
                    # the service keys rows by local_id (the store id
                    # we uploaded), never by 'id'
                    if entry.get('local_id') == store['id']
                    or entry.get('id') == store['id']
                ]
                last_sync = json.dumps(mine, ensure_ascii=False)[:200]
                if mine and mine[0].get('authorized'):
                    return
            else:
                last_sync = f'sync {row.status_code}: {row.text[:200]}'
            time.sleep(2)
        raise AssertionError(
            f'store {store["id"]} never became ads-authorized (fixture '
            f'{self.fixture}); steps: {" | ".join(steps)}; last sync: '
            f'{last_sync}'
        )

    def _seed_completed_task(self) -> None:
        """C12: one completed report task the prompt refers to.

        The mock writes its file with the run's code words (they are
        in the scenario the server started with): the first turn's
        file for the seed, the follow-up's for the client's turn."""
        resp = self.admin.post(
            f'{self.server.base_url}/api/tasks',
            json={
                'title': f'下载销售报表 {int(time.time())}',
                'description': '下载昨天亚马逊的销售报告',
                'store_id': self.stores['A']['id'],
            },
        )
        resp.raise_for_status()
        task = resp.json()
        deadline = time.time() + 120
        while time.time() < deadline:
            row = self.admin.get(
                f'{self.server.base_url}/api/tasks/{task["id"]}'
            )
            row.raise_for_status()
            if row.json().get('status') == 'completed':
                return
            time.sleep(1)
        raise AssertionError('the seeded C12 task never completed')

    def _mint_token(self) -> None:
        self.admin.put(
            f'{self.server.base_url}/api/settings',
            json={'auth_required': 'true'},
        ).raise_for_status()
        created = self.admin.post(
            f'{self.server.base_url}/api/auth/tokens',
            json={
                'name': f'mcp-eval-{int(time.time())}',
                'expires_in_days': 1,
            },
        )
        created.raise_for_status()
        body = created.json()
        self.token = body['token']
        self.token_id = body['id']

    # ── ground-truth reads ───────────────────────────────────────
    def tasks(self) -> list[dict]:
        resp = self.admin.get(
            f'{self.server.base_url}/api/tasks', params={'limit': 100}
        )
        resp.raise_for_status()
        return [task for task in resp.json() if not task.get('parent_task_id')]

    def schedules(self) -> list[dict]:
        resp = self.admin.get(f'{self.server.base_url}/api/schedules')
        resp.raise_for_status()
        return resp.json()

    def task_workspace(self, task_id: str) -> Path:
        return self.home / 'tasks' / task_id

    def store_ads_authorized(self, store_id: str) -> bool:
        """Whether *store_id* is ads-authorized in the server's DB."""
        import sqlite3  # noqa: PLC0415

        db_path = self.home / 'data' / 'vibe_seller.db'
        try:
            with sqlite3.connect(
                f'file:{db_path}?mode=ro', uri=True, timeout=5
            ) as conn:
                row = conn.execute(
                    'SELECT ads_authorized FROM stores WHERE id = ?',
                    (store_id,),
                ).fetchone()
        except sqlite3.Error:
            return False
        return bool(row and row[0])
