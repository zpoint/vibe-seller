from collections.abc import Sequence
import functools
import json
import logging
from pathlib import Path
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import ads_auth_state, ads_routing, ads_served
from app.ai.unseen_images import agent_note, profile_model, unseen_images
from app.browser.base import antidetect_display_name, is_antidetect
from app.browser.bookmarks import read_bookmarks, read_ziniao_bookmarks
from app.browser.downloads import store_downloads_dir
from app.browser.login_notes import LOGIN_NOTES
from app.browser.vendors import vendor_spec
from app.browser.worker_slots import max_worker_slots
from app.config import BROWSER_USE_BIN_DIR
from app.database import async_session
from app.email.access import (
    MailboxAccess,
    all_mailboxes_line,
    mailboxes_for,
    store_prompt_section,
)
from app.models.store import Store
from app.models.task import Task
from app.prompts import (
    DUAL_BROWSER_PROMPT,
    TICKTICK_TOOLS_PROMPT,
)
from app.task_states import TaskStatus
from app.ticktick_config import load_dida365_config
from app.workspace import corrections, managed_skills
from app.workspace.manager import VIBE_SELLER_DIR
from app.workspace.upload_tiles import tiles_for

logger = logging.getLogger(__name__)


# The browser environment belongs to the wrapper, not to the agent. The
# wrapper derives BOTH the browser-harness daemon name and the CDP mux client
# id from VIBE_TASK_ID, which the runtime exports before the agent starts
# — an agent that rotates it lands every call in a different empty
# session. What an agent legitimately needs is a way to say "I am a
# SEPARATE, CONCURRENT driver", and `--worker N` is that: a validated
# slot number, with the wrapper still choosing every identifier.
#
# Slot assignment has to sit with the parent, because it is the only
# party that knows how many subagents it is about to launch; a subagent
# picking its own slot would collide exactly as often as two subagents
# inventing their own ids. Included in BOTH store-context variants so
# the rule reaches every store task, Ziniao or Chrome.
def parallel_worker_prompt() -> str:
    """The concurrent-subagent browser rule, with THIS server's slot
    range filled in.

    The wrapper bakes the same bound into itself at generation time
    (:func:`app.browser.worker_slots.max_worker_slots`); stating it
    here is what lets a parent assign slots INSIDE the range instead
    of learning it from a rejection mid-task (a release e2e run had a
    parent assign slot 4 on a 3-slot server, and its subagent's
    recovery read as a slot hop). The count is per-server config
    (``VIBE_BROWSER_WORKER_SLOTS``), so it is resolved here at
    task-context build time — never spelled as a fixed range in skill
    text, which every server would have to agree with.
    """
    slots = max_worker_slots()
    if slots <= 0:
        return (
            'PARALLEL SUBAGENTS: your subagents share your environment, '
            'so they share your browser session and drive YOUR tab. '
            'Parallel worker slots are DISABLED on this server '
            '(VIBE_BROWSER_WORKER_SLOTS=0): run browser-driving '
            'subagents one at a time and wait on each. Do NOT set or '
            'regenerate `VIBE_TASK_ID`, and do not invent session '
            'names — the wrapper owns those.\n'
        )
    return (
        'PARALLEL SUBAGENTS: your subagents share your environment, so by '
        'default they share your browser session and drive YOUR tab. That '
        'is correct for a subagent you wait on (it sees the page you left, '
        'and calls serialise), and WRONG for subagents you run at the same '
        'time as yourself or as each other — they interleave on one tab and '
        'silently return the wrong page. If you launch concurrent '
        'browser-driving subagents, give EACH ONE a distinct slot in its '
        f'prompt and have it call `browser-use --worker N` — this '
        f"server's parallel slots are 1..{slots}, and the wrapper "
        'rejects a slot outside that range, so assign only within it. '
        'That hands each subagent its own tab on the same logged-in '
        'browser. Assign the numbers yourself and never reuse one while '
        'its subagent is still running. Do NOT set or regenerate '
        '`VIBE_TASK_ID`, and do not invent session names — the wrapper '
        'owns those.\n'
    )


