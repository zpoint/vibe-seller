import os
from pathlib import Path
import secrets

from app.browser.runtime_dir import browser_runtime_dir
from app.env_options import Options

BASE_DIR = Path(__file__).resolve().parent.parent

# Runtime root. Demo mode (VIBE_HOME=~/.vibe-seller-demo) points this at a
# parallel directory so the entire on-disk surface — DB, wrappers, downloads,
# knowledge, tasks — is isolated from production data.
VIBE_SELLER_DIR = Path(
    os.environ.get('VIBE_HOME') or str(Path.home() / '.vibe-seller')
)
DEMO_MODE = os.environ.get('VIBE_DEMO_MODE', '').lower() in ('1', 'true', 'yes')
DATA_DIR = VIBE_SELLER_DIR / 'data'

# Frontend assets live in two places depending on install mode:
#   - Dev clone: `frontend/` source is present and `pnpm build` produces
#     `frontend/dist/`. Prefer this so a fresh `pnpm build` is picked up
#     without re-staging into the package.
#   - Wheel install: the release workflow stages built assets into
#     `app/static/` and includes them in the package via
#     setuptools.package-data, so the web UI works after a plain
#     `pip install vibe-seller` with no clone.
#
# Order: dev dist if actually built → packaged static → dev dist (empty).
# Probing `frontend/dist/index.html` rather than just the directory
# avoids the case where a dev clone has `frontend/src/` present but
# `pnpm build` hasn't run yet — in that state a stale empty
# `frontend/dist/` would shadow a valid packaged `app/static/`.
_PKG_STATIC = Path(__file__).resolve().parent / 'static'
_DEV_DIST = BASE_DIR / 'frontend' / 'dist'
if _DEV_DIST.exists() and (_DEV_DIST / 'index.html').exists():
    FRONTEND_DIST = _DEV_DIST
elif _PKG_STATIC.exists() and (_PKG_STATIC / 'index.html').exists():
    FRONTEND_DIST = _PKG_STATIC
else:
    # Neither is built. app/main.py checks `FRONTEND_DIST.exists()`
    # before mounting; pointing at the dev path keeps the existing
    # "build the frontend" failure mode unchanged.
    FRONTEND_DIST = _DEV_DIST
ATTACHMENTS_DIR = DATA_DIR / 'attachments'
EMAIL_DBS_DIR = DATA_DIR / 'email_dbs'
DB_PATH = DATA_DIR / 'vibe_seller.db'
DATABASE_URL = f'sqlite+aiosqlite:///{DB_PATH}'

# Ensure dirs exist
VIBE_SELLER_DIR.mkdir(parents=True, exist_ok=True)
DATA_DIR.mkdir(parents=True, exist_ok=True)
ATTACHMENTS_DIR.mkdir(exist_ok=True)
EMAIL_DBS_DIR.mkdir(exist_ok=True)

# Auth
ADMIN_EMAIL = Options.ADMIN_EMAIL.get()
ADMIN_PASSWORD = Options.ADMIN_PASSWORD.get()


def _resolve_jwt_secret() -> str:
    """JWT_SECRET = ``$JWT_SECRET`` env var, or a per-install random
    secret persisted at ``~/.vibe-seller/data/jwt_secret`` (mode 0600,
    generated on first boot).
    """
    env_val = os.environ.get('JWT_SECRET', '').strip()
    if env_val:
        return env_val
    secret_file = DATA_DIR / 'jwt_secret'
    if secret_file.exists():
        value = secret_file.read_text(encoding='utf-8').strip()
        if value:
            return value
    value = secrets.token_urlsafe(48)
    secret_file.write_text(value, encoding='utf-8')
    try:
        secret_file.chmod(0o600)
    except OSError:
        pass
    return value


JWT_SECRET = _resolve_jwt_secret()
AI_BOT_USER_ID = '00000000-0000-0000-0000-000000000002'
# ``User.role`` of the seeded bot account. It cannot log in and no
# Settings page can edit it, so any preference read off this user is a
# placeholder, never a choice someone made — see
# ``resolve_schedule_profile``.
AI_BOT_ROLE = 'ai_bot'

DEFAULT_USER_ID = '00000000-0000-0000-0000-000000000001'

LOCALHOST = '127.0.0.1'
LOCALHOST_NAME = 'localhost'
BACKEND_PORT = Options.BACKEND_PORT.get_int()
FRONTEND_URL = Options.FRONTEND_URL.get() or f'http://{LOCALHOST_NAME}:5173'

# The single source of the browser origins this server answers as
# CORS-allowed. Used by the CORSMiddleware in app/main.py AND by the
# hosted MCP endpoint's cross-site guard (app/agent_mcp/router.py) —
# one list, so the two can never disagree about who is allowed.
CORS_ORIGINS: tuple[str, ...] = (
    FRONTEND_URL,
    f'http://{LOCALHOST_NAME}:5173',
    f'http://{LOCALHOST}:5173',
    f'http://{LOCALHOST_NAME}:{BACKEND_PORT}',
    f'http://{LOCALHOST}:{BACKEND_PORT}',
)

