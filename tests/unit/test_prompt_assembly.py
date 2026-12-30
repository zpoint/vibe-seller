"""Snapshot tests for build_system_extra prompt assembly.

Each test calls the real builder with test fixtures and asserts
expected substrings are present/absent in the assembled prompt.
"""

import json
import os
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault('SECRET_KEY', 'test-secret-key-for-testing-only')

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from app.email.access import (
    NO_STORE_MAILBOX,
    MailboxAccess,
    read_problem,
    send_problem,
)
from app.models.base import Base
from app.models.email_account import EmailAccount
from app.models.schedule import Schedule
from app.models.schedule_constants import (
    SYSTEM_ADS_PLANS_ID,
    SYSTEM_CATALOG_SYNC_ID,
    PhaseMode,
    StalenessCheck,
)
from app.models.store import Store
from app.models.store_email_link import StoreEmailLink
from app.models.task import Task
from app.prompts import (
    CATALOG_REORG_PROMPT,
    CATALOG_TIDY_PROMPT_L2,
    CATALOG_TIDY_PROMPT_L3,
    DESIGN_SYSTEM_PROMPT,
    DESIGN_SYSTEM_PROMPT_AUTO,
    DUAL_BROWSER_PROMPT,
    SCHEDULED_STORE_MAIL_PROMPT,
    WAITING_INSTRUCTION_PROMPT,
)
from app.task_runner import (
    BROWSER_FAILURE_RULES_PROMPT,
    VISION_SETUP_BREADCRUMB,
    PromptBundle,
    TaskHeader,
    build_system_extra,
)
from app.task_runner_context import parallel_worker_prompt

pytestmark = pytest.mark.unit

# ── Fixtures ─────────────────────────────────────────────────


def _mailbox(email, *, allow_send=True, smtp_host='smtp.example.com'):
    """A store mailbox as ``app.email.access`` judges it."""
    acct = SimpleNamespace(
        email=email,
        allow_send=allow_send,
        smtp_host=smtp_host,
        sync_error=None,
        synced_at=None,
    )
    return MailboxAccess(
        account_id=email,
        email=email,
        stores=('Test Store Alpha',),
        read_problem=read_problem(acct),
        send_problem=send_problem(acct),
    )


TEST_EMAILS = [
    _mailbox('seller@example.com'),
    _mailbox('support@example.com', allow_send=False),
]


@pytest_asyncio.fixture
async def _patch_async_session(monkeypatch):
    """Patch async_session in all modules that use it."""
    engine = create_async_engine(
        'sqlite+aiosqlite://',
        connect_args={'check_same_thread': False},
        poolclass=StaticPool,
    )

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    maker = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )

    # Seed the catalog-sync Schedule row so the staleness_check
    # gate in build_system_extra resolves correctly for tasks
    # that reference it.
    async with maker() as db:
        db.add(
            Schedule(
                id=SYSTEM_CATALOG_SYNC_ID,
                title='Update Knowledge Catalogs',
                schedule_type='days',
                schedule_time='03:00',
                is_active=True,
                is_system=True,
                staleness_check=StalenessCheck.CATALOG,
                created_by='user-1',
            )
        )
        await db.commit()

    # `from app.database import async_session` (used in ~30 app
    # modules) binds the name into each module's namespace at
    # import time. Patching only `app.database.async_session`
    # would miss those bindings, so every caller of build_system_*
    # that touches the DB via a re-imported reference would hit
    # the real ~/.vibe-seller/data/vibe_seller.db instead of the
    # in-memory test DB. We walk sys.modules instead of hardcoding
    # a list because new code paths keep adding new imports —
    # before this change the list was missing app.task_runner_context
    # (added when build_system_context started querying tasks for
    # the previous schedule run), and the 16 prompt-assembly tests
    # silently 'no such table: tasks'.
    import sys as _sys  # noqa: PLC0415

    for _mod_name, _mod in list(_sys.modules.items()):
        if not _mod_name.startswith('app.'):
            continue
        if getattr(_mod, 'async_session', None) is None:
            continue
        try:
            monkeypatch.setattr(f'{_mod_name}.async_session', maker)
        except AttributeError:
            pass
    yield maker
    await engine.dispose()


@pytest.fixture
def store():
    return Store(
        id='store-1',
        name='Test Store Alpha',
        slug='test-store-alpha',
        browser_backend='chrome',
        browser_config='{"headless": true}',
        platforms='["amazon"]',
        countries='["US"]',
    )


@pytest.fixture
def task(store):
    return Task(
        id='task-1',
        title='Check inventory levels',
        description='Check US inventory for all SKUs',
        store_id=store.id,
        created_by='user-1',
        status='pending',
        plan_mode=False,
        schedule_id=None,
    )


@pytest.fixture
def plan_task(store):
    return Task(
        id='task-2',
        title='Setup logistics',
        description='Configure US logistics settings',
        store_id=store.id,
        created_by='user-1',
        status='pending',
        plan_mode=True,
        schedule_id=None,
    )


@pytest.fixture
def catalog_task(store):
    return Task(
        id='task-3',
        title='Update Knowledge Catalogs',
        description='Regenerate catalogs',
        store_id=store.id,
        created_by='user-1',
        status='pending',
        plan_mode=True,
        schedule_id=SYSTEM_CATALOG_SYNC_ID,
    )


@pytest.fixture
def catalog_l2_task():
    return Task(
        id='task-l2',
        title='Update Knowledge Catalogs',
        description='Regenerate L2 catalog',
        store_id=None,
        created_by='user-1',
        status='pending',
        plan_mode=True,
        schedule_id=SYSTEM_CATALOG_SYNC_ID,
    )


@pytest.fixture
def execute_task(store):
    return Task(
        id='task-4',
        title='Ship orders',
        description='Process pending US shipments',
        store_id=store.id,
        created_by='user-1',
        status='planned',
        plan_mode=True,
        plan='1. Open shipments page\n2. Process each order',
    )


@pytest.fixture
def woken_task(store):
    return Task(
        id='task-5',
        title='Wait for case response',
        description='Follow up on Amazon case',
        store_id=store.id,
        created_by='user-1',
        status='running',
        plan_mode=False,
        plan='1. Check case status\n2. Reply if needed',
        result='Sent case FBAXXX, waiting for response',
    )


@pytest.fixture
def no_store_task():
    return Task(
        id='task-6',
        title='Cross-store report',
        description='Generate inventory report across all stores',
        store_id=None,
        created_by='user-1',
        status='pending',
        plan_mode=False,
    )


# ── Tests ────────────────────────────────────────────────────