# ── Context builders ────────────────────────────────────────


# -- Platform seller-center URL lookup (parsed once) --
# Scans knowledge/common/*-sites.md for markdown tables with
# | ... | CODE | `URL` | rows.  Returns {platform: {code: url}}.


@functools.lru_cache(maxsize=1)
def _get_platform_sites() -> dict[str, dict[str, str]]:
    """Parse *-sites.md → {platform: {country_code: url}}."""
    knowledge_dir = VIBE_SELLER_DIR / 'knowledge' / 'project' / 'common'
    result: dict[str, dict[str, str]] = {}
    if knowledge_dir.is_dir():
        for path in knowledge_dir.glob('*-sites.md'):
            platform = path.stem.rsplit('-sites', 1)[0]
            sites: dict[str, str] = {}
            for m in re.finditer(
                r'\|\s*[^|]+\|\s*(\w+)\s*\|\s*`([^`]+)`'
                r'\s*\|',
                # encoding='utf-8': knowledge files carry non-ASCII
                # (Chinese platform names); on Windows the default
                # codec is the locale/ANSI codepage (cp936 etc.), and
                # one smart quote in a sites file crashes EVERY store
                # task's context build with UnicodeDecodeError (found
                # live by the C1 integration smoke on native Windows:
                # both a smart quote in the sites file and an
                # ads-synced store with platform_countries).
                path.read_text(encoding='utf-8', errors='replace'),
            ):
                sites[m.group(1)] = m.group(2)
            if sites:
                result[platform] = sites
    return result


