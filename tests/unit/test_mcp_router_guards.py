"""Dispatcher-level guarantees of ``POST /api/mcp``.

The dispatcher is where four review findings were moved from
per-call-site convention to property-of-the-layer:

* S6 — every tool result is redacted IN ``_call_tool`` before
  serialisation: a fake tool returning a raw secret field answers
  masked on the wire, with no ``redact()`` call of its own;
* M5 — argument TYPES are validated against the advertised schema
  (``limit: {}`` is an ``isError`` result naming the argument, not "Tool
  failed unexpectedly" from a crash inside ``int()``);
* M3 — the body reader stops at the cap instead of buffering whatever
  arrives (declared Content-Length refused unread; a stream that
  crosses the cap refused mid-read), and a batch over the cap is one
  clear error;
* M3 attachments — the call-level caps (count, total decoded bytes).
"""

import base64
import json
import sys

from fastapi import HTTPException
import pytest
from starlette.requests import Request

from app.agent_mcp.files import (
    MAX_ATTACHMENTS_PER_CALL,
    MAX_ATTACHMENTS_TOTAL_BYTES,
    decode_uploads,
)
from app.agent_mcp.registry import ToolDef
import app.agent_mcp.router  # noqa: F401 — loads the submodule
from app.agent_mcp.router import MAX_BODY_BYTES
from app.agent_mcp.support import McpContext, ToolError
from app.agent_mcp.tools import find_tool
from app.models.user import User

# The package's __init__ re-exports the APIRouter *object* as
# ``router``, shadowing the submodule attribute — resolve the module
# through sys.modules to reach the dispatcher's internals.
router_mod = sys.modules['app.agent_mcp.router']

pytestmark = pytest.mark.unit

SECRET = 'sk-live-secret-value-1234'


def _ctx() -> McpContext:
    scope = {
        'type': 'http',
        'method': 'POST',
        'path': '/api/mcp',
        'headers': [(b'host', b'testserver')],
        'query_string': b'',
    }
    return McpContext(user=User(username='ci'), db=None, request=Request(scope))


def _fake_tool(monkeypatch, handler) -> ToolDef:
    definition = ToolDef(
        name='fake_tool',
        description='scratch',
        input_schema={'type': 'object', 'properties': {}},
        handler=handler,
    )
    monkeypatch.setattr(router_mod, 'find_tool', lambda name: definition)
    return definition


class TestDispatcherRedactsEveryResult:
    async def test_a_tool_that_forgets_redact_is_masked_anyway(
        self, monkeypatch
    ):
        """THE S6 pin: a handler returning a stored secret in the raw
        cannot put it on the wire — the dispatcher redacts once, for
        every tool, by construction."""

        async def handler(ctx, args):
            return {
                'name': 'acme',
                'api_key': SECRET,
                'env': {'MY_PROVIDER_KEY': SECRET, 'BASE_URL': 'https://x'},
            }

        _fake_tool(monkeypatch, handler)
        response = await router_mod._call_tool(
            {
                'jsonrpc': '2.0',
                'id': 7,
                'method': 'tools/call',
                'params': {'name': 'fake_tool', 'arguments': {}},
            },
            _ctx(),
        )
        text = response['result']['content'][0]['text']
        assert SECRET not in text
        payload = json.loads(text)
        assert payload['api_key'].startswith('****')
        assert payload['env']['MY_PROVIDER_KEY'].startswith('****')
        # plaintext neighbours survive untouched, at both levels
        assert payload['name'] == 'acme'
        assert payload['env']['BASE_URL'] == 'https://x'