class TestBrowserFailureRules:
    """The browser-failure rules block rides along EVERY task prompt.

    A typed store-browser start failure must reach the agent as
    "report and stop", and a login page with no saved credentials as
    "ask the user" — never "search the disk" (incident 97db66d2).
    Both modes, store and no-store: the wrapper line and login pages
    are not store-specific.
    """

    @pytest.mark.asyncio
    async def test_block_present_auto_mode(
        self, _patch_async_session, task, store
    ):
        bundle = await build_system_extra(
            task, store, header=TaskHeader.AUTO, store_emails=TEST_EMAILS
        )
        assert BROWSER_FAILURE_RULES_PROMPT in bundle.system_extra

    @pytest.mark.asyncio
    async def test_block_present_plan_mode(
        self, _patch_async_session, task, store
    ):
        bundle = await build_system_extra(
            task, store, header=TaskHeader.DESIGN, store_emails=TEST_EMAILS
        )
        assert BROWSER_FAILURE_RULES_PROMPT in bundle.system_extra

    @pytest.mark.asyncio
    async def test_block_present_no_store(self, _patch_async_session, task):
        bundle = await build_system_extra(task, None, header=TaskHeader.AUTO)
        assert BROWSER_FAILURE_RULES_PROMPT in bundle.system_extra

    @pytest.mark.asyncio
    async def test_block_after_waiting_instruction(
        self, _patch_async_session, task, store
    ):
        bundle = await build_system_extra(
            task, store, header=TaskHeader.AUTO, store_emails=TEST_EMAILS
        )
        # Assembly order: waiting instruction, then the browser rules.
        assert bundle.system_extra.index(
            WAITING_INSTRUCTION_PROMPT
        ) < bundle.system_extra.index(BROWSER_FAILURE_RULES_PROMPT)

    @pytest.mark.asyncio
    async def test_block_states_both_rules(
        self, _patch_async_session, task, store
    ):
        bundle = await build_system_extra(
            task, store, header=TaskHeader.AUTO, store_emails=TEST_EMAILS
        )
        body = bundle.system_extra
        assert 'ERROR: [CODE]' in body
        assert 'AskUserQuestion' in body
        assert 'Never search the disk' in body


class TestVisionSetupBreadcrumb:
    """The vision-setup breadcrumb is injected ONLY when image
    generation is unconfigured — the same condition under which
    mcp_server hides the vibe_seller_generate_image tool. A configured
    (or fake/CI) task must pay zero extra prompt tokens."""

    @pytest.mark.asyncio
    async def test_breadcrumb_present_when_unconfigured(
        self, _patch_async_session, task, store, monkeypatch
    ):
        monkeypatch.setattr('app.vision.get_kie_api_key', lambda: None)
        monkeypatch.setattr('app.vision.is_fake', lambda: False)
        bundle = await build_system_extra(
            task, store, header=TaskHeader.AUTO, store_emails=TEST_EMAILS
        )
        assert VISION_SETUP_BREADCRUMB in bundle.system_extra
        assert '#vision-setup' in bundle.system_extra

    @pytest.mark.asyncio
    async def test_breadcrumb_absent_when_key_configured(
        self, _patch_async_session, task, store, monkeypatch
    ):
        monkeypatch.setattr('app.vision.get_kie_api_key', lambda: 'sk-x')
        monkeypatch.setattr('app.vision.is_fake', lambda: False)
        bundle = await build_system_extra(
            task, store, header=TaskHeader.AUTO, store_emails=TEST_EMAILS
        )
        assert VISION_SETUP_BREADCRUMB not in bundle.system_extra
        assert '#vision-setup' not in bundle.system_extra

    @pytest.mark.asyncio
    async def test_breadcrumb_absent_in_fake_mode(
        self, _patch_async_session, task, store, monkeypatch
    ):
        # Fake/CI mode keeps the tool available, so no breadcrumb.
        monkeypatch.setattr('app.vision.get_kie_api_key', lambda: None)
        monkeypatch.setattr('app.vision.is_fake', lambda: True)
        bundle = await build_system_extra(
            task, store, header=TaskHeader.AUTO, store_emails=TEST_EMAILS
        )
        assert VISION_SETUP_BREADCRUMB not in bundle.system_extra


class TestAutoStoreTask:
    @pytest.mark.asyncio
    async def test_no_workspace_guidance_for_regular_task(
        self, _patch_async_session, task, store
    ):
        bundle = await build_system_extra(
            task,
            store,
            header=TaskHeader.AUTO,
            store_emails=TEST_EMAILS,
        )
        assert isinstance(bundle, PromptBundle)
        # Regular tasks get empty {workspace_guidance} — no
        # skill/knowledge creation during execution
        assert '{workspace_guidance}' not in bundle.system_extra
        # Store-bound tasks must NOT carry the no-store write
        # policy — they have their own store dir as a home and
        # the policy would contradict that.
        assert 'Write policy (no-store task)' not in bundle.system_extra

    @pytest.mark.asyncio
    async def test_plugin_prompt_fragment_is_appended(
        self, _patch_async_session, task, store
    ):
        """A plugin-registered 'system_extra' fragment must reach the
        assembled prompt — guards the extension seam against
        regressing to a dead hook (declared but never consumed)."""
        from app import plugins as _plugins  # noqa: PLC0415

        marker = 'PLUGIN-FRAGMENT-MARKER-7Z9'
        _plugins.get_extension_context().register_prompt_fragment(
            'system_extra', marker
        )
        try:
            bundle = await build_system_extra(
                task,
                store,
                header=TaskHeader.AUTO,
                store_emails=TEST_EMAILS,
            )
            assert marker in bundle.system_extra
        finally:
            _plugins.reset_for_tests()

    @pytest.mark.asyncio
    async def test_knowledge_is_kept_during_the_task(
        self,
        _patch_async_session,
        task,
        store,
    ):
        """No post-task reflection phase: the base prompt carries the
        knowledge rules, and nothing promises a later reflection."""
        bundle = await build_system_extra(
            task,
            store,
            header=TaskHeader.AUTO,
            store_emails=TEST_EMAILS,
        )
        assert '## Keeping knowledge correct' in bundle.system_extra
        assert 'reflect' not in bundle.system_extra.lower()

    @pytest.mark.asyncio
    async def test_contains_store_context(
        self, _patch_async_session, task, store
    ):
        bundle = await build_system_extra(
            task,
            store,
            header=TaskHeader.AUTO,
            store_emails=TEST_EMAILS,
        )
        assert 'Test Store Alpha' in bundle.system_extra

    @pytest.mark.asyncio
    async def test_slug_resolved(self, _patch_async_session, task, store):
        bundle = await build_system_extra(
            task,
            store,
            header=TaskHeader.AUTO,
            store_emails=TEST_EMAILS,
        )
        assert '<slug>' not in bundle.system_extra
        assert 'test-store-alpha' in bundle.system_extra

    @pytest.mark.asyncio
    async def test_store_context_spells_resolved_paths(
        self, _patch_async_session, task, store, monkeypatch
    ):
        """Wrapper + download dirs reach the agent RESOLVED for this
        server's home, never as a hardcoded default-home path.

        A live agent followed the old `~/.vibe-seller/...` spelling
        into ANOTHER server's home on a multi-home machine (mkdir +
        Page.setDownloadBehavior override). The store context is the
        one place the resolved path is spelled; skills refer to
        $VIBE_STORE_DOWNLOADS instead.
        """
        monkeypatch.setattr(
            'app.browser.downloads.DOWNLOADS_DIR',
            Path('/srv/custom-home/downloads'),
        )
        monkeypatch.setattr(
            'app.task_runner_context.BROWSER_USE_BIN_DIR',
            Path('/srv/custom-home/bin'),
        )
        bundle = await build_system_extra(
            task,
            store,
            header=TaskHeader.AUTO,
            store_emails=TEST_EMAILS,
        )
        assert '/srv/custom-home/downloads/test-store-alpha/' in (
            bundle.system_extra
        )
        assert '/srv/custom-home/bin/test-store-alpha/browser-use' in (
            bundle.system_extra
        )
        assert '$VIBE_STORE_DOWNLOADS' in bundle.system_extra
        assert '~/.vibe-seller' not in bundle.system_extra

    @pytest.mark.asyncio
    async def test_antidetect_store_context_spells_resolved_paths(
        self, _patch_async_session, task, monkeypatch
    ):
        """Same contract for the antidetect (Ziniao-style) variant of
        the store context — both branches spell the resolved paths."""
        task.store_id = 'store-z'
        monkeypatch.setattr(
            'app.browser.downloads.DOWNLOADS_DIR',
            Path('/srv/custom-home/downloads'),
        )
        monkeypatch.setattr(
            'app.task_runner_context.BROWSER_USE_BIN_DIR',
            Path('/srv/custom-home/bin'),
        )
        ziniao_store = Store(
            id='store-z',
            name='Ziniao Store',
            slug='ziniao-store',
            browser_backend='ziniao',
            browser_config='{"headless": true}',
            platforms='["amazon"]',
            countries='["US"]',
        )
        bundle = await build_system_extra(
            task,
            ziniao_store,
            header=TaskHeader.AUTO,
            store_emails=TEST_EMAILS,
        )
        assert '/srv/custom-home/downloads/ziniao-store/' in (
            bundle.system_extra
        )
        assert '~/.vibe-seller' not in bundle.system_extra

    @pytest.mark.asyncio
    async def test_mode_is_auto(self, _patch_async_session, task, store):
        bundle = await build_system_extra(
            task,
            store,
            header=TaskHeader.AUTO,
            store_emails=TEST_EMAILS,
        )
        assert bundle.mode == 'auto'

    @pytest.mark.asyncio
    async def test_prompt_format(self, _patch_async_session, task, store):
        bundle = await build_system_extra(
            task,
            store,
            header=TaskHeader.AUTO,
            store_emails=TEST_EMAILS,
        )
        assert bundle.prompt.startswith('Check inventory levels')
        assert 'Details:' in bundle.prompt

    @pytest.mark.asyncio
    async def test_contains_waiting_instruction(
        self, _patch_async_session, task, store
    ):
        bundle = await build_system_extra(
            task,
            store,
            header=TaskHeader.AUTO,
            store_emails=TEST_EMAILS,
        )
        assert 'wait-condition' in bundle.system_extra