def build_store_context(
    store: Store,
    mailboxes: Sequence[MailboxAccess] | None = None,
    task_platform: str | None = None,
    task_country: str | None = None,
) -> str:
    slug = store.slug
    backend = store.browser_backend
    browser_name = antidetect_display_name(backend)
    # The wrapper + download paths, RESOLVED for this server's
    # VIBE_HOME — never a hardcoded default-home spelling. A doc that
    # spelled `~/.vibe-seller/...` sent a live agent into ANOTHER
    # server's home on a multi-home machine (mkdir + a
    # Page.setDownloadBehavior override). ``slug`` is nullable for
    # legacy rows (the boot migration fills it), and a slugless store
    # has no wrapper or downloads dir to name.
    if slug:
        paths_note = (
            f'Your store slug is `{slug}` — this exact string, '
            f'NOT the display name. The wrapper is '
            f'`{BROWSER_USE_BIN_DIR / slug / "browser-use"}` and browser '
            f'downloads land in `{store_downloads_dir(slug)}/` — also '
            f'`$VIBE_STORE_DOWNLOADS` in your shell (`ls -lt` it after '
            f'triggering a download). These are the RESOLVED paths for '
            f'this server — use them or `$VIBE_STORE_DOWNLOADS`, never a '
            f'path remembered from a doc, a skill example or another '
            f'machine. The platform pins this dir; nothing you do '
            f'should change where files save. Ignore '
            f'any other slug spelling from the task text or stale '
            f'directories.\n'
        )
    else:
        paths_note = (
            'This store has no folder slug yet — the server assigns one '
            'on its next start. No browser wrapper or downloads dir '
            'exists for it until then.\n'
        )
    ctx = (
        f"You are working on store '{store.name}'.\n"
        f'Store profile: stores/{slug}/ — read STORE.md and '
        f'notes.md (the rules the user set); the catalog (Phase 1) '
        f'lists the knowledge files to read before opening a '
        f'platform. Files you produce (audit reports, '
        f'plans, captures, scripts, downloads) go to your CWD; '
        f'stores/{slug}/ holds only knowledge, kept correct as the '
        f'system prompt describes.\n'
        f'\n## BROWSER\n'
        f'Drive the browser by piping Python to the '
        f'`browser-use` CLI via a heredoc (0.13 has no '
        f'subcommands — e.g. '
        f"`browser-use <<'PY'` / `new_tab(url)` / `PY`).\n"
        f'{paths_note}'
        # The runtime already exports VIBE_TASK_ID and the wrapper
        # derives the browser session from it (`<slug>-<first 8
        # hex>`). An agent that regenerated it per call got a
        # DIFFERENT, empty session every time: one live run paid 34
        # fresh navigations and 122 sleeps because no page state
        # carried over. This holds for EVERY agent, main or
        # subagent: nobody sets or invents an id. A subagent that
        # needs a concurrent driver passes `browser-use --worker N`,
        # which derives its own daemon + mux client from the id the
        # runtime already set — the wrapper owns the browser
        # environment. See `app/browser/worker_slots.py`.
        f'Do NOT set or regenerate `VIBE_TASK_ID` — the runtime '
        f'already set it and the wrapper derives your browser '
        f'session from it. Overriding it per call puts every '
        f'command in a fresh, blank session: the page you just '
        f'opened is gone and you pay a new navigation every time.'
        f'\n'
        f'Before using any browser-use commands, load the '
        f'browser-harness skill first with the Skill tool; '
        f'do not guess helper names or syntax — the skill '
        f'documents the heredoc API.\n'
        f'Authenticated web pages (seller center, admin panels, '
        f"a provider's webmail) require JavaScript and login "
        f'cookies: do not use WebFetch or curl for these — use '
        f'browser-use. A mailbox the email tools can read '
        f'(`vibe_seller_email_info` says which) is read through them '
        f"and its synced database, not the provider's web page. "
        f'This BROWSER section is the '
        f"default: where the store's notes or knowledge name another "
        f'way to get the data (an API, an export, a local command, '
        f'another tool), follow them.\n'
        f'{parallel_worker_prompt()}'
    )
    if is_antidetect(backend):
        # The antidetect browser IS the store's IP isolation; its
        # cookies are what that isolation protects. A plain-Chrome
        # store has no such window, so it gets neither this rule nor
        # the routing prompt below.
        ctx += (
            f'{browser_name} provides IP isolation for this '
            f"store, so do not extract this store's cookies (via "
            f'a browser-use cookies helper, `js("document.cookie")`, '
            f'or any other means) and reuse them with curl, '
            f'requests, Python http clients, or any tool outside '
            f'browser-use — that bypasses IP isolation and will '
            f'trigger platform security alerts on the store.\n'
        )
        ctx += '\n' + DUAL_BROWSER_PROMPT.replace(
            '__BROWSER_NAME__', browser_name
        ).replace('{slug}', slug or '{slug}')

    # Inject platform-countries metadata. This is a best-effort
    # cache written by prior tasks — not an authoritative list.
    # See design_system.md "Store profile & metadata are reference,
    # NOT a gate" for how the agent should treat this.
    pc = (
        json.loads(store.platform_countries) if store.platform_countries else {}
    )
    if pc:
        parts = [f'{p}: {", ".join(cs)}' for p, cs in pc.items()]
        ctx += (
            f'\nPreviously observed platform-countries '
            f'(reference only — task may target others): '
            f'{" | ".join(parts)}'
        )
        # Resolve seller-center URLs for known platforms
        all_sites = _get_platform_sites()
        url_lines: list[str] = []
        for platform, countries in pc.items():
            sites = all_sites.get(platform, {})
            for country in countries:
                url = sites.get(country)
                if url:
                    url_lines.append(f'  - {platform} {country}: {url}')
        if url_lines:
            ctx += (
                '\n\nSeller center URLs for the platforms above '
                '(use these exact URLs when the task targets one '
                'of them; for other platforms, consult the '
                'platform skill):\n' + '\n'.join(url_lines)
            )
    else:
        ctx += (
            '\nThis store has no recorded platforms yet. If the'
            ' task targets a known platform, load its skill for'
            ' URLs and flows. Only ask the user when no skill'
            ' covers the platform and no credentials are bound.'
            ' Do not write `metadata.json` yourself: it is a'
            ' post-task cache maintained after the task ends.'
        )

    # Task-level platform/country selection
    if task_platform:
        ctx += f'\nThis task targets platform: {task_platform}'
        if task_country:
            ctx += f', country: {task_country}'
    ctx += (
        '\n\nSign-in script: `LOGIN_URL=<the page you need> browser-use < '
        '.claude/skills/browser-harness/scripts/bh_signin.py`'
    )
    spec = vendor_spec(backend)
    if backend in LOGIN_NOTES:
        ctx += '\nSigning in with this browser: ' + LOGIN_NOTES[backend]
    if spec and spec.kind == 'plain':
        ctx += (
            '\nThis is plain Chrome: it cannot sync cookies from another '
            'account or browser, so do not offer that.'
        )

    # Inject bookmarks as initial context.
    # NOTE: Ziniao encrypts its Bookmarks file on disk, so
    # read_ziniao_bookmarks() always returns [].
    bookmarks: list[dict] = []
    if backend == 'chrome':
        bookmarks = read_bookmarks(slug)
    elif backend == 'ziniao' and store.browser_oauth:
        bookmarks = read_ziniao_bookmarks(store.browser_oauth)
    if bookmarks:
        ctx += '\n\n## Browser Bookmarks\n'
        ctx += (
            'The user has saved these bookmarks — '
            'they likely represent important pages:\n'
        )
        for bm in bookmarks[:20]:  # Limit to 20
            ctx += f'- {bm["name"]}: {bm["url"]}\n'

    ctx += store_prompt_section(list(mailboxes or []))

    return ctx


