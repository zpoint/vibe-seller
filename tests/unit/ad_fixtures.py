"""Builders for ad-gate tests: a task dir, its declaration and TSVs.

All figures are round and invented; ids follow the repo's placeholder
shapes (``A1234567`` campaigns, ``acme`` store).
"""

from __future__ import annotations

import json
from pathlib import Path

from app import ads_store_tables
from app.ai.stop_gates import ad_changes
from app.ai.stop_gates.ad_tables import (
    CAMPAIGN_COLUMNS,
    CHANGE_COLUMNS,
    CHANGE_LOG_COLUMNS,
    EXECUTION_COLUMNS,
    STORE_TARGET_COLUMNS,
    STORE_TERM_COLUMNS,
    TASK_TARGET_COLUMNS,
    TASK_TERM_COLUMNS,
)
from app.config import VIBE_SELLER_DIR


def write_tsv(path: Path, columns, rows: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ['\t'.join(columns)]
    lines += ['\t'.join(str(r.get(c, '')) for c in columns) for r in rows]
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return path


class AdTask:
    """One task's workspace, with helpers to write its ad artefacts.

    The task-dir tables (``TARGETS.tsv`` / ``SEARCH_TERMS.tsv``) are
    cumulative across ``drill`` calls — one file per run. The store
    tables are what a previous ``vibe_seller_sync_ad_tables`` would
    have landed; a test writes them directly.
    """

    def __init__(self, task_id: str, monkeypatch):
        self.id = task_id
        self.slug = f'acme-{task_id}'
        self.dir = VIBE_SELLER_DIR / 'tasks' / task_id
        self.dir.mkdir(parents=True, exist_ok=True)
        self.children: list[str] = []
        # The gates read the task's store slug through this import;
        # unit tests have no DB row to look it up in.
        monkeypatch.setattr(ad_changes, 'store_slug_for', lambda _t: self.slug)
        monkeypatch.setattr(ad_changes, 'parent_task_id', lambda _t: None)
        monkeypatch.setattr(
            ad_changes,
            'child_task_ids',
            lambda t: tuple(self.children) if t == task_id else (),
        )
        self._target_rows: list[dict] = []
        self._term_rows: list[dict] = []

    def execution_child(self, rows: list[dict]) -> Path:
        """A task this one spawned, and the log it executed under.

        The audit that approves and the execution that applies are
        separate tasks: the child writes EXECUTION_LOG.tsv in its own
        dir.
        """
        child = f'{self.id}-exec'
        self.children.append(child)
        return write_tsv(
            VIBE_SELLER_DIR / 'tasks' / child / 'EXECUTION_LOG.tsv',
            EXECUTION_COLUMNS,
            rows,
        )

    def declare(self, kind: str, scope: dict | None = None) -> None:
        (self.dir / 'AD_TASK.json').write_text(
            json.dumps({'kind': kind, 'scope': scope or {}}), encoding='utf-8'
        )

    def targets(self, combos: list[tuple[str, str]]) -> None:
        (self.dir / 'AUDIT_TARGETS.json').write_text(
            json.dumps({
                'combos': [{'platform': p, 'country': c} for p, c in combos],
                'slug': self.slug,
            }),
            encoding='utf-8',
        )

    def changes(self, rows: list[dict]) -> Path:
        return write_tsv(self.dir / 'CHANGES.tsv', CHANGE_COLUMNS, rows)

    def execution(self, rows: list[dict]) -> Path:
        return write_tsv(
            self.dir / 'EXECUTION_LOG.tsv', EXECUTION_COLUMNS, rows
        )

    def campaigns(self, rows: list[dict]) -> Path:
        return write_tsv(self.dir / 'CAMPAIGNS.tsv', CAMPAIGN_COLUMNS, rows)

    def store_ads_dir(self) -> Path:
        return VIBE_SELLER_DIR / 'store-data' / self.slug / 'ads'

    def drill(
        self,
        campaign_id: str,
        targeting: list[dict],
        terms: list[dict],
        platform: str = 'amazon',
        country: str = 'SA',
    ) -> tuple[Path, Path]:
        """Add one campaign's rows to this run's two task-dir tables."""
        locate = {'platform': platform, 'country': country}
        self._target_rows += [
            {**locate, 'campaign_id': campaign_id, **r} for r in targeting
        ]
        self._term_rows += [
            {**locate, 'campaign_id': campaign_id, **r} for r in terms
        ]
        return write_tsv(
            self.dir / 'TARGETS.tsv', TASK_TARGET_COLUMNS, self._target_rows
        ), write_tsv(
            self.dir / 'SEARCH_TERMS.tsv', TASK_TERM_COLUMNS, self._term_rows
        )

    def store_targets(self, rows: list[dict]) -> Path:
        """The store's TARGETS.tsv, as a previous sync would leave it."""
        return write_tsv(
            self.store_ads_dir() / 'TARGETS.tsv', STORE_TARGET_COLUMNS, rows
        )

    def store_terms(self, rows: list[dict]) -> Path:
        return write_tsv(
            self.store_ads_dir() / 'SEARCH_TERMS.tsv', STORE_TERM_COLUMNS, rows
        )

    def store_change_log(self, rows: list[dict]) -> Path:
        """The store's CHANGE_LOG.tsv, as a previous sync would leave it."""
        return write_tsv(
            self.store_ads_dir() / 'CHANGE_LOG.tsv', CHANGE_LOG_COLUMNS, rows
        )

    def sync(self):
        """What the agent's ``vibe_seller_sync_ad_tables`` call lands."""
        return ads_store_tables.sync_task(self.id, self.slug)

    def applied(self, **kw) -> dict:
        """One CHANGE_LOG row: a change a previous run made."""
        row = {
            'campaign_id': 'A1234567',
            'ad_group': 'g1',
            'target': 'widget',
            'match_type': 'exact',
            'action': 'raise',
            'from_bid': '1.00',
            'to_bid': '1.20',
            'applied_at': '2026-01-01T00:00:00+00:00',
            'task_id': f'{self.id}-old',
        }
        row.update({k: str(v) for k, v in kw.items()})
        return row


def change(**kw) -> dict:
    row = {
        'platform': 'amazon',
        'country': 'SA',
        'campaign_id': 'A1234567',
        'ad_group': 'g1',
        'target': 'widget',
        'match_type': 'exact',
        'action': 'raise',
        'current_bid': '1.00',
        'target_bid': '1.20',
        'acos': '40',
        'roas': '2.5',
        'cpc': '0.80',
        'reason': 'converting',
    }
    row.update({k: str(v) for k, v in kw.items()})
    return row