class TestEmailSendPolicy:
    """The prompt's one email line says what each mailbox can do
    (``app.email.access``, the same answer the email tools give and the
    send gate enforces), so the agent doesn't waste a refused call."""

    @pytest.mark.asyncio
    async def test_store_task_names_sendable_and_read_only(
        self, _patch_async_session, task, store
    ):
        bundle = await build_system_extra(
            task, store, header=TaskHeader.AUTO, store_emails=TEST_EMAILS
        )
        body = bundle.system_extra
        assert 'seller@example.com (read and send)' in body
        assert 'support@example.com (read only: the user turned sending' in body
        assert 'Settings → Email' in body
        assert '"Email sending permission"' in body

    @pytest.mark.asyncio
    async def test_store_task_all_blocked(
        self, _patch_async_session, task, store
    ):
        bundle = await build_system_extra(
            task,
            store,
            header=TaskHeader.AUTO,
            store_emails=[_mailbox('seller@example.com', allow_send=False)],
        )
        body = bundle.system_extra
        assert '(read and send)' not in body
        assert 'seller@example.com (read only: ' in body

    @pytest.mark.asyncio
    async def test_store_task_default_all_sendable(
        self, _patch_async_session, task, store
    ):
        bundle = await build_system_extra(
            task,
            store,
            header=TaskHeader.AUTO,
            store_emails=[_mailbox('seller@example.com')],
        )
        body = bundle.system_extra
        assert 'seller@example.com (read and send)' in body
        assert 'read only' not in body

    @pytest.mark.asyncio
    async def test_store_mailboxes_read_from_db(
        self, _patch_async_session, task, store
    ):
        """No ``store_emails`` passed → the builder reads the links from
        the DB, with what each mailbox can do: sending turned off, and
        no outgoing server, are both read-only."""
        async with _patch_async_session() as db:
            db.add(store)
            db.add_all([
                EmailAccount(
                    id='ea-1',
                    email='seller@example.com',
                    encrypted_password='x',
                    imap_host='imap.example.com',
                    smtp_host='smtp.example.com',
                    created_by='user-1',
                ),
                EmailAccount(
                    id='ea-2',
                    email='support@example.com',
                    encrypted_password='x',
                    imap_host='imap.example.com',
                    smtp_host='smtp.example.com',
                    allow_send=False,
                    created_by='user-1',
                ),
                EmailAccount(
                    id='ea-5',
                    email='imap-only@example.com',
                    encrypted_password='x',
                    imap_host='imap.example.com',
                    created_by='user-1',
                ),
            ])
            db.add_all([
                StoreEmailLink(store_id=store.id, email_account_id='ea-1'),
                StoreEmailLink(store_id=store.id, email_account_id='ea-2'),
                StoreEmailLink(store_id=store.id, email_account_id='ea-5'),
            ])
            await db.commit()
        bundle = await build_system_extra(task, store, header=TaskHeader.AUTO)
        body = bundle.system_extra
        assert 'seller@example.com (read and send)' in body
        assert 'support@example.com (read only: the user turned sending' in body
        assert (
            'imap-only@example.com (read only: it has no outgoing (SMTP) '
            'server set up'
        ) in body

    @pytest.mark.asyncio
    async def test_no_store_task_lists_policy(
        self, _patch_async_session, no_store_task
    ):
        async with _patch_async_session() as db:
            db.add(
                EmailAccount(
                    id='ea-3',
                    email='shop@example.com',
                    encrypted_password='x',
                    imap_host='imap.example.com',
                    smtp_host='smtp.example.com',
                    allow_send=False,
                    created_by='user-1',
                )
            )
            db.add(
                EmailAccount(
                    id='ea-4',
                    email='sales@example.com',
                    encrypted_password='x',
                    imap_host='imap.example.com',
                    smtp_host='smtp.example.com',
                    created_by='user-1',
                )
            )
            await db.commit()
        bundle = await build_system_extra(
            no_store_task, None, header=TaskHeader.AUTO
        )
        body = bundle.system_extra
        assert 'sales@example.com (read and send) → no store' in body
        assert 'shop@example.com (read only: the user turned sending' in body

    @pytest.mark.asyncio
    async def test_store_without_a_mailbox_says_it_cannot_send(
        self, _patch_async_session, task, store
    ):
        """Silence about email, with the email tools still offered, sent
        an agent hunting the machine for a way to send after its answer
        was done. The prompt says plainly that this task has no mail."""
        bundle = await build_system_extra(
            task, store, header=TaskHeader.AUTO, store_emails=[]
        )
        assert NO_STORE_MAILBOX in bundle.system_extra
        with_mail = await build_system_extra(
            task, store, header=TaskHeader.AUTO, store_emails=TEST_EMAILS
        )
        assert NO_STORE_MAILBOX not in with_mail.system_extra


