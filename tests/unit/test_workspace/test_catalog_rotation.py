"""Unit tests for catalog staleness check and rotation."""

import time

import pytest

from app.prompts import CATALOG_DESC_L3
from app.workspace.knowledge_sync import KnowledgeSyncManager

pytestmark = pytest.mark.unit


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """Set up a fake workspace directory."""
    monkeypatch.setattr(
        'app.workspace.knowledge_sync.VIBE_SELLER_DIR', tmp_path
    )
    knowledge = tmp_path / 'knowledge'
    project = knowledge / 'project'
    project.mkdir(parents=True)
    stores = tmp_path / 'stores'
    stores.mkdir()
    return tmp_path


@pytest.fixture
def mgr():
    return KnowledgeSyncManager()


class TestCatalogNeedsUpdate:
    def test_missing_l2_catalog_is_stale(self, workspace, mgr):
        l2, l3 = mgr.catalog_needs_update()
        assert l2 is True

    def test_l2_up_to_date(self, workspace, mgr):
        knowledge = workspace / 'knowledge'
        (knowledge / 'notes.md').write_text('note', encoding='utf-8')
        time.sleep(0.05)
        (knowledge / 'CATALOG.md').write_text('catalog', encoding='utf-8')
        l2, _ = mgr.catalog_needs_update()
        assert l2 is False

    def test_l2_stale_when_file_newer(self, workspace, mgr):
        knowledge = workspace / 'knowledge'
        (knowledge / 'CATALOG.md').write_text('catalog', encoding='utf-8')
        time.sleep(0.05)
        (knowledge / 'notes.md').write_text('updated', encoding='utf-8')
        l2, _ = mgr.catalog_needs_update()
        assert l2 is True

    def test_l2_includes_project_files(self, workspace, mgr):
        """L2 merges L1 rows, so project/ changes make L2 stale."""
        knowledge = workspace / 'knowledge'
        (knowledge / 'CATALOG.md').write_text('catalog', encoding='utf-8')
        time.sleep(0.05)
        (knowledge / 'project' / 'new.md').write_text('new', encoding='utf-8')
        l2, _ = mgr.catalog_needs_update()
        assert l2 is True

    def test_l2_stale_when_l1_catalog_newer(self, workspace, mgr):
        """L1 CATALOG.md update (e.g. new entry) makes L2 stale."""
        knowledge = workspace / 'knowledge'
        (knowledge / 'CATALOG.md').write_text('catalog', encoding='utf-8')
        time.sleep(0.05)
        (knowledge / 'project' / 'CATALOG.md').write_text(
            'updated', encoding='utf-8'
        )
        l2, _ = mgr.catalog_needs_update()
        assert l2 is True

    def test_l2_stale_when_a_store_note_is_newer_than_its_own_catalog(
        self, workspace, mgr
    ):
        """The global run's promotion duty reads stores/: a note a
        store task learned may hold for every store. A note newer than
        THAT STORE'S OWN catalog is a fact no tidy has seen yet, so
        the global tier goes stale even when knowledge/ did not move."""
        knowledge = workspace / 'knowledge'
        store = workspace / 'stores' / 'my-store'
        store.mkdir()
        (knowledge / 'CATALOG.md').write_text('catalog', encoding='utf-8')
        (store / 'CATALOG.md').write_text('catalog', encoding='utf-8')
        time.sleep(0.05)
        (store / 'browser-tips.md').write_text(
            'a platform fact', encoding='utf-8'
        )
        l2, _ = mgr.catalog_needs_update()
        assert l2 is True

    def test_l2_not_stale_when_the_note_was_already_tidied(
        self, workspace, mgr
    ):
        """The L3 tidy writes its catalog AFTER its notes, so its own
        edits never re-trigger the global run (an mtime-of-stores rule
        would fire it nightly forever)."""
        knowledge = workspace / 'knowledge'
        store = workspace / 'stores' / 'my-store'
        store.mkdir()
        (knowledge / 'CATALOG.md').write_text('catalog', encoding='utf-8')
        (store / 'browser-tips.md').write_text(
            'a platform fact', encoding='utf-8'
        )
        time.sleep(0.05)
        (store / 'CATALOG.md').write_text('catalog', encoding='utf-8')
        l2, _ = mgr.catalog_needs_update()
        assert l2 is False

    def test_l2_stale_when_a_store_was_never_tidied(self, workspace, mgr):
        """A store with notes but no catalog has never been seen by
        any tidy — the global run must look at it."""
        knowledge = workspace / 'knowledge'
        store = workspace / 'stores' / 'my-store'
        store.mkdir()
        (knowledge / 'CATALOG.md').write_text('catalog', encoding='utf-8')
        (store / 'notes.md').write_text('note', encoding='utf-8')
        l2, _ = mgr.catalog_needs_update()
        assert l2 is True

    def test_l2_not_stale_when_only_catalogs_and_machine_files_moved(
        self, workspace, mgr
    ):
        """Every store run rewrites its own CATALOG.md and the server
        rewrites metadata.json after every store task; neither is a
        note, so neither may make the global tier stale."""
        knowledge = workspace / 'knowledge'
        store = workspace / 'stores' / 'my-store'
        store.mkdir()
        (store / 'notes.md').write_text('unchanged note', encoding='utf-8')
        (knowledge / 'CATALOG.md').write_text('catalog', encoding='utf-8')
        (store / 'CATALOG.md').write_text('catalog', encoding='utf-8')
        time.sleep(0.05)
        (store / 'metadata.json').write_text('{}', encoding='utf-8')
        other = workspace / 'stores' / 'other'
        other.mkdir()
        (other / 'CATALOG.md').write_text('c', encoding='utf-8')
        l2, _ = mgr.catalog_needs_update()
        assert l2 is False

    def test_l3_not_stale_when_l2_was_rebuilt_with_identical_rows(
        self, workspace, mgr
    ):
        """The L2 rows are carried by code, so a rebuilt shared catalog
        with identical rows fires no store runs — content, not mtime
        (the mtime rule fired every store every time the global run
        touched knowledge/CATALOG.md)."""
        knowledge = workspace / 'knowledge'
        store = workspace / 'stores' / 'my-store'
        store.mkdir()
        rows = (
            '| File | Relevance | Summary |\n|---|---|---|\n'
            '| knowledge/notes.md | amazon | Shared |\n'
        )
        (store / 'CATALOG.md').write_text(
            rows + '| stores/my-store/notes.md |  | Own |\n', encoding='utf-8'
        )
        time.sleep(0.05)
        (knowledge / 'CATALOG.md').write_text(rows, encoding='utf-8')
        _, l3 = mgr.catalog_needs_update('my-store')
        assert l3 is False

    def test_l3_stale_when_an_l2_row_changed(self, workspace, mgr):
        """A changed Summary in the shared catalog is a changed row:
        every store catalog must carry it verbatim."""
        knowledge = workspace / 'knowledge'
        store = workspace / 'stores' / 'my-store'
        store.mkdir()
        (store / 'CATALOG.md').write_text(
            '| File | Relevance | Summary |\n|---|---|---|\n'
            '| knowledge/notes.md | amazon | Shared |\n'
            '| stores/my-store/notes.md |  | Own |\n',
            encoding='utf-8',
        )
        time.sleep(0.05)
        (knowledge / 'CATALOG.md').write_text(
            '| File | Relevance | Summary |\n|---|---|---|\n'
            '| knowledge/notes.md | amazon | Shared, reworded |\n',
            encoding='utf-8',
        )
        _, l3 = mgr.catalog_needs_update('my-store')
        assert l3 is True

    def test_l3_stale_when_a_catalog_is_unparseable(self, workspace, mgr):
        """Neither catalog readable as a table: the safe answer is to
        run (the store rebuilds its catalog by code)."""
        knowledge = workspace / 'knowledge'
        store = workspace / 'stores' / 'my-store'
        store.mkdir()
        (store / 'CATALOG.md').write_text('not a table', encoding='utf-8')
        time.sleep(0.05)
        (knowledge / 'CATALOG.md').write_text(
            'also not a table', encoding='utf-8'
        )
        _, l3 = mgr.catalog_needs_update('my-store')
        assert l3 is True

    def test_missing_l3_catalog_is_stale(self, workspace, mgr):
        store = workspace / 'stores' / 'my-store'
        store.mkdir()
        (store / 'STORE.md').write_text('store', encoding='utf-8')
        _, l3 = mgr.catalog_needs_update('my-store')
        assert l3 is True

    def test_l3_up_to_date(self, workspace, mgr):
        store = workspace / 'stores' / 'my-store'
        store.mkdir()
        (store / 'STORE.md').write_text('store', encoding='utf-8')
        time.sleep(0.05)
        (store / 'CATALOG.md').write_text('catalog', encoding='utf-8')
        _, l3 = mgr.catalog_needs_update('my-store')
        assert l3 is False

    def test_l3_stale_when_file_newer(self, workspace, mgr):
        store = workspace / 'stores' / 'my-store'
        store.mkdir()
        (store / 'CATALOG.md').write_text('catalog', encoding='utf-8')
        time.sleep(0.05)
        (store / 'notes.md').write_text('updated', encoding='utf-8')
        _, l3 = mgr.catalog_needs_update('my-store')
        assert l3 is True

    def test_l3_stale_when_l2_newer(self, workspace, mgr):
        """L3 carries the L2 rows, so a shared catalog whose rows
        changed makes L3 stale (here: unparseable content — the safe
        answer is to run)."""
        knowledge = workspace / 'knowledge'
        store = workspace / 'stores' / 'my-store'
        store.mkdir()
        (store / 'CATALOG.md').write_text('catalog', encoding='utf-8')
        time.sleep(0.05)
        (knowledge / 'CATALOG.md').write_text('updated l2', encoding='utf-8')
        _, l3 = mgr.catalog_needs_update('my-store')
        assert l3 is True

    def test_no_store_returns_false_l3(self, workspace, mgr):
        _, l3 = mgr.catalog_needs_update(None)
        assert l3 is False