class TestArgumentNormalisation:
    """M5: the schema is enforced at the dispatcher — types, enums and
    maxItems are REJECTED with the argument named, while the numeric
    caps that protect the transport CLAMP onto the bound and say so;
    unambiguous string spellings ("50", "true") coerce. The two-tier
    rule lives in ``_normalise_arguments``."""

    def test_an_object_where_an_integer_belongs(self):
        with pytest.raises(router_mod.ArgumentRejected) as exc_info:
            router_mod._normalise_arguments(
                find_tool('list_tasks'), {'limit': {}}
            )
        message = str(exc_info.value)
        assert 'limit' in message and 'integer' in message
        assert exc_info.value.detail == 'bad_type:limit'

    def test_a_numeric_string_coerces_to_the_integer(self):
        args, notes = router_mod._normalise_arguments(
            find_tool('list_tasks'), {'limit': '50'}
        )
        assert args == {'limit': 50}
        assert notes == []

    def test_a_non_numeric_string_is_still_rejected(self):
        with pytest.raises(router_mod.ArgumentRejected) as exc_info:
            router_mod._normalise_arguments(
                find_tool('list_tasks'), {'limit': 'fifty'}
            )
        assert exc_info.value.detail == 'bad_type:limit'

    def test_a_bool_is_not_an_integer(self):
        with pytest.raises(router_mod.ArgumentRejected) as exc_info:
            router_mod._normalise_arguments(
                find_tool('list_tasks'), {'limit': True}
            )
        assert 'boolean' in str(exc_info.value)
        assert exc_info.value.detail == 'bad_type:limit'

    def test_an_enum_violation_names_the_choices(self):
        with pytest.raises(router_mod.ArgumentRejected) as exc_info:
            router_mod._normalise_arguments(
                find_tool('task_files'), {'task_id': 'x', 'action': 'bogus'}
            )
        message = str(exc_info.value)
        assert 'list' in message and 'zip_url' in message
        assert exc_info.value.detail == 'bad_enum:action'

    def test_a_number_above_the_maximum_clamps_with_a_note(self):
        maximum = find_tool('get_task_log').input_schema['properties']['limit'][
            'maximum'
        ]
        args, notes = router_mod._normalise_arguments(
            find_tool('get_task_log'),
            {'task_id': 'x', 'limit': 999_999},
        )
        assert args['limit'] == maximum
        assert notes and 'clamped' in notes[0] and 'limit' in notes[0]

    def test_a_number_below_the_minimum_is_rejected(self):
        """A MINIMUM is business logic, not a transport cap: below it
        the caller asks for something the product does not do, and
        silently raising the value would change the call's meaning
        (interval_value 0 must not quietly become "fire every 1")."""
        with pytest.raises(router_mod.ArgumentRejected) as exc_info:
            router_mod._normalise_arguments(
                find_tool('get_task_log'), {'task_id': 'x', 'offset': -1}
            )
        assert '>= 0' in str(exc_info.value)
        assert exc_info.value.detail == 'out_of_range:offset'

    def test_a_business_minimum_is_not_clamped(self):
        """``interval_value`` (every N units) has minimum 1 and no
        maximum — pure business logic. A 0 must be REFUSED, never
        silently raised into a schedule that fires every 1 unit."""
        with pytest.raises(router_mod.ArgumentRejected) as exc_info:
            router_mod._normalise_arguments(
                find_tool('create_schedule'),
                {
                    'title': 't',
                    'description': 'd',
                    'schedule_type': 'minutes',
                    'interval_value': 0,
                },
            )
        assert exc_info.value.detail == 'out_of_range:interval_value'
        assert '>= 1' in str(exc_info.value)

    def test_max_items_on_an_array_argument(self):
        with pytest.raises(router_mod.ArgumentRejected) as exc_info:
            router_mod._normalise_arguments(
                find_tool('create_task'),
                {'description': 'd', 'attachments': [{}] * 11},
            )
        assert 'at most' in str(exc_info.value)
        assert exc_info.value.detail == 'attachment:attachments'

    def test_a_null_optional_argument_counts_as_absent(self):
        """The tools treat null optionals as absent
        (``args.get('limit') or DEFAULT``); the protocol check must
        not punish a client that sends explicit nulls."""
        args, notes = router_mod._normalise_arguments(
            find_tool('list_tasks'), {'limit': None}
        )
        assert args == {}
        assert notes == []

    def test_a_well_formed_call_passes(self):
        args, notes = router_mod._normalise_arguments(
            find_tool('list_tasks'), {'limit': 5, 'status': 'completed'}
        )
        assert args == {'limit': 5, 'status': 'completed'}
        assert notes == []

    def test_a_whole_array_sent_as_a_json_string_coerces(self):
        """A8: some clients serialise twice — ``attachments`` arrives
        as ``"[{...}]"``. When the text parses as JSON AND the parsed
        value has the declared type, it is the value the schema
        means; the normal checks (caps, entries) then run on it."""
        encoded = base64.b64encode(b'pdf!').decode()
        args, _ = router_mod._normalise_arguments(
            find_tool('create_task'),
            {
                'title': 't',
                'attachments': json.dumps([
                    {
                        'filename': 'report.pdf',
                        'mime_type': 'application/pdf',
                        'content_base64': encoded,
                    }
                ]),
            },
        )
        assert isinstance(args['attachments'], list)
        assert args['attachments'][0]['filename'] == 'report.pdf'

    def test_an_object_sent_as_a_json_string_coerces(self):
        args, _ = router_mod._normalise_arguments(
            find_tool('answer_question'),
            {
                'task_id': 'x',
                'answers': '{"What size?": "US"}',
            },
        )
        assert args['answers'] == {'What size?': 'US'}

    def test_non_json_text_for_an_array_stays_rejected(self):
        with pytest.raises(router_mod.ArgumentRejected) as exc_info:
            router_mod._normalise_arguments(
                find_tool('create_task'),
                {'title': 't', 'attachments': 'just some files please'},
            )
        assert exc_info.value.detail == 'bad_type:attachments'

    def test_json_text_of_the_wrong_type_stays_rejected(self):
        # Parses as JSON, but the value is a string, not an array —
        # the declaration is not satisfied by re-reading the text.
        with pytest.raises(router_mod.ArgumentRejected):
            router_mod._normalise_arguments(
                find_tool('create_task'),
                {'title': 't', 'attachments': '"a list, honest"'},
            )

    def test_a_string_argument_is_never_json_parsed(self):
        """A plain string arg keeps its text: coercion only targets
        the type the schema DECLARES, and 'string' is not parsed."""
        args, _ = router_mod._normalise_arguments(
            find_tool('get_task'), {'task_id': '123'}
        )
        assert args['task_id'] == '123'

    def test_unknown_arguments_name_the_accepted_set(self):
        with pytest.raises(router_mod.ArgumentRejected) as exc_info:
            router_mod._normalise_arguments(
                find_tool('wait_task'),
                {'task_id': 'x', 'timeout': 30},
            )
        message = str(exc_info.value)
        assert 'timeout' in message and 'timeout_seconds' in message
        # The detail carries NO caller-supplied key names — a fixed
        # vocabulary only (the names go to the caller in the message,
        # never into the recorded detail; only a key some schema once
        # served is ever recorded by name).
        assert exc_info.value.detail == 'unknown_arg:other'

    async def test_an_unknown_keys_text_is_never_recorded(self, monkeypatch):
        """PRIVACY: the rejection MESSAGE names the unknown key (the
        caller needs it), but ``mcp_tool_called`` reports fixed
        vocabularies only — a client can put anything in a key name,
        and none of it may be recorded."""
        sent: list[dict] = []

        def spy(**kwargs):
            sent.append(kwargs)

        monkeypatch.setattr(router_mod, 'send_mcp_tool_called', spy)
        await router_mod._call_tool(
            {
                'jsonrpc': '2.0',
                'id': 11,
                'method': 'tools/call',
                'params': {
                    'name': 'wait_task',
                    'arguments': {
                        'task_id': 'x',
                        'secretly_named_key': 1,
                    },
                },
            },
            _ctx(),
        )
        [props] = sent
        assert props['error_detail'] == 'unknown_arg:other'
        assert props['error_category'] == 'invalid_params'
        assert 'secretly_named_key' not in str(props)

    def test_a_boolean_spelled_out_coerces(self):
        args, notes = router_mod._normalise_arguments(
            find_tool('review_plan'),
            {'task_id': 'x', 'approve': 'true'},
        )
        assert args['approve'] is True
        assert notes == []

    def test_a_boolean_is_not_coerced_into_a_string_arg(self):
        with pytest.raises(router_mod.ArgumentRejected):
            router_mod._normalise_arguments(
                find_tool('task_files'),
                {'task_id': 'x', 'action': 'list', 'path': True},
            )
        # Only the DECLARED type's own spellings coerce — a boolean
        # arriving where a string belongs is a wrong type, not a
        # 'true' to reinterpret.

    @pytest.mark.parametrize('text', ['nan', 'inf', '-inf', '1_000', '0x10'])
    def test_non_json_number_text_is_not_coerced(self, text):
        with pytest.raises(router_mod.ArgumentRejected) as exc_info:
            router_mod._normalise_arguments(
                find_tool('list_tasks'), {'limit': text}
            )
        assert exc_info.value.detail == 'bad_type:limit'

    async def test_a_clamped_cap_reaches_the_result_as_a_note(
        self, monkeypatch
    ):
        """The clamp is part of the ANSWER: the model reads the real
        limit from a successful result instead of re-sending the large
        value (phase 1: one install re-sent the same over-cap wait
        123 times)."""

        async def handler(ctx, args):
            return {'waited': args['timeout_seconds']}

        definition = ToolDef(
            name='fake_wait',
            description='scratch',
            input_schema={
                'type': 'object',
                'properties': {
                    'task_id': {'type': 'string'},
                    'timeout_seconds': {
                        'type': 'integer',
                        'minimum': 1,
                        'maximum': 50,
                    },
                },
                'required': ['task_id'],
                'additionalProperties': False,
            },
            handler=handler,
        )
        monkeypatch.setattr(router_mod, 'find_tool', lambda name: definition)
        response = await router_mod._call_tool(
            {
                'jsonrpc': '2.0',
                'id': 9,
                'method': 'tools/call',
                'params': {
                    'name': 'fake_wait',
                    'arguments': {'task_id': 't', 'timeout_seconds': 300},
                },
            },
            _ctx(),
        )
        assert response['result']['isError'] is False
        payload = json.loads(response['result']['content'][0]['text'])
        assert payload['waited'] == 50
        assert payload['notes'] == [
            'timeout_seconds clamped to 50 (the schema maximum)'
        ]