class TestAutoNoStoreTask:
    @pytest.mark.asyncio
    async def test_no_store_context(self, _patch_async_session, no_store_task):
        bundle = await build_system_extra(
            no_store_task,
            None,
            header=TaskHeader.AUTO,
        )
        # No store context, no workspace guidance, knowledge rules present
        assert '{workspace_guidance}' not in bundle.system_extra
        assert '## Keeping knowledge correct' in bundle.system_extra

    @pytest.mark.asyncio
    async def test_no_store_write_policy_present_no_stores(
        self, _patch_async_session, no_store_task
    ):
        """Fresh install / zero stores: the no-store task must STILL
        get the write policy. Early return on empty `stores` would
        otherwise let an orchestrator task squat in `stores/<slug>/`
        as soon as the first store is created.
        """
        bundle = await build_system_extra(
            no_store_task,
            None,
            header=TaskHeader.AUTO,
        )
        body = bundle.system_extra
        assert 'Write policy (no-store task)' in body
        # The refusal is scoped to seller-center work — an agent once
        # read the bare sentence as "nothing to do" and refused a
        # knowledge-held procedure that needs no store.
        assert (
            'No stores are configured yet, so no seller-center '
            'sub-tasks are possible until a store is created; work '
            'that does not need the seller center (scripts, files, '
            'knowledge) still runs.' in body
        )

    @pytest.mark.asyncio
    async def test_no_store_write_policy_present(
        self, _patch_async_session, no_store_task, store
    ):
        """Regression guard: no-store tasks must be told to write
        artifacts to the task workspace root, not to stores/<any>/.

        Without this, an orchestrator / all-stores scheduled task
        picks an arbitrary store dir for its output (observed in the
        wild: a cross-store email report landed in one store's
        knowledge dir, polluting that store's L3 catalog).
        """
        # Seed at least one store — build_all_stores_context()
        # returns '' when the DB has zero stores, which would skip
        # the write-policy block entirely.
        async with _patch_async_session() as db:
            db.add(store)
            await db.commit()

        bundle = await build_system_extra(
            no_store_task,
            None,
            header=TaskHeader.AUTO,
        )
        body = bundle.system_extra
        assert 'Write policy (no-store task)' in body
        assert 'task workspace root' in body
        assert 'Do NOT write to `stores/<name>/' in body


class TestDesignTask:
    @pytest.mark.asyncio
    async def test_plan_mode_sections(
        self, _patch_async_session, plan_task, store
    ):
        bundle = await build_system_extra(
            plan_task,
            store,
            header=TaskHeader.DESIGN,
            store_emails=TEST_EMAILS,
        )
        assert 'Phase 3 — Plan Output' in bundle.system_extra
        assert 'ExitPlanMode' in bundle.system_extra
        # No document template: a plan's shape is the model's to
        # choose, kept simple.
        assert '## Key Assumptions' not in bundle.system_extra

    @pytest.mark.asyncio
    async def test_mode_is_plan(self, _patch_async_session, plan_task, store):
        bundle = await build_system_extra(
            plan_task,
            store,
            header=TaskHeader.DESIGN,
            store_emails=TEST_EMAILS,
        )
        assert bundle.mode == 'plan_then_execute'

    @pytest.mark.asyncio
    async def test_prompt_format(self, _patch_async_session, plan_task, store):
        bundle = await build_system_extra(
            plan_task,
            store,
            header=TaskHeader.DESIGN,
            store_emails=TEST_EMAILS,
        )
        assert 'Design an execution plan' in bundle.prompt


class TestExecuteWithPlan:
    @pytest.mark.asyncio
    async def test_plan_in_extra(
        self, _patch_async_session, execute_task, store
    ):
        bundle = await build_system_extra(
            execute_task,
            store,
            header=TaskHeader.EXECUTE,
            store_emails=TEST_EMAILS,
        )
        assert 'Execute the following plan' in bundle.system_extra
        assert 'Open shipments page' in bundle.system_extra

    @pytest.mark.asyncio
    async def test_mode_is_execute(
        self, _patch_async_session, execute_task, store
    ):
        bundle = await build_system_extra(
            execute_task,
            store,
            header=TaskHeader.EXECUTE,
            store_emails=TEST_EMAILS,
        )
        assert bundle.mode == 'execute'

    @pytest.mark.asyncio
    async def test_no_plan_mode_sections(
        self, _patch_async_session, execute_task, store
    ):
        """Execute mode must not include the plan output / ExitPlanMode."""
        bundle = await build_system_extra(
            execute_task,
            store,
            header=TaskHeader.EXECUTE,
            store_emails=TEST_EMAILS,
        )
        assert 'ExitPlanMode' not in bundle.system_extra
        assert '## Phase 3 — Plan Output' not in bundle.system_extra


class TestWokenTask:
    @pytest.mark.asyncio
    async def test_plan_in_extra(self, _patch_async_session, woken_task, store):
        bundle = await build_system_extra(
            woken_task,
            store,
            header=TaskHeader.WOKEN,
            store_emails=TEST_EMAILS,
        )
        assert 'Continue executing the task' in bundle.system_extra
        assert 'Check case status' in bundle.system_extra

    @pytest.mark.asyncio
    async def test_mode_is_auto(self, _patch_async_session, woken_task, store):
        """Woken task with plan_mode=False gets auto mode."""
        bundle = await build_system_extra(
            woken_task,
            store,
            header=TaskHeader.WOKEN,
            store_emails=TEST_EMAILS,
        )
        assert bundle.mode == 'auto'


class TestChatTask:
    @pytest.mark.asyncio
    async def test_extra_context_appended(
        self, _patch_async_session, task, store
    ):
        bundle = await build_system_extra(
            task,
            store,
            header=TaskHeader.CHAT,
            store_emails=TEST_EMAILS,
            extra_context='## Prior Conversation\nUser asked about X',
        )
        assert 'Prior Conversation' in bundle.system_extra


class TestCatalogSync:
    @pytest.mark.asyncio
    async def test_store_run_tidies_its_store(
        self, _patch_async_session, catalog_task, store
    ):
        bundle = await build_system_extra(
            catalog_task,
            store,
            header=TaskHeader.AUTO,
            store_emails=TEST_EMAILS,
        )
        sys = bundle.system_extra
        assert "You keep this tier's knowledge useful" in sys
        assert f'stores/{store.slug}/' in sys
        assert 'stores/<slug>/' not in sys.split('## Phase 1')[0]
        # The store run treats knowledge/ as read-only: the global run
        # is the only one that sees every store.
        assert 'read-only for this run' in sys

    @pytest.mark.asyncio
    async def test_a_catalog_run_gets_no_browser_mail_or_language(
        self, _patch_async_session, catalog_task, store
    ):
        """It only reads and writes knowledge files; the files keep the
        language they are in."""
        bundle = await build_system_extra(
            catalog_task,
            store,
            header=TaskHeader.AUTO,
            store_emails=TEST_EMAILS,
        )
        sys = bundle.system_extra
        assert WAITING_INSTRUCTION_PROMPT not in sys
        assert BROWSER_FAILURE_RULES_PROMPT not in sys
        assert '## BROWSER' not in sys
        assert 'seller@example.com' not in sys
        assert 'Respond in' not in sys

    @pytest.mark.asyncio
    async def test_no_skill_creation_instructions(
        self, _patch_async_session, catalog_task, store
    ):
        """Catalog sync must not tell agent to create skills."""
        bundle = await build_system_extra(
            catalog_task,
            store,
            header=TaskHeader.AUTO,
            store_emails=TEST_EMAILS,
        )
        sys = bundle.system_extra.lower()
        assert 'do not launch subagents or create skills' in sys

    @pytest.mark.asyncio
    async def test_a_merge_of_disagreeing_passages_keeps_the_newer(
        self, _patch_async_session, catalog_task, store, catalog_l2_task
    ):
        """The tidy's merge instruction says what happens when passages
        disagree: the newer one's words survive, the older value goes.
        The newness rule lives in the base prompt, but the merge is
        the operation the agent is running when it folds a stale line
        into the passage it keeps."""
        for task, task_store in (
            (catalog_task, store),
            (catalog_l2_task, None),
        ):
            bundle = await build_system_extra(
                task,
                task_store,
                header=TaskHeader.AUTO,
                store_emails=TEST_EMAILS,
            )
            assert (
                'the newer one is the current fact: keep its words '
                'and let the older value go entirely' in bundle.system_extra
            ), f'not in the {"L3" if task_store else "L2"} tidy prompt'


