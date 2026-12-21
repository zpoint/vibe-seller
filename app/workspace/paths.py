"""Which workspace paths a caller may reach — the confinement policy.

Split out of ``app/workspace/manager.py`` (which had grown past the
repo's 800-line limit) because it is a POLICY of its own, not a
mechanism of the manager: three rules, one place, each with the
reasoning that makes it auditable.

1. **Containment** (:meth:`WorkspacePaths.safe_path`) — a workspace
   path must RESOLVE inside the workspace root. The check is
   ``is_relative_to`` on the resolved pair, never a string-prefix
   comparison: a prefix check accepts any sibling that shares the
   root's name (``<root>-evil``), and ``resolve()`` is what makes a
   symlink planted under ``knowledge/`` point somewhere honest.

2. **The skills branch** (:meth:`WorkspacePaths.resolve_file`) — a
   skill directory may be a SYMLINK to a maintainer-installed skill
   outside the workspace; that is an explicitly supported feature
   (it is why this branch is lax at all). But the skills tree is also
   writable by task agents (bash can create a symlink there even
   where it cannot write files), so the lax branch is NOT
   unconditional: for a caller authenticated with an API token (an
   external agent — the credential class every hosted surface keys
   on), the resolved path must still sit under the workspace root,
   exactly like :meth:`safe_path`. A session/no-auth caller is the
   UI's own viewer; a token caller reading through a planted symlink
   to anywhere on the host (the SQLite DB included) is an escape,
   not a feature.

3. **Read-only L1 knowledge** (:meth:`WorkspacePaths.reject_l1_write`)
   — ``knowledge/project/`` is synced from the shared repo; writing
   it locally would be overwritten at the next sync, so it is
   refused.

4. **The store ad tables** (:meth:`WorkspacePaths.reject_ads_write`)
   — ``store-data/<slug>/ads/`` holds EXACTLY the three server-written
   tables (``app.ads_store_tables``); anything else there would grow
   the unbounded file pile this layout replaced, so a write through
   the workspace is refused and the agent is pointed at the sync
   tool. The sync and the one-time migration write that dir directly,
   never through here.

5. **Managed skills** (:meth:`WorkspacePaths.reject_managed_skill_write`)
   — a managed skill's directory (``app.workspace.managed_skills``)
   is owned by the skill sync or the ads service and replaced on the
   next one, so the generic file tools must not write it any more than
   ``vibe_seller_edit_skill`` may. The skills root and
   ``.sync_meta.json`` — the record of which skills are built-in —
   are covered by the same rule: the definition of the set is not
   editable by the tools it restrains.

The manager keeps its method names (``_safe_path``, ``resolve_file``,
``_reject_l1_write``) as thin delegations, so every existing import
site — ``routers/workspace.py`` passes ``workspace_manager.resolve_file``
as a callable, ``catalog_validation`` reads through it — keeps
working unchanged.
"""

from pathlib import Path

from app.workspace import managed_skills
from app.workspace.actor import current_actor