def ticktick_context() -> str:
    """Return TickTick prompt if connected, else empty."""
    config = load_dida365_config()
    if config.get('access_token_enc'):
        return '\n\n' + TICKTICK_TOOLS_PROMPT
    return ''


async def build_system_context(task: Task) -> str:
    """Build system-level context block for agent prompts.

    Opens its own DB session to avoid closed-session issues
    at call sites.
    """
    lines = ['\n\n## System Context']

    # Task type
    if task.schedule_id:
        lines.append(
            'Task type: **scheduled** (recurring). '
            'Scheduling is managed by the platform UI.'
        )
    else:
        lines.append(
            'Task type: **one-time**. '
            'Scheduling and triggering are managed by the '
            'platform UI — do not ask about them.'
        )

    # Configured integrations
    integrations = []

    # TickTick / Dida365
    dida_config = load_dida365_config()
    if dida_config.get('access_token_enc'):
        integrations.append('TickTick/Dida365: connected (use MCP tools)')

    # Email accounts
    is_store_task = bool(task.store_id)
    async with async_session() as db:
        # Previous-run watermark for scheduled tasks
        if task.schedule_id:
            prev = await db.execute(
                select(Task.completed_at)
                .where(
                    Task.schedule_id == task.schedule_id,
                    Task.status == TaskStatus.COMPLETED,
                    Task.id != task.id,
                )
                .order_by(Task.completed_at.desc())
                .limit(1)
            )
            prev_completed = prev.scalar_one_or_none()
            if prev_completed:
                lines.append(
                    'Previous run completed at: '
                    f'{prev_completed}\n'
                    'Where the task looks for what is new or '
                    'changed and no saved cursor covers it (see '
                    'the cross-run state section), use this '
                    'timestamp.'
                )
            else:
                lines.append(
                    'This is the first run of this '
                    'schedule. No previous completion '
                    'timestamp is available.'
                )

        if not is_store_task:
            # A store task's mailboxes are in its store context.
            line = all_mailboxes_line(await mailboxes_for(db, None))
            if line:
                integrations.append(line)

    if integrations:
        lines.append('')
        lines.append('Configured integrations:')
        for item in integrations:
            # Indent continuation lines for proper markdown bullets
            indented = item.replace('\n', '\n  ')
            lines.append(f'- {indented}')

    if not is_store_task:
        lines.append(
            'Authenticated web pages (seller center, admin panels, a '
            "provider's webmail) need login cookies, so WebFetch and curl "
            'cannot read them: use your "web" browser for public pages and '
            'delegate seller-center work to store sub-tasks. A mailbox the '
            'email tools can read (`vibe_seller_email_info` says which) is '
            "read through them, not the provider's web page."
        )

    # Files the user uploaded to this task (create-time attachments or
    # chat uploads) — surfaced so the agent reads them instead of asking
    # where the image is. Guarded: only added when uploads exist.
    note = uploaded_files_note(task)
    if note:
        lines.append('\n' + note)

    return '\n'.join(lines)