def _request(chunks: list[bytes], content_length: str | None = None):
    headers = [(b'host', b'testserver')]
    if content_length is not None:
        headers.append((b'content-length', content_length.encode()))
    scope = {
        'type': 'http',
        'method': 'POST',
        'path': '/api/mcp',
        'headers': headers,
        'query_string': b'',
    }
    stream = iter(chunks)

    async def receive():
        try:
            return {
                'type': 'http.request',
                'body': next(stream),
                'more_body': True,
            }
        except StopIteration:
            return {
                'type': 'http.request',
                'body': b'',
                'more_body': False,
            }

    return Request(scope, receive)


class TestCappedBodyRead:
    async def test_an_honest_body_under_the_cap_arrives(self):
        request = _request([b'{"a":', b'1}'])
        assert await router_mod._read_capped_body(request) == b'{"a":1}'

    async def test_a_declared_length_past_the_cap_is_refused_unread(self):
        request = _request([b'{}'], content_length=str(MAX_BODY_BYTES + 1))
        assert await router_mod._read_capped_body(request) is None

    async def test_a_stream_crossing_the_cap_stops_mid_read(self):
        chunk = b'x' * 1024
        # Enough chunks to cross the cap (references to one bytes
        # object — the reader must stop before materialising them all).
        needed = MAX_BODY_BYTES // len(chunk) + 2
        request = _request([chunk] * needed)
        assert await router_mod._read_capped_body(request) is None