class TestCatalogSyncL2:
    """L2 (no-store) catalog sync tidies shared knowledge."""

    @pytest.mark.asyncio
    async def test_l2_tidy(self, _patch_async_session, catalog_l2_task):
        bundle = await build_system_extra(
            catalog_l2_task,
            None,
            header=TaskHeader.AUTO,
        )
        assert CATALOG_TIDY_PROMPT_L2 in bundle.system_extra

    @pytest.mark.asyncio
    async def test_the_global_prompt_scans_stores(
        self, _patch_async_session, catalog_l2_task
    ):
        """The global run is the only one that sees every store: it
        searches stores/ (starting from find -L, because stores/ is a
        symlink in the task workspace) and promotes a fact that holds
        for every store — never a rule the user set."""
        bundle = await build_system_extra(
            catalog_l2_task,
            None,
            header=TaskHeader.AUTO,
        )
        sys = bundle.system_extra
        assert 'the only run that sees every store' in sys
        assert 'find -L stores' in sys
        assert 'never moves: it stays with its' in sys

    @pytest.mark.asyncio
    async def test_a_changed_skill_names_its_correction(
        self, _patch_async_session, catalog_l2_task, monkeypatch
    ):
        monkeypatch.setattr(
            'app.task_runner.knowledge_sync.corrections_to_recheck',
            lambda: ['knowledge/skills/review-collect.md'],
        )
        bundle = await build_system_extra(
            catalog_l2_task,
            None,
            header=TaskHeader.AUTO,
        )
        assert (
            'Corrections to re-check: `knowledge/skills/review-collect.md`'
            in bundle.system_extra
        )


class TestPromptOrdering:
    @pytest.mark.asyncio
    async def test_canonical_order(self, _patch_async_session, task, store):
        """Prompt parts appear in canonical order."""
        bundle = await build_system_extra(
            task,
            store,
            header=TaskHeader.AUTO,
            store_emails=TEST_EMAILS,
        )
        sys = bundle.system_extra

        # Base prompt (design_system) comes first
        base_pos = sys.find("You carry out a user's task")
        # Waiting instruction comes after base
        wait_pos = sys.find('Waiting for External Responses')
        # Store context (store name in browser section)
        store_pos = sys.find('Test Store Alpha')
        # System context
        ctx_pos = sys.find('## System Context')

        assert 0 <= base_pos < wait_pos, f'base={base_pos} < wait={wait_pos}'
        assert wait_pos < store_pos, f'wait={wait_pos} < store={store_pos}'
        assert store_pos < ctx_pos, f'store={store_pos} < ctx={ctx_pos}'


# ── Scheduled-task state block ──────────────────────────────


@pytest.fixture
def scheduled_task(store):
    """A regular store task with a schedule_id set — the pre-task
    block should be injected."""
    return Task(
        id='task-sched-1',
        title='Daily inbox sweep',
        description='Analyze new emails since last run',
        store_id=store.id,
        created_by='user-1',
        status='pending',
        plan_mode=False,
        schedule_id='sched-abc-123',
    )


class TestScheduledPretaskBlock:
    """Pre-task cross-run state hint is injected iff schedule_id set
    AND the task is not a catalog-sync run."""

    @pytest.mark.asyncio
    async def test_injected_for_scheduled_task(
        self,
        _patch_async_session,
        scheduled_task,
        store,
    ):
        bundle = await build_system_extra(
            scheduled_task,
            store,
            header=TaskHeader.AUTO,
            store_emails=TEST_EMAILS,
        )
        assert 'vibe_seller_get_schedule_state' in bundle.system_extra
        assert 'Scheduled task — cross-run state' in bundle.system_extra

    @pytest.mark.asyncio
    async def test_absent_for_the_ads_workspace_schedules_task(
        self,
        _patch_async_session,
        store,
    ):
        """A task the ads workspace's schedule starts runs the service's
        own request for one plan, as served: no cursor block."""
        served = 'I approved 3 ad changes for acme. Please make them now.'
        task = Task(
            id='task-ads-plan-1',
            title='Apply the 3 ad changes I approved',
            description=served,
            store_id=store.id,
            created_by='user-1',
            status='pending',
            plan_mode=False,
            schedule_id=SYSTEM_ADS_PLANS_ID,
        )
        bundle = await build_system_extra(
            task,
            store,
            header=TaskHeader.AUTO,
            store_emails=TEST_EMAILS,
        )
        assert 'vibe_seller_get_schedule_state' not in bundle.system_extra
        assert 'Scheduled task — cross-run state' not in bundle.system_extra
        assert served in bundle.prompt

    @pytest.mark.asyncio
    async def test_absent_for_non_scheduled_task(
        self,
        _patch_async_session,
        task,
        store,
    ):
        bundle = await build_system_extra(
            task,
            store,
            header=TaskHeader.AUTO,
            store_emails=TEST_EMAILS,
        )
        assert 'vibe_seller_get_schedule_state' not in bundle.system_extra

    @pytest.mark.asyncio
    async def test_absent_for_catalog_sync_task(
        self,
        _patch_async_session,
        catalog_task,
        store,
    ):
        """Catalog sync is scheduled but has no cursor to resume."""
        bundle = await build_system_extra(
            catalog_task,
            store,
            header=TaskHeader.AUTO,
            store_emails=TEST_EMAILS,
        )
        assert 'vibe_seller_get_schedule_state' not in bundle.system_extra


