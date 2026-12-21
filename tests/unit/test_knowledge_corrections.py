"""Corrections to shipped content, the agent's delete rule, and the
catalog backup that outlives a server restart.

- ``corrections``: one correction file per read-only skill (built-in,
  or the ads skill the ads service delivers) or ``knowledge/project/``
  file, at a path only the module computes; a name with no shipped
  target is refused; a target that changed after the last global tidy
  names its correction for re-checking.
- ``agent_files.delete_error``: an agent deletes one knowledge file,
  never a system file, a directory's worth of run data, or shipped
  knowledge.
- ``knowledge_sync`` catalog rotation: the old catalog is kept on disk
  and comes back after a failed run or an interrupted server.
"""

import json
import os
from pathlib import Path

import pytest

from app.workspace import (
    agent_files,
    corrections,
    knowledge_sync as knowledge_sync_module,
)
from app.workspace.knowledge_sync import knowledge_sync

pytestmark = pytest.mark.unit


def _install(root: Path) -> None:
    skills = root / '.claude' / 'skills'
    (skills / 'review-collect').mkdir(parents=True)
    (skills / 'review-collect' / 'SKILL.md').write_text(
        '# Reviews\n', encoding='utf-8'
    )
    (skills / 'my-own').mkdir()
    (skills / 'my-own' / 'SKILL.md').write_text('# Mine\n', encoding='utf-8')
    (skills / 'amazon-ads-api').mkdir()
    (skills / 'amazon-ads-api' / 'SKILL.md').write_text(
        '# Ads API\n', encoding='utf-8'
    )
    (skills / '.sync_meta.json').write_text(
        json.dumps({'synced_skills': ['review-collect']}), encoding='utf-8'
    )
    project = root / 'knowledge' / 'project' / 'common'
    project.mkdir(parents=True)
    (project / 'ziniao-browser.md').write_text('# Ziniao\n', encoding='utf-8')
    (root / 'knowledge' / 'project' / 'CATALOG.md').write_text(
        '|x|\n', encoding='utf-8'
    )


class TestMapping:
    def test_one_file_per_shipped_target(self, tmp_path):
        _install(tmp_path)
        assert corrections.targets(tmp_path) == {
            'knowledge/skills/review-collect.md': (
                tmp_path / '.claude' / 'skills' / 'review-collect'
            ),
            # The ads skill is delivered by the ads service, not synced
            # — read-only all the same, so it takes a correction too.
            'knowledge/skills/amazon-ads-api.md': (
                tmp_path / '.claude' / 'skills' / 'amazon-ads-api'
            ),
            'knowledge/skills/project-common-ziniao-browser.md': (
                tmp_path / 'knowledge/project/common/ziniao-browser.md'
            ),
        }

    def test_a_name_with_no_shipped_target_is_refused(self, tmp_path):
        _install(tmp_path)
        assert (
            corrections.name_error(
                tmp_path, 'knowledge/skills/review-collect.md'
            )
            is None
        )
        err = corrections.name_error(tmp_path, 'knowledge/skills/reviews.md')
        assert err and 'review-collect' in err
        # The ads skill's correction names a shipped target too.
        assert (
            corrections.name_error(
                tmp_path, 'knowledge/skills/amazon-ads-api.md'
            )
            is None
        )
        # A user skill is fixed in place, not corrected beside it.
        assert corrections.name_error(tmp_path, 'knowledge/skills/my-own.md')
        # Anything outside knowledge/skills/ is not a correction file.
        assert corrections.name_error(tmp_path, 'knowledge/amazon.md') is None

    def test_an_uninstalled_ads_skill_has_no_correction_target(self, tmp_path):
        """A correction maps only to a read-only skill installed here:
        an install with no ads skill is never offered or told about one."""
        skills = tmp_path / '.claude' / 'skills'
        (skills / 'review-collect').mkdir(parents=True)
        (skills / 'review-collect' / 'SKILL.md').write_text(
            '# Reviews\n', encoding='utf-8'
        )
        (skills / '.sync_meta.json').write_text(
            json.dumps({'synced_skills': ['review-collect']}),
            encoding='utf-8',
        )
        assert corrections.targets(tmp_path) == {
            'knowledge/skills/review-collect.md': (
                tmp_path / '.claude' / 'skills' / 'review-collect'
            )
        }
        err = corrections.name_error(
            tmp_path, 'knowledge/skills/amazon-ads-api.md'
        )
        assert err
        assert 'ads service' not in err
        assert 'ads skill' not in err
        _named, _, listed = err.partition('names no read-only skill')
        assert 'amazon-ads-api' not in listed
        assert 'read-only skills: review-collect.' in listed.lower()

    def test_a_changed_target_names_its_correction(self, tmp_path):
        """By content: a sync that keeps the source's old mtimes must still
        flag a skill whose text changed (observed: rsync'd skills kept old
        mtimes and the correction was never re-checked)."""
        _install(tmp_path)
        fix = tmp_path / 'knowledge/skills/review-collect.md'
        fix.parent.mkdir(parents=True)
        fix.write_text(
            '- The skill says X; the page shows Y.\n', encoding='utf-8'
        )
        skill_md = tmp_path / '.claude/skills/review-collect/SKILL.md'
        # Never checked yet: a new correction is not "changed".
        assert corrections.changed_targets(tmp_path) == []
        corrections.record_checked(tmp_path)
        assert corrections.changed_targets(tmp_path) == []
        os.utime(skill_md, (1000, 1000))  # same text, older mtime
        assert corrections.changed_targets(tmp_path) == []
        skill_md.write_text(
            '# Reviews\n\nLoads 10 reviews per click.\n', encoding='utf-8'
        )
        os.utime(skill_md, (1000, 1000))  # new text, OLD mtime
        assert corrections.changed_targets(tmp_path) == [
            'knowledge/skills/review-collect.md'
        ]
        corrections.record_checked(tmp_path)
        assert corrections.changed_targets(tmp_path) == []


