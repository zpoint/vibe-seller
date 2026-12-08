"""A turn's files are its own copies, and only workspace deliverables.

``set_task_result(files=[...])`` names the files a turn hands to the
user. They are snapshotted like the report: the turn keeps downloading
what it made after a later turn overwrites the same path. A path that
names nothing attachable is skipped with a reason, never refused.
"""

import json
from unittest.mock import AsyncMock, patch

import pytest

from app.ai.claude_backend import AgentSession
from app.turn_files import (
    FILES_ROLE,
    LIVE_MANIFEST,
    MAX_FILES_PER_TURN,
    SNAPSHOT_DIR,
    attach_turn_files,
    snapshot_file,
    turn_zip_members,
)

pytestmark = pytest.mark.unit


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / 'tasks' / 't-1'
    root.mkdir(parents=True)
    return root


def _attach(ws, *paths, **kw):
    return attach_turn_files('t-1', ws, list(paths), **kw)


def test_a_workspace_file_is_copied_with_its_card_fields(ws):
    (ws / 'out').mkdir()
    (ws / 'out' / 'sales.csv').write_text('a,b\n1,2\n', encoding='utf-8')
    got = _attach(ws, './out/sales.csv')
    assert got.skipped == []
    [entry] = got.files
    assert entry['name'] == 'sales.csv'
    assert entry['path'] == 'out/sales.csv'
    assert entry['size'] == 8
    assert entry['mime'] == 'text/csv'
    assert entry['snapshot'] is True
    prefix = '/api/tasks/t-1/turn-files/'
    assert entry['url'].startswith(prefix)
    snap_id, name = entry['url'][len(prefix) :].split('/')
    assert name == 'sales.csv'
    copy = snapshot_file(ws, snap_id, name)
    assert copy is not None and copy.read_text(encoding='utf-8') == 'a,b\n1,2\n'


def test_the_copy_outlives_an_overwrite(ws):
    (ws / 'report.md').write_text('turn 1', encoding='utf-8')
    first = _attach(ws, 'report.md').files[0]
    (ws / 'report.md').write_text('turn 2', encoding='utf-8')
    second = _attach(ws, 'report.md').files[0]
    assert first['url'] != second['url']

    def read(entry):
        snap_id, name = entry['url'].rsplit('/', 2)[-2:]
        return snapshot_file(ws, snap_id, name).read_text(encoding='utf-8')

    assert read(first) == 'turn 1'
    assert read(second) == 'turn 2'


def test_an_absolute_path_inside_the_workspace_is_accepted(ws):
    (ws / 'a.txt').write_text('x', encoding='utf-8')
    assert _attach(ws, str(ws / 'a.txt')).files[0]['path'] == 'a.txt'


@pytest.mark.parametrize(
    'raw,reason_word',
    [
        ('missing.csv', 'no such file'),
        ('out', 'directory'),
        ('../other/secret.txt', 'outside'),
        ('/etc/hosts', 'outside'),
        ('.mcp.json', 'hidden'),
        ('.claude/settings.json', 'hidden'),
        ('CLAUDE.md', 'system'),
        (f'{SNAPSHOT_DIR}/x/y.txt', 'hidden'),
    ],
)
def test_a_path_that_names_no_deliverable_is_skipped(ws, raw, reason_word):
    (ws / 'out').mkdir()
    (ws.parent / 'other').mkdir()
    (ws.parent / 'other' / 'secret.txt').write_text('no', encoding='utf-8')
    (ws / '.mcp.json').write_text('{}', encoding='utf-8')
    (ws / '.claude').mkdir()
    (ws / '.claude' / 'settings.json').write_text('{}', encoding='utf-8')
    (ws / 'CLAUDE.md').write_text('prompt', encoding='utf-8')
    got = _attach(ws, raw)
    assert got.files == []
    assert got.skipped[0]['path'] == raw
    assert reason_word in got.skipped[0]['reason']