class TestRotateCatalogs:
    def test_rotate_deletes_and_saves_content(self, workspace):
        knowledge = workspace / 'knowledge'
        store = workspace / 'stores' / 'my-store'
        store.mkdir()
        (knowledge / 'CATALOG.md').write_text('l2 content', encoding='utf-8')
        (store / 'CATALOG.md').write_text('l3 content', encoding='utf-8')

        saved = KnowledgeSyncManager.rotate_catalogs('my-store')

        assert 'l2' in saved
        assert 'l3' in saved
        # Files removed — agent can't see them
        assert not (knowledge / 'CATALOG.md').exists()
        assert not (store / 'CATALOG.md').exists()
        # Content kept on disk, outside the agent's tree
        assert saved['l2'][1].read_text(encoding='utf-8') == 'l2 content'
        assert saved['l3'][1].read_text(encoding='utf-8') == 'l3 content'

    def test_rotate_no_catalog_is_noop(self, workspace):
        saved = KnowledgeSyncManager.rotate_catalogs('no-store')
        assert saved == {}

    def test_rotate_skips_l2_when_not_stale(self, workspace):
        """Only L3 stale → L2 catalog must survive."""
        knowledge = workspace / 'knowledge'
        store = workspace / 'stores' / 'my-store'
        store.mkdir()
        (knowledge / 'CATALOG.md').write_text('l2 content', encoding='utf-8')
        (store / 'CATALOG.md').write_text('l3 content', encoding='utf-8')

        saved = KnowledgeSyncManager.rotate_catalogs(
            'my-store',
            l2_stale=False,
            l3_stale=True,
        )

        assert 'l2' not in saved
        assert 'l3' in saved
        assert (knowledge / 'CATALOG.md').exists()
        assert not (store / 'CATALOG.md').exists()

    def test_rotate_skips_l3_when_not_stale(self, workspace):
        """Only L2 stale → L3 catalog must survive."""
        knowledge = workspace / 'knowledge'
        store = workspace / 'stores' / 'my-store'
        store.mkdir()
        (knowledge / 'CATALOG.md').write_text('l2 content', encoding='utf-8')
        (store / 'CATALOG.md').write_text('l3 content', encoding='utf-8')

        saved = KnowledgeSyncManager.rotate_catalogs(
            'my-store',
            l2_stale=True,
            l3_stale=False,
        )

        assert 'l2' in saved
        assert 'l3' not in saved
        assert not (knowledge / 'CATALOG.md').exists()
        assert (store / 'CATALOG.md').exists()


