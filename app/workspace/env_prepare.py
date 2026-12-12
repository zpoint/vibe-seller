"""The ONE owner of agent-environment preparation.

The chain, in order: shared venv (``uv venv``) → pip/uv bootstrap →
per-skill dependency installs (lightest first). Everything network in
a task's launch path used to sit inline (or race): boot started the
deferred skill-dep install BEFORE the shared venv existed, so on a
fresh install it returned at once (``skills_sync``'s installer saw no
venv python) and NOTHING retried until the next restart — the first
task always hit the cold path, and a blocked network parked every
launch (the ``agent_stream_stalled`` field failure).

This module replaces those pieces with one task-agnostic service:

- **Boot** starts ``run_once()`` as one background task (main.py) —
  no more racing venv/deps tasks.
- **A sync job** (``env_prepare``, ``Cadence.FAST``) retries the chain
  every 5 minutes while anything is unfinished: the periodic check is
  purely LOCAL (a hash comparison + file existence — no network), so
  a short cadence costs nothing, and a network that recovers is
  picked up within minutes instead of at the next boot.
- **The Skill hook** joins a specific skill's readiness, bounded
  (``SKILL_WAIT_S``), and can bump its requested skill to the front of
  the install queue.
- **The task launch** waits only for the venv DIRECTORY (local, fast)
  — never for the bootstrap or skill deps. "SERVING never waits"
  holds: nothing on the request path awaits this module.

Readiness is per skill: the ``installed_deps`` hash record (owned by
``skills_sync``'s sync meta, cleared when the venv is rebuilt).

Failure behaviour (a dead network must not spam): consecutive
failures back off 5 → 10 → 20 … minutes, capped at
``_BACKOFF_CAP_S``; the backoff resets on success and is bypassed by
a priority request from the Skill hook (the agent asked for THAT
skill now — but note a priority jump cannot preempt a child already
running: uv locks the venv, and the hook's own bound covers the
wait). Warnings are logged on STATE CHANGE only (ok→failing,
failing→ok), never per attempt — a FAST-cadence job retrying a dead
network every 5 minutes must not spam.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
import shutil
import time

from app import download_sources
from app.platform import venv_executable, venv_python
from app.workspace import proc_guard
from app.workspace.manager import workspace_manager
from app.workspace.skills_sync import skills_sync

logger = logging.getLogger(__name__)

# How long the Skill hook waits for ONE skill's readiness before
# allowing the load anyway (the background install continues).
SKILL_WAIT_S = 120

# Consecutive-failure backoff: 5 → 10 → 20 → 40 → 60 (cap) minutes.
# The cap is one hour: a dead link re-pulled more often than that
# wastes metered bandwidth re-downloading partial wheels (uv has no
# resume), while a recovered link is still picked up within an hour
# even in the worst case — and instantly via the Skill hook's
# priority path.
_BACKOFF_BASE_S = 300
_BACKOFF_CAP_S = 3600

# The heavy tail of the install chain, LAST by explicit decision.
# Measured downloads for Windows py3.11 (~118 MB total): the
# amazon-listing OCR stack (rapidocr + opencv + onnxruntime + numpy
# + shapely …) is ~90 MB ≈ 76% of everything; uv itself is 15 MB,
# pip 2 MB, all other skills ~10 MB, the ads skills ~0.3 MB. A slow
# network must never queue the Excel/ads skills behind the OCR
# wheels. Wheel-weighing would need a network resolve round-trip —
# explicit is honest and free.
HEAVY_SKILLS = frozenset({'amazon-listing'})


class EnvPrepare:
    """Owns venv → bootstrap → skill-dep installs. Task-agnostic:
    exposes readiness and a progress timestamp (``proc_guard``'s);
    waiters bump their own task's liveness off those."""

    def __init__(self):
        self._lock = asyncio.Lock()
        # Skills requested by the Skill hook — installed before the
        # rest of the queue (bypasses backoff).
        self._priority: set[str] = set()
        self._consecutive_failures = 0
        self._last_failure_at = 0.0
        self._failed_notified = False

    # ── readiness ────────────────────────────────────────

    def skill_ready(self, skill_name: str) -> bool:
        """Recorded hash matches the current requirements.txt, the
        venv python exists, and the bootstrap finished. A skill with
        no requirements.txt is always ready."""
        if (
            not (workspace_manager.venv_dir / 'bin').exists()
            and not (workspace_manager.venv_dir / 'Scripts').exists()
        ):
            return False
        if not workspace_manager.venv_tools_ready:
            return False
        return skills_sync.dep_recorded(skill_name)

    def busy(self) -> bool:
        """Whether a chain run is in flight right now."""
        return self._lock.locked()

    # ── the chain ────────────────────────────────────────

    async def run_once(self, *, priority: bool = False) -> dict:
        """One pass over the chain. Local-only check, network work
        only for what is missing. Returns a status dict for the sync
        job (and tests); never raises.

        ``priority`` (the Skill-hook path) bypasses the backoff and
        installs the requested skills first.
        """
        if self._lock.locked():
            # Already running — a join is the caller's business (the
            # hook awaits readiness directly).
            return {'status': 'busy'}
        if self._in_backoff() and not priority:
            return {'status': 'backing-off'}
        async with self._lock:
            return await self._run_chain(priority=priority)

    async def _run_chain(self, *, priority: bool) -> dict:
        detail: dict = {'installed': [], 'failed': []}
        try:
            # 1 + 2: venv dir, then the pip/uv bootstrap (network).
            # uv venv failing to create at all raises the typed
            # LaunchError the launch maps to env_prepare_failed; a
            # bootstrap that fails or stalls is tolerated here (the
            # venv dir exists, so agent PATH is right) and retried.
            await workspace_manager.ensure_shared_venv()
            # 3: per-skill installs, priority first, lightest first.
            for skill_name, req_path in self._queue():
                ok = await self._install_one(skill_name, req_path)
                (detail['installed'] if ok else detail['failed']).append(
                    skill_name
                )
                self._priority.discard(skill_name)
        except Exception:
            logger.exception('env prepare chain failed')
            self._note_failure(detail)
            return {'status': 'failed', **detail}
        if detail['failed']:
            self._note_failure(detail)
            return {'status': 'partial', **detail}
        self._note_success()
        return {'status': 'ok', **detail}

    def _queue(self) -> list[tuple[str, Path]]:
        """(skill, requirements path) pairs to install: requested
        skills first, then lightest-first (heavy OCR tail last)."""
        pending = skills_sync.deps_to_install()
        requested = [p for p in pending if p[0] in self._priority]
        rest = [p for p in pending if p[0] not in self._priority]
        rest.sort(key=lambda p: (p[0] in HEAVY_SKILLS, p[0]))
        return requested + rest

    async def _spawn_download(self, cmd: list[str], env: dict[str, str]):
        """Spawn an install child with the *env* the shared source
        layer built (``download_sources``: the quickest index and the
        proxy decided for it) — no download child inherits the server
        env, and the chain adds no source or proxy logic of its own."""
        return await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )

    async def _install_one(self, skill_name: str, req_path) -> bool:
        """One skill's install: the quickest index, then the next one
        if it fails; records the hash on success."""
        ok = await download_sources.run_pypi_install_async(
            lambda env: self._install_from(skill_name, req_path, env)
        )
        if not ok:
            skills_sync.note_dep_failed(skill_name)
            return False
        skills_sync.record_dep_installed(skill_name, req_path)
        skills_sync.clear_dep_failed(skill_name)
        return True

    async def _install_from(self, skill_name: str, req_path, env) -> bool:
        """One guarded install child (uv when the venv has it)."""
        venv = workspace_manager.venv_dir
        py = venv_python(venv)
        uv_bin = venv_executable(venv, 'uv')
        # uv first (many times faster than pip): the venv's own, else
        # the one the server runs with; pip only when there is no uv.
        uv = str(uv_bin) if uv_bin.exists() else shutil.which('uv')
        if uv:
            cmd = [uv, 'pip', 'install', '-r', str(req_path)]
            cmd += ['--python', str(py)]
        else:
            cmd = [str(py), '-m', 'pip', 'install', '-r', str(req_path)]
        try:
            proc = await self._spawn_download(cmd, env)
        except OSError as e:
            logger.warning(
                'env prepare: cannot start install for %s: %s', skill_name, e
            )
            return False
        timed_out, _output = await proc_guard.run_guarded(
            proc, what=f'dep install for {skill_name}'
        )
        return not timed_out and proc.returncode == 0

    # ── the Skill-hook join ───────────────────────────────

    async def ensure_skill_ready(
        self, skill_name: str, *, timeout_s: float = SKILL_WAIT_S
    ) -> bool:
        """Wait for ONE skill's readiness, bounded.

        True = ready. False = the bound passed (the caller allows the
        load anyway and tells the user; the background install
        continues). Progress observed while waiting is visible through
        ``proc_guard.last_progress_at`` — the WAITER bumps its own
        task's liveness off that (one owner per side). A priority
        request bypasses the backoff but cannot preempt a child
        already running (uv locks the venv); the bound covers it.
        """
        if self.skill_ready(skill_name):
            return True
        self._priority.add(skill_name)
        deadline = time.monotonic() + timeout_s
        kicked = False
        while time.monotonic() < deadline:
            if self.skill_ready(skill_name):
                return True
            if not kicked and not self.busy():
                kicked = True
                asyncio.create_task(self.run_once(priority=True))
            await asyncio.sleep(2)
        return self.skill_ready(skill_name)

    # ── failure accounting (state-change only) ────────────

    def _in_backoff(self) -> bool:
        if self._consecutive_failures == 0:
            return False
        delay = min(
            _BACKOFF_BASE_S * (2 ** (self._consecutive_failures - 1)),
            _BACKOFF_CAP_S,
        )
        return (time.monotonic() - self._last_failure_at) < delay

    def _note_failure(self, detail: dict) -> None:
        self._consecutive_failures += 1
        self._last_failure_at = time.monotonic()
        if not self._failed_notified:
            # State change ok→failing: logged once, not per attempt —
            # a FAST-cadence job retrying a dead network every 5 min
            # must not spam.
            self._failed_notified = True
            logger.warning(
                'env prepare: preparing the run environment failed '
                '(usually a network problem); retrying in the '
                'background with backoff (detail: %s)',
                detail,
            )
        else:
            logger.info(
                'env prepare: %d consecutive failure(s); backing off',
                self._consecutive_failures,
            )

    def _note_success(self) -> None:
        if self._consecutive_failures or self._failed_notified:
            # State change failing→ok.
            self._consecutive_failures = 0
            self._failed_notified = False
            logger.info('env prepare: run environment ready')


# Singleton
env_prepare = EnvPrepare()