LOG_DIR = Path(Options.LOG_DIR.get() or (BASE_DIR / 'logs'))
LOG_DIR.mkdir(exist_ok=True)

# Browser-use CLI
BROWSER_USE_BIN_DIR = VIBE_SELLER_DIR / 'bin'
BROWSER_USE_BIN_DIR.mkdir(parents=True, exist_ok=True)

# Orchestrator (no-store) "web" browser. A single generic Chrome
# session, not tied to any store, that no-store tasks use for neutral
# public web work (search, tracking/logistics pages, research). Distinct
# from a store's per-store ``{slug}-aux`` session — hence a reserved slug
# no store can be given (app/store_slugs.py: a slug never starts with
# ``_``). Doubles as the in-memory BrowserManager key and the
# wrapper/profile/downloads dir name.
WEB_BROWSER_SLUG = '_web'

# Per-store download directory (used by CDP proxy to override
# browser-use's random /tmp dirs with a stable path).
DOWNLOADS_DIR = VIBE_SELLER_DIR / 'downloads'
DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)

# browser-harness (browser-use 0.13) daemon runtime + tmp dirs.
#
# The 0.13 CLI backs onto the ``browser_harness`` package, which spawns a
# per-``BU_NAME`` daemon and records it as ``bu-<BU_NAME>.pid`` +
# ``bu-<BU_NAME>.sock`` under its runtime dir. The wrapper points that dir
# here (with ``BH_RUNTIME_DIR_SHARED=1``) so every daemon file carries its
# ``BU_NAME`` — the reaper enumerates them to map daemons back to tasks
# without any cmdline/env scraping (portable; avoids macOS's
# ``psutil.environ()`` AccessDenied).
#
# Bounded for macOS's 104-byte AF_UNIX ``sun_path`` (including its NUL),
# even with browser-use's maximum 64-character BU_NAME. Existing installs
# keep $VIBE_HOME/r when that fits. A longer home falls back to a private,
# deterministic short path; the reaper also scans the old directory so an
# upgrade cannot orphan daemons created by the previous release.
BH_RUNTIME_DIR = browser_runtime_dir(VIBE_SELLER_DIR)
BH_LEGACY_RUNTIME_DIR = VIBE_SELLER_DIR / 'r'
if BH_RUNTIME_DIR == BH_LEGACY_RUNTIME_DIR:
    BH_LEGACY_RUNTIME_DIR = None
BH_TMP_DIR = VIBE_SELLER_DIR / 'bh-tmp'
BH_TMP_DIR.mkdir(parents=True, exist_ok=True)
# browser-harness loads ``agent_helpers.py`` from here (every wrapper
# exports it): Vibe Seller's versions of the helpers the skill documents
# (app/browser/bh_agent_helpers.py, copied by the wrapper writers).
BH_AGENT_WORKSPACE = VIBE_SELLER_DIR / 'bh-agent'

# GitHub API base for the skills/knowledge commit probe (the raw-content
# URLs above are separate). Overridable so a test — or a mirror — can
# point the probe somewhere else without changing what gets downloaded.
GITHUB_API_BASE = (
    Options.GITHUB_API_BASE.get().rstrip('/') or 'https://api.github.com'
)

# Knowledge sync
KNOWLEDGE_REPO_URL = (
    Options.KNOWLEDGE_REPO_URL.get()
    or 'https://raw.githubusercontent.com/zpoint/vibe-seller/main/app/knowledge'
)

# Skills sync
#
# ``SKILLS_SUBDIR`` is the single source of truth for WHICH skill tree this
# release line ships and pulls. It is baked into every released binary, so it
# also decides which GitHub dir an installed client polls/syncs from.
#
# ``app/skills`` is FROZEN as the legacy (browser-use 0.12.x subcommand-CLI)
# tree — every client released up to v0.0.7 hardcodes it and keeps pulling
# it, so its content must never assume a newer runtime (pre-v0.0.3 clients
# lack the local-precedence guard in skills_sync and would pull anything
# added there). This line ships the browser-use 0.13 (heredoc/env-var)
# tree at ``app/skills_v2``. For any future breaking runtime change, freeze
# the current tree and add ``app/skills_vN+1`` rather than editing in place.
# See docs/browser-use-0.13-migration.md.
SKILLS_SUBDIR = 'skills_v2'
SKILLS_REPO_URL = (
    Options.SKILLS_REPO_URL.get()
    or 'https://raw.githubusercontent.com/zpoint/vibe-seller/main/app/'
    + SKILLS_SUBDIR
)