class WorkspacePaths:
    """The confinement policy for one workspace root."""

    def __init__(self, root: Path):
        self.root = root

    def safe_path(self, rel_path: str) -> Path:
        """Resolve *rel_path* and require it to sit inside the root.

        Containment is ``is_relative_to`` on the RESOLVED pair — the
        pattern ``routers/tasks_files.py`` uses — never a string-prefix
        comparison: a prefix check accepts any sibling that shares the
        root's name (``<root>-evil``), and ``resolve()`` is what makes
        a symlink planted under knowledge/ point somewhere honest.
        """
        resolved = (self.root / rel_path).resolve()
        if not self.under_root(resolved):
            raise ValueError(f'Path traversal not allowed: {rel_path}')
        return resolved

    def resolve_file(self, rel_path: str) -> Path:
        """The absolute path of an existing workspace file.

        Skill paths (``.claude/skills/<slug>``) follow symlinks so
        maintainer-installed external skills (a hand-placed ``ln -s``)
        stay viewable in the web UI — an explicitly supported feature,
        and the reason this branch is lax at all. But the skills tree
        is also writable by task agents (bash can create a symlink
        there even where it cannot write files), so the lax branch is
        NOT unconditional: for a caller authenticated with an API
        token (an external agent — the credential class every hosted
        surface keys on), the resolved path must still sit under the
        workspace root, exactly like :meth:`safe_path`. A
        session/no-auth caller is the UI's own viewer; a token caller
        reading through a planted symlink to anywhere on the host
        (the SQLite DB included) is an escape, not a feature.
        """
        p = Path(rel_path)
        if p.parts[:2] == ('.claude', 'skills'):
            if p.is_absolute() or any(part == '..' for part in p.parts):
                raise ValueError(f'Path traversal not allowed: {rel_path}')
            file_path = self.root / p
            if self.is_api_token_caller() and not self.under_root(file_path):
                raise ValueError(f'Path traversal not allowed: {rel_path}')
        else:
            file_path = self.safe_path(rel_path)
        if not file_path.is_file():
            raise FileNotFoundError(f'File not found: {rel_path}')
        return file_path

    def reject_l1_write(self, rel_path: str) -> None:
        """Raise if *rel_path* targets read-only L1 knowledge."""
        resolved = self.safe_path(rel_path)
        try:
            resolved.relative_to(self.root.resolve() / 'knowledge' / 'project')
        except ValueError:
            return  # Not under knowledge/project/ — allowed
        raise ValueError(
            f'Cannot modify read-only L1 path: {rel_path}. '
            'Write to knowledge/ (L2) or '
            'stores/<slug>/ (L3).'
        )

    def reject_ads_write(self, rel_path: str) -> None:
        """Raise if *rel_path* targets the store ad tables dir.

        ``store-data/<slug>/ads/`` is server-owned: only
        ``vibe_seller_sync_ad_tables`` writes it. Decided on the
        RESOLVED target (containment-checked first, symlinks followed)
        relative to the resolved root, so no spelling of the request —
        ``./`` prefixes, ``a/../`` traversals, doubled separators,
        improvised casing, a symlink pointing into the dir — slips
        past. The resolved first components are matched
        case-insensitively — Linux does not fold case, and an
        agent-invented casing would otherwise create a parallel tree.
        """
        resolved = self.safe_path(rel_path)
        try:
            parts = resolved.relative_to(self.root.resolve()).parts
        except ValueError:
            return  # Outside the root: containment's refusal, not ours.
        if (
            len(parts) >= 3
            and parts[0].lower() == 'store-data'
            and parts[2].lower() == 'ads'
        ):
            raise ValueError(
                f'{rel_path}: store-data/<slug>/ads/ holds only the '
                'server-written ad tables (TARGETS.tsv, SEARCH_TERMS.tsv, '
                "CHANGE_LOG.tsv). Write this run's TARGETS.tsv / "
                'SEARCH_TERMS.tsv / EXECUTION_LOG.tsv in your task dir '
                'and call vibe_seller_sync_ad_tables.'
            )

    def reject_managed_skill_write(self, rel_path: str) -> None:
        """Raise if *rel_path* targets a managed (read-only) skill.

        Decided on the RESOLVED target relative to the resolved root,
        so no spelling, ``./`` prefix or symlink slips past — the same
        discipline as :meth:`reject_ads_write`. Covers
        ``.claude/skills/<slug>/...`` for every managed slug, the
        skills root itself, and ``.claude/skills/.sync_meta.json``.
        """
        resolved = self.safe_path(rel_path)
        try:
            raw = resolved.relative_to(self.root.resolve()).parts
        except ValueError:
            return  # Outside the root: containment's refusal, not ours.
        parts = tuple(p.lower() for p in raw)
        if parts[:2] != ('.claude', 'skills'):
            return
        if len(parts) == 2:
            raise ValueError(
                f'Cannot modify {rel_path}: the skills tree holds '
                'read-only skills. Change one user skill file at a '
                'time.'
            )
        if parts[2] == managed_skills.SYNC_META:
            raise ValueError(
                f'Cannot modify {rel_path}: .claude/skills/'
                f'{managed_skills.SYNC_META} records which skills are '
                'built-in; only the skill sync writes it.'
            )
        reason = managed_skills.refusal(self.root, parts[2])
        if reason:
            raise ValueError(f'Cannot modify {rel_path}: {reason}')

    def under_root(self, candidate: Path) -> bool:
        """Whether *candidate* (resolved) sits inside the workspace."""
        return candidate.resolve().is_relative_to(self.root.resolve())

    def is_api_token_caller(self) -> bool:
        """Whether an API-token caller's request is on the stack.

        The same signal ``_auto_commit`` attributes commits by
        (``app.workspace.actor``): set by ``get_current_user`` for
        HTTP callers, cleared by the task-pipeline entry points, and
        absent for internal (non-request) callers — so the lax skills
        branch keeps working for the UI and for background jobs while
        refusing the external-agent credential class.
        """
        actor = current_actor()
        return actor is not None and actor.via == 'api_token'