_NO_STORE_WRITE_POLICY = [
    'Write policy (no-store task):',
    '- Any files you create, download, or generate for this '
    'task (reports, scripts, CSVs, PDFs, screenshots, '
    'compiled artifacts, data dumps, etc.) go in the task '
    'workspace root (`./`) — that is your CWD.',
    '- Do NOT write to `stores/<name>/…` — those directories '
    'are owned by individual stores and their L3 catalog. '
    'Writing a cross-store artifact there pollutes one '
    "store's knowledge with data about the others. So here "
    '"Keeping knowledge correct" covers `knowledge/`, and a fact about '
    "one store is recorded by that store's own task.",
    '- With no `vibe_seller_set_task_result`, your last message is '
    'the result shown in the UI; use it for the final summary / '
    'hand-off message.',
]


async def build_all_stores_context(
    db: AsyncSession,
) -> str:
    """Build cross-store summary for no-store tasks."""
    result = await db.execute(select(Store))
    stores = result.scalars().all()
    if not stores:
        # Fresh installs still need the write policy — the
        # `stores/` symlink exists even with zero stores, and a
        # no-store task would otherwise get no guidance about
        # where to put its artifacts.
        return '\n'.join([
            'You are a cross-store orchestrator with a general-purpose '
            '"web" browser (Chrome, not tied to any store) for neutral '
            'public web work — web search, tracking/logistics/carrier '
            'pages, public research. Run `browser-use` via Bash (load '
            'the browser-harness skill first with the Skill tool for '
            'exact CLI syntax).',
            '',
            'The web browser has NO store login/cookies and no per-store '
            'IP isolation. NEVER open a seller/merchant center or log '
            'into any store or platform account on it.',
            '',
            'No stores are configured yet, so no seller-center sub-tasks '
            'are possible until a store is created; work that does not '
            'need the seller center (scripts, files, knowledge) still '
            'runs.',
            '',
            *_NO_STORE_WRITE_POLICY,
        ])

    lines = [
        'You are a cross-store orchestrator with a general-purpose '
        '"web" browser (Chrome, not tied to any store) for neutral '
        'public web work — web search, tracking/logistics/carrier '
        'pages, public research. Run `browser-use` via Bash (load the '
        'browser-harness skill first with the Skill tool for exact CLI '
        'syntax).',
        '',
        'The web browser has NO store login/cookies and no per-store IP '
        'isolation. NEVER open a seller/merchant center or log into any '
        'store or platform account on it — create a store sub-task for '
        'anything that touches a store backend.',
        '',
        'Available stores:',
    ]
    # The ads service's own words where it gives them (app/ads_served.py);
    # otherwise the client's, and only once some store is bound.
    ads = any(s.ads_authorized for s in stores)
    for s in stores:
        ads_label = ads_served.label(s) or (
            ads_routing.label(s.ads_authorized) if ads else None
        )
        pc = json.loads(s.platform_countries) if s.platform_countries else {}
        if pc:
            pc_str = ', '.join(f'{p}: {", ".join(cs)}' for p, cs in pc.items())
        else:
            pc_str = 'not yet explored'
        lines.append(
            f'- "{s.name}" (id: {s.id}) '
            f'— {pc_str} '
            f'— browser: {s.browser_backend}'
            + (f' — {ads_label}' if ads_label else '')
        )
    overview = await ads_served.overview_note(db) or (
        ads_routing.ORCHESTRATOR_NOTE if ads else None
    )
    if overview:
        lines.extend(['', overview])

    lines.extend([
        '',
        'NOTE: The country/platform info above is learned from '
        'previous tasks, NOT authoritative. "not yet explored" '
        'means the store has never run a task — it does NOT '
        'mean it has no countries. Do not skip a store just '
        'because its metadata is empty.',
        '',
        "You may read every store's knowledge (`stores/<slug>/`, where "
        "`<slug>` is a store's folder name) to answer or to plan the "
        "work. The user's rules in a store's `notes.md` apply to that "
        "store's work: where they name another way to get data (an API, "
        'an export, a local command, another tool), follow them, here '
        "or in that store's sub-task.",
        '',
        'To run browser tasks, create sub-tasks for specific '
        "stores using `vibe_seller_create_task` with the store's "
        'name as `store_id` — the quoted name above (its id or '
        'slug also works). Each sub-task auto-runs with its own '
        'browser session. The result names the store it was created '
        'on (`store`); check it is the store you named.',
        '',
        'Default: create ONE sub-task per store. Each store '
        'sub-task runs in its own browser session and should '
        'handle the full scope of work for that store. '
        'Only split further if the user explicitly requests it.',
        '',
        'Stores with multiple countries handle country '
        'switching within the same browser session — '
        'do NOT create separate sub-tasks per country.',
        '',
        'You CAN: use the "web" browser (`browser-use`) for neutral '
        'public web work, read/write workspace files, create '
        'sub-tasks, list stores/tasks.',
        "You CANNOT: reach any store's seller center or authenticated "
        'merchant pages from the web browser — those live behind the '
        "store's own isolated (Ziniao/Chrome) session. Delegate that "
        'work to a store sub-task.',
        'Do NOT use WebFetch or curl for authenticated pages (they '
        'need JavaScript + login cookies) — use the web browser for '
        'public pages and delegate seller-center work to a store '
        'sub-task.',
        '',
        'IMPORTANT: You cannot wait for sub-task results '
        'in this session. Create the sub-tasks with clear '
        'instructions, then END YOUR TURN with a short note of what '
        'you delegated. This task then waits, and once every sub-task '
        'has ended you are resumed with their results to write the '
        'final answer. Do not poll, sleep or monitor '
        'for them here — this session cannot see them finish sooner, '
        'and it holds a run slot the sub-tasks may be waiting for. '
        '(`vibe_seller_list_tasks(parent_task_id=<your_id>)` is for a '
        'later turn, e.g. when the user asks about them.)',
        '',
        'A sub-task is the store-bound unit of work: the server '
        'refuses one without a store_id, so do the no-store part '
        'of the job here in this session.',
        '',
        *_NO_STORE_WRITE_POLICY,
    ])
    return '\n'.join(lines)