class TestPlanOnlyBlock:
    """is_plan_only=True injects the planner-authoring block and
    suppresses the scheduled-task pretask block (it's a creation-time
    planner, not a scheduled run)."""

    @pytest.mark.asyncio
    async def test_plan_only_block_injected(
        self, _patch_async_session, scheduled_task, store
    ):
        scheduled_task.is_plan_only = True
        scheduled_task.plan_mode = True
        bundle = await build_system_extra(
            scheduled_task,
            None,  # plan-only tasks are store-agnostic
            header=TaskHeader.DESIGN,
        )
        assert 'reusable plan for a schedule' in bundle.system_extra
        assert 'AskUserQuestion' in bundle.system_extra
        # The plan-only block states the owner-review fact and the
        # fire-never-prompts constraint — facts, not a push to ask
        # about anything ambiguous.
        assert 'That review is theirs' in bundle.system_extra
        assert 'A scheduled fire never prompts its user' in (
            bundle.system_extra
        )
        assert 'ANYTHING is ambiguous' not in bundle.system_extra

    @pytest.mark.asyncio
    async def test_scheduled_store_task_is_told_of_the_new_mail_sweep(
        self, _patch_async_session, scheduled_task
    ):
        bundle = await build_system_extra(scheduled_task, None)
        assert 'vibe_seller_get_schedule_state' in bundle.system_extra
        assert 'vibe_seller_get_new_emails' in bundle.system_extra
        assert '{store_mail}' not in bundle.system_extra

    @pytest.mark.asyncio
    async def test_scheduled_no_store_task_is_not_told_of_the_mail_sweep(
        self, _patch_async_session, scheduled_task
    ):
        """The new-mail tool reads a store's mailboxes and is offered
        only to a scheduled store task; the prompt names it only there."""
        scheduled_task.store_id = None
        bundle = await build_system_extra(scheduled_task, None)
        assert 'vibe_seller_get_schedule_state' in bundle.system_extra
        assert 'vibe_seller_get_new_emails' not in bundle.system_extra
        assert '{store_mail}' not in bundle.system_extra

    @pytest.mark.asyncio
    async def test_scheduled_pretask_suppressed_for_plan_only(
        self, _patch_async_session, scheduled_task
    ):
        scheduled_task.is_plan_only = True
        scheduled_task.plan_mode = True
        bundle = await build_system_extra(
            scheduled_task,
            None,
            header=TaskHeader.DESIGN,
        )
        # Pretask state-cursor block is for actual fires, not planners.
        assert 'vibe_seller_get_schedule_state' not in bundle.system_extra

    @pytest.mark.asyncio
    async def test_plan_language_lock_is_language_agnostic(
        self, _patch_async_session, scheduled_task
    ):
        """The plan-only block tells the agent to match the user's
        language without naming it. This scales to any language
        the user writes in (Chinese, English, Spanish, …) without
        a maintained enum in our prompt."""
        scheduled_task.is_plan_only = True
        scheduled_task.plan_mode = True
        bundle = await build_system_extra(
            scheduled_task,
            None,
            header=TaskHeader.DESIGN,
        )
        assert (
            'Write the plan in the language the user wrote the task in'
            in bundle.system_extra
        )

    @pytest.mark.asyncio
    async def test_requires_exit_plan_mode_bullet(
        self, _patch_async_session, scheduled_task
    ):
        """Plan-only prompt must require ExitPlanMode explicitly —
        without this nudge, some models decide "nothing to plan"
        and return a chat reply, leaving Schedule.plan empty and
        the schedule stuck in planning."""
        scheduled_task.is_plan_only = True
        scheduled_task.plan_mode = True
        bundle = await build_system_extra(
            scheduled_task,
            None,
            header=TaskHeader.DESIGN,
        )
        assert 'MUST call ExitPlanMode' in bundle.system_extra
        # The nudge must explicitly address the "seems trivial" case
        # — that's the exact reasoning LLMs use to skip.
        assert 'trivial' in bundle.system_extra.lower()

    @pytest.mark.asyncio
    async def test_fanout_restriction_injected(
        self, _patch_async_session, scheduled_task
    ):
        """Plan-only on a fanout schedule gets the extra bullet
        forbidding orchestrator spawning. The hook validator enforces
        the same rule at ExitPlanMode time."""
        scheduled_task.is_plan_only = True
        scheduled_task.plan_mode = True
        fanout_sched = Schedule(
            id='fanout-sched',
            title='Fanout',
            schedule_type='days',
            schedule_time='09:00',
            plan_mode=True,
            phase_mode=PhaseMode.FANOUT.value,
            created_by='user-1',
        )
        bundle = await build_system_extra(
            scheduled_task,
            None,
            header=TaskHeader.DESIGN,
            schedule=fanout_sched,
        )
        # The extra bullet must appear; the hook validator enforces
        # the same rule, but the prompt nudges the agent first.
        assert 'vibe_seller_create_task' in bundle.system_extra
        assert 'FANOUT mode' in bundle.system_extra

    @pytest.mark.asyncio
    async def test_fanout_restriction_absent_for_single_mode(
        self, _patch_async_session, scheduled_task
    ):
        scheduled_task.is_plan_only = True
        scheduled_task.plan_mode = True
        # Store-LESS single schedule = one task covering all stores;
        # it may legitimately orchestrate, so no single-store bullet.
        single_sched = Schedule(
            id='single-sched',
            title='Single',
            schedule_type='days',
            schedule_time='09:00',
            plan_mode=True,
            phase_mode=PhaseMode.SINGLE.value,
            created_by='user-1',
        )
        bundle = await build_system_extra(
            scheduled_task,
            None,
            header=TaskHeader.DESIGN,
            schedule=single_sched,
        )
        assert 'FANOUT mode' not in bundle.system_extra
        assert 'SINGLE-STORE' not in bundle.system_extra

    @pytest.mark.asyncio
    async def test_store_bound_schedule_gets_single_store_restriction(
        self, _patch_async_session, scheduled_task, store
    ):
        """A store-bound schedule (store_id set) must author a direct,
        single-store plan — no orchestrator / sub-task spawning, and no
        multi-store abstraction language."""
        scheduled_task.is_plan_only = True
        scheduled_task.plan_mode = True
        store_sched = Schedule(
            id='store-sched',
            store_id=store.id,
            title='Store withdraw',
            schedule_type='days',
            schedule_time='19:00',
            plan_mode=True,
            phase_mode=PhaseMode.SINGLE.value,
            created_by='user-1',
        )
        bundle = await build_system_extra(
            scheduled_task,
            None,
            header=TaskHeader.DESIGN,
            schedule=store_sched,
        )
        # Single-store directness bullet present; no fanout, no
        # multi-store "do NOT reference a specific store" framing.
        assert 'SINGLE-STORE' in bundle.system_extra
        assert 'bound to a SINGLE specific store' in bundle.system_extra
        assert 'FANOUT mode' not in bundle.system_extra
        assert (
            'Do NOT reference a specific store slug' not in bundle.system_extra
        )


class TestSideDutiesNeverPrecedeTheDeliverable:
    """The in-task prompt carries no maintenance duty.

    Observed in CI: an agent mid-task "updated stores/<slug>/metadata.
    json because the task said so", then a trivial task answered in
    seconds ran 9 more minutes of metadata/knowledge maintenance
    before ending — "done" was unbounded. metadata.json now belongs to
    the server (``sync_store_metadata``); knowledge notes are written
    only after the result is recorded, and only when there is something
    to fix or learn.
    """

    async def test_store_context_carries_no_metadata_duty(
        self, _patch_async_session, task, store
    ):
        bundle = await build_system_extra(
            task,
            store,
            header=TaskHeader.AUTO,
            store_emails=TEST_EMAILS,
        )
        text = bundle.system_extra
        assert 'Update `stores/<slug>/metadata.json`' not in text
        assert 'metadata.json' not in text or 'post-task cache' in text

    async def test_design_system_forbids_mid_task_maintenance(self):
        for prompt in (DESIGN_SYSTEM_PROMPT, DESIGN_SYSTEM_PROMPT_AUTO):
            flat = ' '.join(prompt.split())
            assert 'not yours to edit' in flat  # metadata.json
            assert 'Once your result is recorded' in flat
            assert 'write nothing and end the turn' in flat

    async def test_the_touch_rule_separates_relied_on_from_examined(
        self,
    ):
        """``relied on`` was the model's call, and a flash run touched
        every store-data file it had READ while exploring — an old run
        log survived the age cleanup the design says takes it
        (run-data-reuse e2e). The prompt defines the word; a file
        merely examined while searching stays old."""
        for prompt in (DESIGN_SYSTEM_PROMPT, DESIGN_SYSTEM_PROMPT_AUTO):
            flat = ' '.join(prompt.split())
            assert 'Relied on means the result rests on what the' in flat
            assert 'a file you merely examined while searching' in flat


class TestChangeLogScopePrompt:
    """The shipped prompt states the store table's scope without
    assuming an ads service.

    Most installations never connect one, so the base prompt only says
    what the table holds. The service's own change history is named
    only in the note a bound store gets (see test_ads_prompt_paths).
    """

    def test_the_shipped_prompt_states_the_neutral_table_scope(self):
        for prompt in (DESIGN_SYSTEM_PROMPT, DESIGN_SYSTEM_PROMPT_AUTO):
            flat = ' '.join(prompt.split())
            assert (
                'The `CHANGE_LOG.tsv` here holds only the rows earlier '
                'tasks synced.'
            ) in flat
            assert "service's change history" not in flat
            assert 'write applied through the ads service' not in flat