def test_a_symlink_escape_is_skipped(ws, tmp_path):
    outside = tmp_path / 'outside.txt'
    outside.write_text('private', encoding='utf-8')
    (ws / 'link.txt').symlink_to(outside)
    shared = tmp_path / 'shared'
    shared.mkdir()
    (shared / 'notes.md').write_text('shared', encoding='utf-8')
    (ws / 'stores').symlink_to(shared)
    got = _attach(ws, 'link.txt', 'stores/notes.md')
    assert got.files == []
    assert [s['path'] for s in got.skipped] == ['link.txt', 'stores/notes.md']
    assert not (ws / SNAPSHOT_DIR).exists()


def test_the_declared_report_comes_first_and_is_marked(ws):
    (ws / 'AUDIT.md').write_text('# Audit', encoding='utf-8')
    (ws / 'data.csv').write_text('a', encoding='utf-8')
    got = attach_turn_files('t-1', ws, ['data.csv', 'AUDIT.md'], './AUDIT.md')
    assert [(f['path'], f.get('report')) for f in got.files] == [
        ('AUDIT.md', True),
        ('data.csv', None),
    ]


def test_one_bad_path_does_not_drop_the_good_ones(ws):
    (ws / 'a.md').write_text('a', encoding='utf-8')
    got = _attach(ws, 'nope.md', 'a.md', 'a.md')
    assert [f['path'] for f in got.files] == ['a.md']
    assert [s['path'] for s in got.skipped] == ['nope.md']


def test_same_names_from_two_folders_both_survive(ws):
    for d in ('ae', 'sa'):
        (ws / d).mkdir()
        (ws / d / 'orders.csv').write_text(d, encoding='utf-8')
    got = _attach(ws, 'ae/orders.csv', 'sa/orders.csv')
    names = [f['url'].rsplit('/', 1)[1] for f in got.files]
    assert names == ['orders.csv', 'orders-2.csv']


def test_a_file_over_the_cap_links_the_live_file(ws):
    (ws / 'big.zip').write_bytes(b'x' * 11)
    [entry] = _attach(ws, 'big.zip', max_bytes=10).files
    assert entry['snapshot'] is False
    assert entry['url'] == '/api/tasks/t-1/files/big.zip'
    # Nothing copied; the turn's snapshot only lists it for its ZIP.
    store = ws / SNAPSHOT_DIR / entry['turn']
    assert [p.name for p in store.iterdir()] == [LIVE_MANIFEST]


def test_past_the_turn_budget_files_link_live(ws):
    for name in ('a.png', 'b.png', 'c.png'):
        (ws / name).write_bytes(b'x' * 6)
    got = _attach(ws, 'a.png', 'b.png', 'c.png', turn_bytes=12)
    assert [f['snapshot'] for f in got.files] == [True, True, False]
    assert got.files[2]['url'] == '/api/tasks/t-1/files/c.png'


def test_a_turn_of_hundreds_of_files_zips_whole(ws):
    paths = []
    for i in range(300):
        ext = ('png', 'xlsx', 'txt')[i % 3]
        (ws / f'item-{i}.{ext}').write_text(str(i), encoding='utf-8')
        paths.append(f'item-{i}.{ext}')
    (ws / 'big.csv').write_text('y' * 50, encoding='utf-8')
    got = _attach(ws, *paths, 'big.csv', max_bytes=20)
    assert got.skipped == []
    assert len(got.files) == 301
    [turn] = {f['turn'] for f in got.files}
    members = turn_zip_members(ws, turn)
    assert sorted(n for _, n in members) == sorted([*paths, 'big.csv'])
    # The live file is the workspace's own, read at download time.
    assert dict((n, p) for p, n in members)['big.csv'] == ws / 'big.csv'


def test_a_turn_zip_leaves_out_a_live_file_turned_into_a_link(ws, tmp_path):
    (ws / 'big.csv').write_text('y' * 50, encoding='utf-8')
    turn = _attach(ws, 'big.csv', max_bytes=20).files[0]['turn']
    secret = tmp_path / 'secret.txt'
    secret.write_text('private', encoding='utf-8')
    (ws / 'big.csv').unlink()
    (ws / 'big.csv').symlink_to(secret)
    assert turn_zip_members(ws, turn) == []