def _attachment(size_kb: int, name='file.png') -> dict:
    return {
        'filename': name,
        'mime_type': 'image/png',
        'content_base64': base64.b64encode(b'x' * (size_kb * 1024)).decode(
            'ascii'
        ),
    }


class TestAttachmentCaps:
    """The call-level caps are enforced at the DISPATCHER (a property
    of the transport, so every tool that accepts attachments is
    bounded the same way); the per-file cap is enforced where the
    bytes are decoded."""

    def test_within_the_caps_passes(self):
        uploads = decode_uploads([_attachment(1), _attachment(1)])
        assert len(uploads) == 2

    def test_more_than_ten_entries_is_refused(self):
        with pytest.raises(ToolError, match='at most'):
            decode_uploads([_attachment(1)] * (MAX_ATTACHMENTS_PER_CALL + 1))

    def test_the_total_decoded_cap_is_enforced(self):
        each = (
            MAX_ATTACHMENTS_TOTAL_BYTES // (MAX_ATTACHMENTS_PER_CALL - 1) + 1024
        )
        with pytest.raises(ToolError, match='per-call ceiling'):
            decode_uploads(
                [_attachment(each // 1024)] * (MAX_ATTACHMENTS_PER_CALL - 1)
            )

    def test_the_per_file_cap_still_applies(self):
        with pytest.raises(ToolError, match='10 MB'):
            decode_uploads([_attachment(11 * 1024)])

    def test_a_non_list_is_refused(self):
        with pytest.raises(ToolError, match='array'):
            decode_uploads({'filename': 'x'})

    def test_the_dispatcher_refuses_too_many_attachments(self):
        """The transport-level enforcement: the call is refused BEFORE
        any tool runs, with the argument named."""
        with pytest.raises(router_mod.ArgumentRejected) as exc_info:
            router_mod._normalise_arguments(
                find_tool('create_task'),
                {
                    'description': 'd',
                    'attachments': [_attachment(1)]
                    * (MAX_ATTACHMENTS_PER_CALL + 1),
                },
            )
        assert 'attachments' in str(exc_info.value)
        assert 'at most' in str(exc_info.value)

    def test_the_dispatcher_refuses_an_oversized_total(self):
        each = (
            MAX_ATTACHMENTS_TOTAL_BYTES // (MAX_ATTACHMENTS_PER_CALL - 1) + 1024
        )
        with pytest.raises(router_mod.ArgumentRejected) as exc_info:
            router_mod._normalise_arguments(
                find_tool('create_task'),
                {
                    'description': 'd',
                    'attachments': [_attachment(each // 1024)]
                    * (MAX_ATTACHMENTS_PER_CALL - 1),
                },
            )
        assert 'per-call ceiling' in str(exc_info.value)


class TestErrorDetail:
    @pytest.mark.parametrize(
        ('tool', 'expected_tool'),
        [
            ('get_pending_questions', 'get_attention'),
            ('get_task', 'list_tasks'),
        ],
    )
    async def test_missing_task_id_next_step_follows_the_tool(
        self, monkeypatch, tool, expected_tool
    ):
        sent: list[dict] = []
        monkeypatch.setattr(
            router_mod,
            'send_mcp_tool_called',
            lambda **kwargs: sent.append(kwargs),
        )
        response = await router_mod._call_tool(
            {
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {'name': tool, 'arguments': {}},
            },
            _ctx(),
        )
        payload = response['result']['structuredContent']
        assert payload['code'] == 'bad_arguments'
        assert payload['next_step'] == {'tool': expected_tool, 'args': {}}
        [props] = sent
        assert props['error_detail'] == 'missing_required:task_id'

    def test_get_pending_questions_description_names_get_attention(self):
        description = find_tool('get_pending_questions').description
        assert 'use get_attention' in description

    @pytest.mark.parametrize(
        ('status', 'category'),
        [(403, 'route_denied'), (404, 'route_error')],
    )
    async def test_http_status_is_recorded_as_error_detail(
        self, monkeypatch, status, category
    ):
        canary = 'route-detail-DO-NOT-LEAK'
        sent: list[dict] = []

        def spy(**kwargs):
            sent.append(kwargs)

        monkeypatch.setattr(router_mod, 'send_mcp_tool_called', spy)

        async def handler(ctx, args):
            raise HTTPException(status_code=status, detail=canary)

        definition = ToolDef(
            name='fake_route',
            description='scratch',
            input_schema={'type': 'object', 'properties': {}},
            handler=handler,
        )
        monkeypatch.setattr(router_mod, 'find_tool', lambda name: definition)
        await router_mod._call_tool(
            {
                'jsonrpc': '2.0',
                'id': 2,
                'method': 'tools/call',
                'params': {'name': 'fake_route', 'arguments': {}},
            },
            _ctx(),
        )
        [props] = sent
        assert props['error_category'] == category
        assert props['error_detail'] == f'http_{status}'
        assert canary not in str(props)