class TestStoreTaskKnowledge:
    @pytest.mark.asyncio
    async def test_a_store_task_reads_rules_and_the_catalog_not_every_note(
        self, _patch_async_session, task, store
    ):
        """Every store task used to read the whole notes.md (one grew to
        166 KB); topic files are found through the catalog."""
        bundle = await build_system_extra(
            task, store, header=TaskHeader.AUTO, store_emails=TEST_EMAILS
        )
        sys = bundle.system_extra
        assert 'notes.md, logistics.md' not in sys
        assert (
            'read STORE.md and notes.md (the rules the user set)'
            in ' '.join(sys.split())
        )

    @pytest.mark.asyncio
    async def test_every_task_is_told_where_corrections_live(
        self, _patch_async_session, task, store
    ):
        bundle = await build_system_extra(
            task, store, header=TaskHeader.AUTO, store_emails=TEST_EMAILS
        )
        assert '## Corrections to shipped knowledge' in bundle.system_extra
        assert 'knowledge/skills/<skill>.md' in bundle.system_extra

    @pytest.mark.asyncio
    async def test_no_language_hint(self, _patch_async_session, task, store):
        """The agent answers in the user's language unprompted (verified
        live across languages); a hint keyed on 'has Chinese' told an
        Arabic or Russian user's agent to answer in English."""
        bundle = await build_system_extra(
            task, store, header=TaskHeader.AUTO, store_emails=TEST_EMAILS
        )
        assert 'Respond in' not in bundle.system_extra


class TestParallelWorkerSlots:
    """The server's own slot range reaches the parent BEFORE it
    dispatches concurrent subagents.

    A release e2e run had a parent assign `--worker 4` on a 3-slot
    server: the prompt said "N = 1, 2, 3 …" (an open count) and the
    skill "(1, 2, 3)" (a fixed range), so the parent learned the real
    bound only from the wrapper's rejection, mid-task. The range is
    per-server config, so it is filled at task-context build time and
    pointed at from the skill — never spelled as a fixed list.
    """

    def test_the_range_follows_the_server_config(self, monkeypatch):
        monkeypatch.setenv('VIBE_BROWSER_WORKER_SLOTS', '3')
        assert 'parallel slots are 1..3' in parallel_worker_prompt()
        monkeypatch.setenv('VIBE_BROWSER_WORKER_SLOTS', '5')
        assert 'parallel slots are 1..5' in parallel_worker_prompt()

    def test_out_of_range_is_named_as_rejected(self, monkeypatch):
        monkeypatch.setenv('VIBE_BROWSER_WORKER_SLOTS', '3')
        assert 'rejects a slot outside that range' in parallel_worker_prompt()

    def test_disabled_means_run_subagents_sequentially(self, monkeypatch):
        monkeypatch.setenv('VIBE_BROWSER_WORKER_SLOTS', '0')
        prompt = parallel_worker_prompt()
        assert 'DISABLED' in prompt
        assert '--worker' not in prompt

    @pytest.mark.asyncio
    async def test_the_store_context_carries_the_range(
        self, _patch_async_session, task, store, monkeypatch
    ):
        monkeypatch.setenv('VIBE_BROWSER_WORKER_SLOTS', '3')
        bundle = await build_system_extra(
            task,
            store,
            header=TaskHeader.AUTO,
            store_emails=TEST_EMAILS,
        )
        assert 'parallel slots are 1..3' in bundle.system_extra


class TestReadOnlySkillAudience:
    """The ads-service skill layer reaches a task prompt only on an
    install that actually has that skill installed (a stock install
    never connected a service and sees no word about one)."""

    _ADS_WORDING = (
        'amazon-ads-api',
        'ads service',
        'ads skill',
        'POST /feedback',
        'connected ads',
    )

    @staticmethod
    def _root(tmp_path: Path, *, ads: bool) -> Path:
        root = tmp_path / 'ws'
        skills = root / '.claude' / 'skills'
        (skills / 'review-collect').mkdir(parents=True)
        (skills / 'review-collect' / 'SKILL.md').write_text(
            '# Reviews\n', encoding='utf-8'
        )
        if ads:
            (skills / 'amazon-ads-api').mkdir()
            (skills / 'amazon-ads-api' / 'SKILL.md').write_text(
                '# Ads API\n', encoding='utf-8'
            )
        (skills / '.sync_meta.json').write_text(
            json.dumps({'synced_skills': ['review-collect']}),
            encoding='utf-8',
        )
        return root

    @pytest.mark.asyncio
    async def test_unbound_install_prompt_never_mentions_the_ads_service(
        self, _patch_async_session, task, store, monkeypatch, tmp_path
    ):
        root = self._root(tmp_path, ads=False)
        monkeypatch.setattr('app.task_runner_context.VIBE_SELLER_DIR', root)
        bundle = await build_system_extra(
            task, store, header=TaskHeader.AUTO, store_emails=TEST_EMAILS
        )
        prompt = bundle.system_extra
        assert 'Read-only skills: review-collect.' in prompt
        for word in self._ADS_WORDING:
            assert word not in prompt, word

    @pytest.mark.asyncio
    async def test_installed_ads_skill_is_named_in_the_prompt(
        self, _patch_async_session, task, store, monkeypatch, tmp_path
    ):
        root = self._root(tmp_path, ads=True)
        monkeypatch.setattr('app.task_runner_context.VIBE_SELLER_DIR', root)
        bundle = await build_system_extra(
            task, store, header=TaskHeader.AUTO, store_emails=TEST_EMAILS
        )
        prompt = bundle.system_extra
        assert 'Read-only skills: amazon-ads-api, review-collect.' in prompt
        assert 'ads service' in prompt
        assert 'POST /feedback' in prompt