async def ads_store_note(store: Store) -> str:
    """What a store task is told about its ads path.

    The service's note for the store (``ads_mode_note``, app/ads_served.py)
    as it came, unless its authorization lapsed; otherwise the client's
    note, once any store is bound. A fanout child runs its schedule's plan
    verbatim, and that plan was written for every store at once — this is
    what tells this one which path is its own. It goes after the plan:
    placed earlier, a weaker model followed the plan's "open the console"
    instead.
    """
    lapsed = ads_auth_state.of(store)['state'] in (
        ads_auth_state.EXPIRED,
        ads_auth_state.REVOKED,
    )
    served = None if lapsed else ads_served.note(store)
    if served is not None:
        logger.info(
            'ads path for store %s: served %s',
            store.name,
            ','.join(ads_served.skills(store)) or 'no skill',
        )
        return served
    async with async_session() as db:
        bound = await db.execute(
            select(Store.id).where(Store.ads_authorized.is_(True)).limit(1)
        )
        if bound.first() is None:
            return ''
    logger.info(
        'ads path for store %s: %s',
        store.name,
        ads_routing.label(bool(store.ads_authorized)),
    )
    return ads_routing.store_note(bool(store.ads_authorized))


def uploaded_files_note(task: Task) -> str:
    """Surface files the user uploaded to this task so the agent reads
    them directly instead of asking where the image is.

    Create-time attachments and chat uploads both land in the task
    workspace ``uploads/`` dir. Listing their absolute paths here (rather
    than in ``task.description``) keeps the visible description clean while
    still reaching the agent — the create-flow equivalent of the chat
    flow's ``Attached file:`` lines.
    """
    up = VIBE_SELLER_DIR / 'tasks' / task.id / 'uploads'
    try:
        files = sorted(str(p) for p in up.iterdir() if p.is_file())
    except OSError:
        return ''
    model = profile_model(getattr(task, 'ai_profile_id', None))
    blind = unseen_images(model, files)  # told apart, never to be Read
    files = [p for p in files if p not in blind]
    lines = []
    for p in files:
        lines.append(f'- {p}')
        tiles = tiles_for(Path(p))
        if tiles:
            lines.append(
                f'  This image is a tall detail page: read whole it shrinks '
                f'until no text is legible. Read ALL {len(tiles)} tiles '
                f'below, in order, instead of the original (spec table, '
                f'specs, materials, dimensions and feature callouts are in '
                f'them):'
            )
            lines.extend(f'    - {t}' for t in tiles)
    if not lines:
        return agent_note(model, blind)
    return (
        'The user attached the following file(s) to this task. Read them '
        'directly (images are product photos; any other file: open it '
        'with the right tool). Do NOT ask for them again:\n' + '\n'.join(lines)
    ) + ('\n\n' + agent_note(model, blind) if blind else '')