class TestRestoreCatalogs:
    def test_restore_writes_content_back(self, workspace):
        knowledge = workspace / 'knowledge'
        (knowledge / 'CATALOG.md').write_text(
            'original content', encoding='utf-8'
        )
        saved = KnowledgeSyncManager.rotate_catalogs(
            None, l2_stale=True, l3_stale=False
        )
        KnowledgeSyncManager.restore_catalogs(saved)
        assert (knowledge / 'CATALOG.md').read_text(
            encoding='utf-8'
        ) == 'original content'

    def test_restore_skips_if_new_exists(self, workspace):
        """Don't overwrite a catalog the agent wrote."""
        knowledge = workspace / 'knowledge'
        cat = knowledge / 'CATALOG.md'
        cat.write_text('old content', encoding='utf-8')
        saved = KnowledgeSyncManager.rotate_catalogs(
            None, l2_stale=True, l3_stale=False
        )
        cat.write_text('agent wrote this', encoding='utf-8')
        KnowledgeSyncManager.restore_catalogs(saved)
        assert cat.read_text(encoding='utf-8') == 'agent wrote this'


class TestCatalogDescContracts:
    """Prompt templates must contain correct placeholders."""

    def test_l3_desc_contains_slug_placeholder(self):
        assert '<slug>' in CATALOG_DESC_L3

    def test_l3_desc_slug_is_replaceable(self):
        rendered = CATALOG_DESC_L3.replace('<slug>', 'my-store')
        assert '<slug>' not in rendered
        assert 'stores/my-store/' in rendered

    def test_l3_desc_classifier_is_default_by_name_final_by_writer(self):
        """Ordinary files are classified by NAME (a filename rule
        never needs the agent to judge content); only the run-output
        name shapes open a file before skipping, and an existing row
        is a declaration the sync must not silently revoke.

        Regression guards kept: e2e test_catalog_sync_and_agent_usage
        failed when the agent excluded `notes.md` because its content
        "looked minimal" — the default INCLUDE list (and the server's
        missing-row error) still make that impossible; what changed
        is the OTHER direction: an ALL_CAPS name used to make a file
        uncatalogable no matter what its writer intended (a user's
        PROMO_RULES.md is knowledge), so the gate now honours a row
        and the prompt tells the agent to look before skipping and to
        keep rows that already exist.
        """
        assert 'BY DEFAULT' in CATALOG_DESC_L3.upper()

        # Explicit INCLUDE pattern listing — agent should not have to
        # infer it from prose.
        assert 'INCLUDE' in CATALOG_DESC_L3
        for example in (
            'notes.md',
            'browser-tips.md',
            'logistics.md',
            'STORE.md',
        ):
            assert example in CATALOG_DESC_L3, (
                f'INCLUDE example missing: {example}'
            )

        # Machine files never get a row (the server wrote them).
        for example in ('metadata.json', '.lock', '.cache'):
            assert example in CATALOG_DESC_L3, (
                f'machine-file example missing: {example}'
            )

        # Run-output names: default skip, look before deciding, keep
        # existing declarations.
        for example in ('_PLAN_', '_REPORT_', 'YYYY-MM-DD'):
            assert example in CATALOG_DESC_L3, (
                f'run-output example missing: {example}'
            )
        body = CATALOG_DESC_L3.lower()
        assert 'open it before' in body, 'name must not final-skip'
        assert 'already carries a row' in body, (
            'existing rows are declarations the sync must keep'
        )
        assert 'PROMO_RULES.md' in CATALOG_DESC_L3

        # Anti-pattern guard: the prompt must NOT say "decide if it's
        # transferable / procedural / actionable" — that's content
        # judgment language for ORDINARY files. Lowercased to catch
        # any casing.
        forbidden = [
            'transferable across runs',
            'is this **l3 knowledge**',
        ]
        for phrase in forbidden:
            assert phrase not in body, (
                f'Content-judgment phrase resurfaced: {phrase!r} — '
                'the default classifier must stay a name rule.'
            )

        # Empty/stub files must still be included with a placeholder,
        # not dropped.
        assert 'stub' in body or 'empty' in body
        assert 'accumulates here' in body or 'knowledge accumulates' in body


class TestCleanupBackups:
    def test_cleanup_drops_the_backup(self, workspace):
        """A completed run's backup is removed from disk."""
        knowledge = workspace / 'knowledge'
        (knowledge / 'CATALOG.md').write_text('content', encoding='utf-8')
        saved = KnowledgeSyncManager.rotate_catalogs(
            None, l2_stale=True, l3_stale=False
        )
        backup = saved['l2'][1]
        assert backup.exists()
        KnowledgeSyncManager.cleanup_catalog_backups(saved)
        assert not backup.exists()