class TestPromptConsistencyFixes:
    """The prompt texts that used to contradict each other or the code.
    Each assertion quotes the replacement that keeps one truth."""

    @staticmethod
    def _flat(text: str) -> str:
        return ' '.join(text.split())

    def test_a_needed_answer_goes_through_the_question_card(self):
        for prompt in (DESIGN_SYSTEM_PROMPT, DESIGN_SYSTEM_PROMPT_AUTO):
            flat = self._flat(prompt)
            assert (
                'a question written as plain text never reaches the user'
                not in flat
            )
            assert (
                'When you need the answer to finish the work, ask with the '
                'AskUserQuestion tool' in flat
            )
            assert 'their reply continues the task' in flat

    def test_plan_output_says_the_user_reviews_a_one_off_plan(self):
        flat = self._flat(DESIGN_SYSTEM_PROMPT)
        assert 'The plan is what the user reviews and approves' in flat
        assert 'schedule owner' not in flat

    def test_catalog_tidy_is_the_one_exception_to_other_stores_files(self):
        flat = self._flat(DESIGN_SYSTEM_PROMPT)
        assert "a store task works from its own store's" in flat
        assert (
            "an all-stores task and the server's catalog tidy span stores"
            in flat
        )
        assert (
            "Other tasks' directories and transcripts and the app's own "
            'data belong to other work' in flat
        )
        tidy = self._flat(CATALOG_TIDY_PROMPT_L2)
        assert 'You are the only run that sees every store' in tidy

    def test_store_knowledge_precedence_and_the_browser_default(self):
        flat = self._flat(DESIGN_SYSTEM_PROMPT)
        assert (
            "The user's rules in the store's knowledge (`notes.md`, "
            '`knowledge/notes.md`) take precedence' in flat
        )
        assert "The browser's safety rules" in flat
        assert 'apply whatever the source' in flat

    @pytest.mark.asyncio
    async def test_store_browser_section_is_a_default_and_email_has_a_path(
        self, _patch_async_session, task, store
    ):
        bundle = await build_system_extra(
            task, store, header=TaskHeader.AUTO, store_emails=TEST_EMAILS
        )
        flat = self._flat(bundle.system_extra)
        assert 'This BROWSER section is the default' in flat
        assert "where the store's notes or knowledge name another way" in flat
        assert 'A mailbox the email tools can read' in flat
        assert 'load the browser-harness skill first with the Skill tool' in (
            flat
        )
        assert '(`/browser-harness`)' not in flat
        assert 'the catalog (Phase 1) lists the knowledge files' in flat

    @pytest.mark.asyncio
    async def test_no_store_prompt_loads_the_skill_with_the_skill_tool(
        self, _patch_async_session, no_store_task
    ):
        bundle = await build_system_extra(
            no_store_task, None, header=TaskHeader.AUTO
        )
        flat = self._flat(bundle.system_extra)
        assert '/browser-harness' not in flat
        assert 'browser-harness skill first with the Skill tool' in flat

    @pytest.mark.asyncio
    async def test_plan_only_block_does_not_promise_fire_time_waiting(
        self, _patch_async_session, scheduled_task
    ):
        scheduled_task.is_plan_only = True
        scheduled_task.plan_mode = True
        bundle = await build_system_extra(
            scheduled_task, None, header=TaskHeader.DESIGN
        )
        flat = self._flat(bundle.system_extra)
        assert 'A scheduled fire never prompts its user' in flat
        assert 'A fire has nobody to ask either' in flat
        assert 'fire-time agents park in WAITING' not in flat

    @pytest.mark.asyncio
    async def test_all_stores_task_may_read_store_notes_and_follows_them(
        self, _patch_async_session, no_store_task
    ):
        async with _patch_async_session() as db:
            db.add(Store(id='s-notes', name='Acme A', slug='acme-a'))
            await db.commit()
        bundle = await build_system_extra(
            no_store_task, None, header=TaskHeader.AUTO
        )
        flat = self._flat(bundle.system_extra)
        assert "You may read every store's knowledge" in flat
        assert "a store's `notes.md` apply to that store's work" in flat
        assert 'email providers, admin panels' not in flat
        assert 'A mailbox the email tools can read' in flat
        assert '"Keeping knowledge correct" covers `knowledge/`' in flat
        assert 'With no `vibe_seller_set_task_result`' in flat

    @pytest.mark.asyncio
    async def test_all_stores_prompt_states_store_reading_once(
        self, _patch_async_session, no_store_task
    ):
        """The base prompt and the all-stores context are one prompt:
        what the first says about other stores must include this task."""
        async with _patch_async_session() as db:
            db.add(Store(id='s-one', name='Acme A', slug='acme-a'))
            await db.commit()
        bundle = await build_system_extra(
            no_store_task, None, header=TaskHeader.AUTO
        )
        flat = self._flat(bundle.system_extra)
        assert "You may read every store's knowledge" in flat
        assert 'an all-stores task' in flat
        assert "other stores' files" not in flat

    @pytest.mark.asyncio
    async def test_scheduled_run_is_told_nobody_answers(
        self, _patch_async_session, scheduled_task, task, store
    ):
        scheduled = await build_system_extra(
            scheduled_task, None, header=TaskHeader.AUTO
        )
        one_off = await build_system_extra(
            task, store, header=TaskHeader.AUTO, store_emails=TEST_EMAILS
        )
        flat = self._flat(scheduled.system_extra)
        assert 'nobody is watching' in flat
        assert 'works as usual' not in flat
        assert '`check_strategy: email` waits for an outside party' in flat
        assert 'the run completes instead' in flat
        assert 'nobody is watching' not in self._flat(one_off.system_extra)

    @pytest.mark.asyncio
    async def test_plan_only_says_what_a_fire_does_for_its_schedule(
        self, _patch_async_session, store
    ):
        """One block serves three schedule shapes; each must describe
        what the server does at fire time."""
        rows = {
            'one-run': {'phase_mode': 'single'},
            'per-store': {'phase_mode': 'fanout'},
            'bound': {'phase_mode': 'single', 'store_id': store.id},
        }
        async with _patch_async_session() as db:
            for sched_id, kw in rows.items():
                db.add(
                    Schedule(
                        id=sched_id,
                        title=sched_id,
                        schedule_type='days',
                        schedule_time='03:00',
                        created_by='user-1',
                        **kw,
                    )
                )
            await db.commit()
        got = {}
        for sched_id in rows:
            planner = Task(
                id=f'plan-{sched_id}',
                title='Check orders',
                store_id=rows[sched_id].get('store_id'),
                schedule_id=sched_id,
                is_plan_only=True,
                plan_mode=True,
                created_by='user-1',
            )
            bundle = await build_system_extra(
                planner,
                store if planner.store_id else None,
                header=TaskHeader.DESIGN,
                store_emails=[],
            )
            got[sched_id] = self._flat(bundle.system_extra)
        assert 'as one all-stores task' in got['one-run']
        assert 'against that store' not in got['one-run']
        assert 'sub-task notes above' in got['per-store']
        assert 'against that store' in got['bound']

    def test_prompts_name_what_the_server_accepts(self):
        flat = self._flat(DESIGN_SYSTEM_PROMPT_AUTO)
        assert 'is passed as `result_file`' in flat
        assert 'leave them to it' not in flat
        # The reorganisation note rides on both tiers' tidy.
        reorg = self._flat(CATALOG_REORG_PROMPT)
        assert 'split the ones of your tier' in reorg
        assert "the one write to knowledge/ that a store's run" in reorg

    @pytest.mark.asyncio
    async def test_tidy_runs_are_told_not_to_ask(
        self, _patch_async_session, catalog_task, catalog_l2_task, store
    ):
        for tidy_task, tidy_store in (
            (catalog_task, store),
            (catalog_l2_task, None),
        ):
            bundle = await build_system_extra(
                tidy_task, tidy_store, header=TaskHeader.AUTO
            )
            assert (
                'Nobody is watching this run, so a question would go'
                in self._flat(bundle.system_extra)
            )
        assert "below as being about this store's folder" in self._flat(
            CATALOG_TIDY_PROMPT_L3
        )

    def test_antidetect_routing_allows_for_a_login_page(self):
        flat = self._flat(DUAL_BROWSER_PROMPT)
        assert 'you never log in yourself' not in flat
        assert 'follow the login-page rules' in flat

    def test_mail_sweep_line_is_conditional_on_a_mailbox(self):
        flat = self._flat(SCHEDULED_STORE_MAIL_PROMPT)
        assert flat.startswith('- If this store has a connected mailbox')


@pytest.mark.asyncio
async def test_custom_mcp_note_follows_the_plan_and_context(
    _patch_async_session, task, store, monkeypatch
):
    """Skills and plans describe pages; the note about connected tools is
    read after them."""

    async def servers():
        return {'acme': None}

    monkeypatch.setattr('app.task_runner.load_prompt_servers', servers)
    bundle = await build_system_extra(
        task,
        store,
        header=TaskHeader.AUTO,
        store_emails=TEST_EMAILS,
        extra_context='CALLER-CONTEXT-MARK',
    )
    sys = bundle.system_extra
    assert 0 < sys.find('CALLER-CONTEXT-MARK') < sys.find('Custom MCP servers')