def knowledge_context() -> str:
    """Name this install's correction files (app/workspace/corrections).

    The read-only skills this install names are the synced built-ins
    plus the service skills actually installed here
    (``app/workspace/managed_skills.py``): an install that never
    connected a service is told nothing about one. Where a read-only
    skill or ``knowledge/project/`` file is wrong, the correction lives
    in a file only the server's mapping names. Listing the files that
    exist lets a task read the one for a skill it loads, and the naming
    rule lets it write a new one. Filesystem walk: call off the event
    loop.
    """
    found = corrections.existing(VIBE_SELLER_DIR)
    managed = sorted(managed_skills.installed_managed(VIBE_SELLER_DIR))
    service = sorted(managed_skills.installed_service_skills(VIBE_SELLER_DIR))
    lines = [
        '## Corrections to shipped knowledge',
        'A read-only skill `<skill>` is corrected in '
        '`knowledge/skills/<skill>.md`; a `knowledge/project/<path>.md` '
        'file in `knowledge/skills/project-<path, with / as ->.md`. Any '
        'other skill is fixed in place with `vibe_seller_edit_skill`.',
        'Read-only skills: ' + (', '.join(managed) or '(none)') + '.',
    ]
    if service:
        lines.append(
            'The ads skill the ads service delivers ('
            + ', '.join(service)
            + ') is refreshed from the service, so a local edit is lost; '
            'if the ads service itself answered wrongly, you can also '
            'report the gap to it with POST '
            f'{managed_skills.FEEDBACK_ROUTE}.'
        )
    if found:
        lines.append('Correction files on this install:')
        root = VIBE_SELLER_DIR
        for path, target in sorted(found.items()):
            what = target.relative_to(root).as_posix()
            if what.startswith('.claude/skills/'):
                what = 'skill ' + what.removeprefix('.claude/skills/')
            lines.append(f'- `{path}` — corrects {what}')
    return '\n'.join(lines)