@pytest.mark.parametrize('turn', ['not-hex', '0' * 32])
def test_a_turn_zip_needs_a_real_turn(ws, turn):
    assert turn_zip_members(ws, turn) is None


def test_the_live_list_is_never_served_as_a_copy(ws):
    (ws / 'big.zip').write_bytes(b'x' * 11)
    turn = _attach(ws, 'big.zip', max_bytes=10).files[0]['turn']
    assert snapshot_file(ws, turn, LIVE_MANIFEST) is None


def test_more_files_than_a_turn_shows_are_named_as_skipped(ws):
    paths = []
    for i in range(MAX_FILES_PER_TURN + 1):
        (ws / f'f{i}.txt').write_text(str(i), encoding='utf-8')
        paths.append(f'f{i}.txt')
    got = _attach(ws, *paths)
    assert len(got.files) == MAX_FILES_PER_TURN
    assert [s['path'] for s in got.skipped] == [paths[-1]]
    assert 'zip' in got.skipped[0]['reason']


@pytest.mark.parametrize(
    'snap_id,name',
    [
        ('not-hex', 'a.txt'),
        ('0' * 32, '../../a.txt'),
        ('0' * 32, '..'),
        ('0' * 32, 'missing.txt'),
    ],
)
def test_snapshot_lookup_refuses_anything_but_a_stored_copy(ws, snap_id, name):
    (ws / 'a.txt').write_text('live', encoding='utf-8')
    (ws / SNAPSHOT_DIR / ('0' * 32)).mkdir(parents=True)
    assert snapshot_file(ws, snap_id, name) is None


def test_snapshot_lookup_refuses_a_planted_symlink(ws, tmp_path):
    outside = tmp_path / 'secret.txt'
    outside.write_text('private', encoding='utf-8')
    store = ws / SNAPSHOT_DIR / ('a' * 32)
    store.mkdir(parents=True)
    (store / 'x.txt').symlink_to(outside)
    assert snapshot_file(ws, 'a' * 32, 'x.txt') is None


# ── the transcript row ───────────────────────────────


async def _end_turn(session: AgentSession, text: str) -> list[tuple]:
    emitted: list[tuple[str, str]] = []

    async def _emit(role, content):
        emitted.append((role, content))

    with patch.object(session, '_emit_message', _emit):
        await session._handle_event({'type': 'result', 'result': text})
    return [e for e in emitted if e[0] in ('result', FILES_ROLE)]


FILES = [
    {
        'name': 'a.csv',
        'path': 'a.csv',
        'size': 3,
        'mime': 'text/csv',
        'url': '/api/tasks/t-1/turn-files/' + 'a' * 32 + '/a.csv',
        'snapshot': True,
    }
]


async def test_the_files_row_follows_its_turns_result():
    session = AgentSession(task_id='t-1', prompt='p', mode='execute')
    session.note_recorded_result('Report', FILES)
    rows = await _end_turn(session, 'Done.')
    assert rows[0] == ('result', 'Report')
    assert rows[1][0] == FILES_ROLE
    assert json.loads(rows[1][1]) == FILES


async def test_files_belong_to_one_turn_only():
    session = AgentSession(task_id='t-1', prompt='p', mode='execute')
    session.note_recorded_result('Report', FILES)
    await _end_turn(session, 'Done.')
    with patch.object(session, '_send_stdin', AsyncMock(return_value=True)):
        assert await session.send_user_message('And without files?')
    assert await _end_turn(session, 'Plain.') == [('result', 'Plain.')]


async def test_a_follow_up_drops_files_its_turn_never_showed():
    session = AgentSession(task_id='t-1', prompt='p', mode='execute')
    session.note_recorded_result('Report', FILES)
    with patch.object(session, '_send_stdin', AsyncMock(return_value=True)):
        await session.send_user_message('Try again')
    assert await _end_turn(session, 'Retried.') == [('result', 'Retried.')]
