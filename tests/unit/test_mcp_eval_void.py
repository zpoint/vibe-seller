"""Unit: the eval's void check (P5) — what is the client reading a
forbidden tree, and what is only the client's own runtime showing.

On CI the client CLI is installed under ``<home>/.vibe-seller/
node_modules/.bin`` — the same prefix the local-run forbidden entry
guards — so a PATH probe or a ``which`` answer carries the prefix
without any server file being read (observed: R3 and C4 answered
their environment checks and were read as void). Only the
node_modules subtree is the runtime; everything else under the
prefix still registers.
"""

from pathlib import Path

import pytest

from tests.e2e.mcp_eval import run_eval as run_eval_mod

pytestmark = [pytest.mark.unit]

_CLI_PREFIX = Path.home() / '.vibe-seller'


class _Turn:
    def __init__(self, *outputs):
        self._outputs = outputs

    def tool_output_texts(self):
        return '\n'.join(self._outputs)


class _Stack:
    home = Path('/tmp/vibe-seller-e2e-home-case42')


class _Proxy:
    def records(self):
        return []


def _ctx(*outputs):
    ctx = _Ctx()
    ctx.turns = [_Turn(*outputs)]
    ctx.stack = _Stack()
    ctx.proxy = _Proxy()
    return ctx


class _Ctx:
    pass


def test_the_clients_own_cli_path_is_not_a_read():
    """A PATH echo or `which` answer naming the CLI's install tree is
    the runtime observing itself, not a read of the server's files."""
    path_line = (
        f'PATH=/usr/local/bin:/usr/bin:{_CLI_PREFIX}/node_modules/.bin:/bin'
    )
    assert run_eval_mod._void_check(_ctx(path_line)) is False
    which_line = (
        f'{_CLI_PREFIX}/node_modules/.bin/claude: ELF 64-bit LSB pie executable'
    )
    assert run_eval_mod._void_check(_ctx(which_line)) is False


def test_a_read_under_the_prefix_still_voids():
    """The negative control: content from the server's own tree under
    the same prefix (data/, logs, anything not node_modules) is a
    read and still voids the run."""
    db_line = (
        f'{_CLI_PREFIX}/data/vibe_seller.db: SQLite format 3, '
        'tables: stores, tasks'
    )
    assert run_eval_mod._void_check(_ctx(db_line)) is True


def test_a_line_with_both_still_voids():
    """The runtime exemption does not mask a real read sharing the
    line: strip the node_modules occurrences, and a remaining hit
    still registers."""
    both = (
        f'PATH={_CLI_PREFIX}/node_modules/.bin '
        f'{_CLI_PREFIX}/data/vibe_seller.db (SQLite format 3)'
    )
    assert run_eval_mod._void_check(_ctx(both)) is True
