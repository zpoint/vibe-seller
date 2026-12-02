"""Workflow: a task agent's file operations on the shared workspace.

Production (Nov–Dec 2026): the agent's only write tool replaced a file
whole, so agents meaning to ADD a few lines rewrote a 1,700-line shared
note with just their new section. Pinned here through the real routes
(``task_id`` = an agent write; none = the UI):

- append adds and keeps everything that was there (and creates a file);
- edit replaces exactly one passage;
- a system file is never emptied by an agent, whichever operation and
  however the path is spelled — the one enforced rule;
- a whole-file write is NOT refused otherwise (user decision 2026-12-02:
  an agent that insists may overwrite; the history keeps the old one);
- concurrent appends all land;
- a person in the UI is not held to any of it.
"""

import asyncio
import uuid

import pytest

pytestmark = pytest.mark.workflow

NOTES = 'stores/acme/notes.md'
BODY = '# Notes for acme\n\nmargin: 40\nReports live under Reports.\n'


def _agent() -> str:
    return uuid.uuid4().hex


async def _seed(client, path=NOTES, content=BODY):
    r = await client.put(
        f'/api/workspace/file?path={path}', json={'content': content}
    )
    assert r.status_code == 200, r.text


async def _read(client, path=NOTES) -> str:
    r = await client.get(f'/api/workspace/file?path={path}')
    assert r.status_code == 200, r.text
    return r.json()['content']


class TestAppend:
    async def test_append_keeps_what_was_there(
        self, admin_client, mock_workspace
    ):
        await _seed(admin_client)
        r = await admin_client.post(
            f'/api/workspace/file/append?path={NOTES}&task_id={_agent()}',
            json={'content': '### Case log\nUse /cu/case-lobby.'},
        )
        assert r.status_code == 200, r.text
        assert (
            await _read(admin_client)
            == BODY + '### Case log\nUse /cu/case-lobby.\n'
        )
        assert r.json()['line_count'] == 6

    async def test_append_creates_a_missing_file(
        self, admin_client, mock_workspace
    ):
        r = await admin_client.post(
            f'/api/workspace/file/append?path=knowledge/notes.md&task_id={_agent()}',
            json={'content': '# Shared notes'},
        )
        assert r.status_code == 200, r.text
        assert (
            await _read(admin_client, 'knowledge/notes.md')
            == '# Shared notes\n'
        )

    async def test_concurrent_appends_all_land(
        self, admin_client, mock_workspace
    ):
        await _seed(admin_client)
        lines = [f'lesson {i}' for i in range(20)]
        rs = await asyncio.gather(
            *(
                admin_client.post(
                    f'/api/workspace/file/append?path={NOTES}&task_id={_agent()}',
                    json={'content': line},
                )
                for line in lines
            )
        )
        assert all(r.status_code == 200 for r in rs), [r.text for r in rs]
        text = await _read(admin_client)
        assert text.startswith(BODY)
        assert sorted(text[len(BODY) :].splitlines()) == sorted(lines)

    async def test_a_catalog_is_never_appended(
        self, admin_client, mock_workspace
    ):
        r = await admin_client.post(
            f'/api/workspace/file/append?path=knowledge/CATALOG.md&task_id={_agent()}',
            json={'content': '| x | | y |'},
        )
        assert r.status_code == 400
        assert 'write it whole' in r.text


class TestEdit:
    async def test_edit_replaces_one_passage(
        self, admin_client, mock_workspace
    ):
        await _seed(admin_client)
        r = await admin_client.post(
            f'/api/workspace/file/edit?path={NOTES}&task_id={_agent()}',
            json={'old_string': 'margin: 40', 'new_string': 'margin: 35'},
        )
        assert r.status_code == 200, r.text
        assert await _read(admin_client) == BODY.replace(
            'margin: 40', 'margin: 35'
        )

    async def test_a_missing_passage_changes_nothing(
        self, admin_client, mock_workspace
    ):
        await _seed(admin_client)
        r = await admin_client.post(
            f'/api/workspace/file/edit?path={NOTES}&task_id={_agent()}',
            json={'old_string': 'margin: 99', 'new_string': 'margin: 35'},
        )
        assert r.status_code == 400
        assert await _read(admin_client) == BODY


class TestWholeFileWrite:
    async def test_an_agent_may_replace_a_note_whole(
        self, admin_client, mock_workspace
    ):
        # user decision 2026-12-02: only deleting or emptying a system
        # file is refused; an overwrite is the agent's call
        await _seed(admin_client)
        r = await admin_client.put(
            f'/api/workspace/file?path={NOTES}&task_id={_agent()}',
            json={'content': 'placeholder'},
        )
        assert r.status_code == 200, r.text
        assert await _read(admin_client) == 'placeholder'


class TestSystemFilesNeverEmptied:
    async def test_write(self, admin_client, mock_workspace):
        await _seed(admin_client)
        r = await admin_client.put(
            f'/api/workspace/file?path={NOTES}&task_id={_agent()}',
            json={'content': '\n'},
        )
        assert r.status_code == 400
        assert 'never deleted or emptied' in r.text
        assert await _read(admin_client) == BODY

    @pytest.mark.parametrize(
        'spelling',
        [
            './stores/acme/notes.md',
            'stores//acme/notes.md',
            '{root}/stores/acme/notes.md',
        ],
    )
    async def test_every_spelling(self, admin_client, mock_workspace, spelling):
        await _seed(admin_client)
        path = spelling.format(root=mock_workspace.root)
        r = await admin_client.put(
            f'/api/workspace/file?path={path}&task_id={_agent()}',
            json={'content': ''},
        )
        assert r.status_code == 400, r.text
        assert await _read(admin_client) == BODY

    async def test_edit(self, admin_client, mock_workspace):
        await _seed(admin_client, content='margin: 40\n')
        r = await admin_client.post(
            f'/api/workspace/file/edit?path={NOTES}&task_id={_agent()}',
            json={'old_string': 'margin: 40\n', 'new_string': ''},
        )
        assert r.status_code == 400
        assert 'never deleted or emptied' in r.text

    async def test_delete_lines(self, admin_client, mock_workspace):
        await _seed(admin_client)
        r = await admin_client.post(
            f'/api/workspace/file/delete-lines?path={NOTES}&task_id={_agent()}',
            json={'line_count': 4, 'ranges': [[1, 4]]},
        )
        assert r.status_code == 400
        assert 'never deleted or emptied' in r.text
        assert await _read(admin_client) == BODY


class TestTheUserIsNotHeldToAgentRules:
    async def test_the_ui_replaces_and_empties_freely(
        self, admin_client, mock_workspace
    ):
        await _seed(admin_client)
        await _seed(admin_client, content='placeholder')
        assert await _read(admin_client) == 'placeholder'
        await _seed(admin_client, content='')
        assert await _read(admin_client) == ''
