"""The unknown-field refusal speaks for the schema it guards.

The fallback hint lists TaskCreate's own fields, read from the model —
a field added to the schema shows up in the refusal without anyone
touching the text. Pinned here (red on the parent, which had no
refusal at all) so the hint cannot drift from the fields it names.
"""

import json
from unittest.mock import AsyncMock, patch

import pytest

from app.mcp_server import handle_tool_call
from app.schemas.task import TaskCreate, unknown_task_field

pytestmark = pytest.mark.unit


def test_a_name_with_an_instinct_gets_its_home():
    # The names an agent reaches for by instinct point where the thing
    # they carried belongs.
    said = unknown_task_field(['prompt'])
    assert "unknown field 'prompt'" in said, said
    assert "goes in 'description'" in said, said


def test_any_other_name_lists_the_schemas_own_fields():
    # The fallback is generated from the model: every field
    # TaskCreate has is named, so the caller sees the real menu.
    said = unknown_task_field(['zzz'])
    assert "unknown field 'zzz'" in said, said
    for field in TaskCreate.model_fields:
        assert field in said, (field, said)


async def test_the_stdio_tool_refuses_from_its_published_schema():
    # The in-task stdio door reads its allowed fields from the very
    # schema it publishes — no second hand-written list to drift. A
    # brief under an invented key is refused by name, one round.
    with patch('app.mcp_server.call_api', new_callable=AsyncMock) as api:
        api.side_effect = AssertionError('refused before the API')
        result = await handle_tool_call(
            'vibe_seller_create_task',
            {'title': 't', 'prompt': 'the brief, keyless'},
        )
    assert result.get('isError') is True, result
    got = json.loads(result['content'][0]['text'])
    assert 'error' in got, got
    assert "unknown field 'prompt'" in got['error'], got


def test_a_field_added_to_the_schema_names_itself(monkeypatch):
    """The fallback menu is generated, not maintained.

    A field added to TaskCreate shows up in the refusal without this
    text being touched — pinned by adding one that isn't there and
    requiring the hint to name it (a hand-written list stays silent
    and the field arrives undocumented).
    """
    fields = dict(TaskCreate.model_fields)
    fields['zz_added_by_a_migration'] = fields['title']
    monkeypatch.setattr(TaskCreate, 'model_fields', fields)
    said = unknown_task_field(['zzz'])
    assert 'zz_added_by_a_migration' in said, said
