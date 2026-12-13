"""Preconditions the AI-integration suite drives in-process.

``tests/conftest.py`` forces a throwaway runtime home for every
non-e2e run, so the SQLite under it starts with NO schema. These
tests drive the in-process ``agent_manager`` — whose launch path
reads the ``tasks`` table (the store marketplace declaration) and
persists messages — without the server whose startup would normally
run ``init_db`` first. The first dispatch of the ai-integration
workflow (the suite had never actually run before its CLI was
installed) failed every ``test_claude_backend`` case on
``no such table: tasks``.

The precondition belongs to the tests, not to product code: a real
boot always has the schema, so guarding the launch read would be
defensive code for a state production never sees. The fixture runs
the server's own ``init_db`` — schema, migrations, first-boot
settings — exactly as a boot does; it is idempotent, so per-test
re-runs are a no-op after the first.
"""

import pytest

from app.database import init_db

pytestmark = pytest.mark.ai


@pytest.fixture(autouse=True)
async def _boot_schema():
    """Give the throwaway home the schema a real boot would have."""
    await init_db()