class TestAgentDelete:
    def test_a_topic_file_may_go(self):
        assert agent_files.delete_error('stores/acme/old-topic.md') is None
        assert agent_files.delete_error('knowledge/amazon-reports.md') is None

    def test_system_files_never_go(self):
        for path in (
            'stores/acme/notes.md',
            'stores/acme/STORE.md',
            'stores/acme/CATALOG.md',
            'stores/acme/logistics.md',
            'stores/acme/metadata.json',
            'knowledge/notes.md',
            'knowledge/CATALOG.md',
        ):
            assert agent_files.delete_error(path), path

    def test_nothing_outside_knowledge_goes(self):
        for path in (
            'knowledge/project/common/ziniao-browser.md',
            'store-data/acme/ads/TARGETS.tsv',
            '.claude/skills/my-own/SKILL.md',
            'data/vibe_seller.db',
            'stores/../data/vibe_seller.db',
        ):
            assert agent_files.delete_error(path), path


class TestCatalogBackup:
    @pytest.fixture
    def root(self, tmp_path, monkeypatch):
        monkeypatch.setattr(knowledge_sync_module, 'VIBE_SELLER_DIR', tmp_path)
        (tmp_path / 'knowledge').mkdir()
        (tmp_path / 'knowledge' / 'CATALOG.md').write_text(
            '| old |\n', encoding='utf-8'
        )
        return tmp_path

    def test_a_failed_run_puts_the_catalog_back(self, root):
        saved = knowledge_sync.rotate_catalogs(
            None, l2_stale=True, l3_stale=False, task_id='t1'
        )
        cat = root / 'knowledge' / 'CATALOG.md'
        assert not cat.exists()
        knowledge_sync.restore_catalogs(saved)
        assert cat.read_text(encoding='utf-8') == '| old |\n'
        assert not (root / 'data' / 'catalog-backups' / 't1').exists()

    def test_a_completed_run_drops_the_backup(self, root):
        saved = knowledge_sync.rotate_catalogs(
            None, l2_stale=True, l3_stale=False, task_id='t1'
        )
        (root / 'knowledge' / 'CATALOG.md').write_text(
            '| new |\n', encoding='utf-8'
        )
        knowledge_sync.cleanup_catalog_backups(saved)
        assert (root / 'knowledge' / 'CATALOG.md').read_text(
            encoding='utf-8'
        ) == '| new |\n'
        assert not (root / 'data' / 'catalog-backups' / 't1').exists()

    def test_a_server_stopped_mid_run_gets_it_back_at_boot(self, root):
        """The backup used to live in memory: a restart lost it, and every
        task until the next successful sync ran with no catalog."""
        knowledge_sync.rotate_catalogs(
            None, l2_stale=True, l3_stale=False, task_id='t1'
        )
        # ...the process dies here; the next boot:
        restored = knowledge_sync.restore_orphaned_catalogs()
        assert restored == [root / 'knowledge' / 'CATALOG.md']
        assert (root / 'knowledge' / 'CATALOG.md').read_text(
            encoding='utf-8'
        ) == '| old |\n'
        assert not list((root / 'data' / 'catalog-backups').iterdir())

    def test_a_rebuilt_catalog_is_not_overwritten_at_boot(self, root):
        knowledge_sync.rotate_catalogs(
            None, l2_stale=True, l3_stale=False, task_id='t1'
        )
        (root / 'knowledge' / 'CATALOG.md').write_text(
            '| new |\n', encoding='utf-8'
        )
        assert knowledge_sync.restore_orphaned_catalogs() == []
        assert (root / 'knowledge' / 'CATALOG.md').read_text(
            encoding='utf-8'
        ) == '| new |\n'
