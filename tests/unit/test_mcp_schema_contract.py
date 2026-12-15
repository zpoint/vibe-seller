"""The registry-wide schema contract: valid calls are never refused.

The advertised ``inputSchema`` is a promise: any arguments that are
valid under it must pass the dispatcher's normaliser, and every
rejection must name the argument and the accepted values (the model
reads that text to fix the call). This test generates calls FROM the
schemas themselves — boundary values for declared bounds, every enum
value, nulls for optionals — so a schema edit cannot quietly outrun
the validator: the two are one contract, enforced in one place
(``router._normalise_arguments``).

Deliberately unit-level (the normaliser directly, no HTTP, no
handlers): the contract under test is argument acceptance, not what a
handler does with accepted arguments (the workflow tier pins that).
"""

import json
import sys

import pytest

from app.agent_mcp.registry import tool_definitions
import app.agent_mcp.router  # noqa: F401 — loads the submodule
from app.agent_mcp.tools import find_tool

# The package's __init__ re-exports the APIRouter *object* as
# ``router``, shadowing the submodule attribute — resolve the module
# through sys.modules to reach the dispatcher's internals.
router_mod = sys.modules['app.agent_mcp.router']

pytestmark = pytest.mark.unit


def _example_values(spec: dict) -> list:
    """Every value worth trying for one property, from its schema.

    Enum values, the declared bounds, one plain value per type. ``None``
    is skipped here (null is "absent", tried separately per tool) and
    so are object items inside arrays — an empty array is the valid
    array under any ``items``.
    """
    if 'enum' in spec:
        return [value for value in spec['enum'] if value is not None]
    declared = spec.get('type')
    types = {declared} if isinstance(declared, str) else set(declared or ())
    values = []
    if 'integer' in types:
        values.append(spec.get('minimum', 1))
        if 'maximum' in spec:
            values.append(spec['maximum'])
    if 'number' in types:
        values.append(spec.get('minimum', 1.5))
        if 'maximum' in spec:
            values.append(spec['maximum'])
    if 'boolean' in types:
        values.extend([True, False])
    if 'string' in types:
        values.append('example')
    if 'array' in types:
        values.append([])
    if 'object' in types:
        values.append({})
    return values


def _base_call(definition) -> dict:
    """A minimal valid call: every required property, one example."""
    schema = definition.input_schema
    arguments = {}
    for name in schema.get('required', []):
        candidates = _example_values(schema['properties'][name])
        assert candidates, f'{definition.name}: required {name} has no value'
        arguments[name] = candidates[0]
    return arguments


def _tools():
    return [find_tool(t['name']) for t in tool_definitions()]


@pytest.mark.parametrize('definition', _tools(), ids=lambda d: d.name)
class TestSchemaValidCallsPass:
    def test_the_base_call_passes(self, definition):
        arguments, notes = router_mod._normalise_arguments(
            definition, _base_call(definition)
        )
        assert isinstance(arguments, dict)
        assert isinstance(notes, list)

    def test_every_enum_value_is_accepted(self, definition):
        base = _base_call(definition)
        for name, spec in definition.input_schema['properties'].items():
            if 'enum' not in spec:
                continue
            for value in _example_values(spec):
                arguments, _ = router_mod._normalise_arguments(
                    definition, {**base, name: value}
                )
                assert arguments[name] == value, (definition.name, name)

    def test_array_and_object_arguments_accept_their_json_string_form(
        self, definition
    ):
        """A8, registry-wide: a client that serialises twice sends an
        array/object argument as a JSON string — the schema-valid
        value's JSON spelling must pass wherever the schema declares
        that type. (Only list/dict values are in scope: a mixed-type
        property's STRING value is legitimately sent as plain text,
        and its JSON spelling is just another string, not a coercion
        case.)"""
        base = _base_call(definition)
        for name, spec in definition.input_schema['properties'].items():
            declared = spec.get('type')
            types = (
                {declared} if isinstance(declared, str) else set(declared or ())
            )
            if not ({'array', 'object'} & types):
                continue
            for value in _example_values(spec):
                if not isinstance(value, list | dict):
                    continue
                arguments, _ = router_mod._normalise_arguments(
                    definition, {**base, name: json.dumps(value)}
                )
                assert arguments[name] == value, (definition.name, name)

    def test_declared_bounds_are_accepted(self, definition):
        base = _base_call(definition)
        for name, spec in definition.input_schema['properties'].items():
            for value in _example_values(spec):
                arguments, _ = router_mod._normalise_arguments(
                    definition, {**base, name: value}
                )
                assert arguments[name] == value, (definition.name, name)

    def test_null_optionals_count_as_absent(self, definition):
        required = set(definition.input_schema.get('required', []))
        base = _base_call(definition)
        for name in definition.input_schema['properties']:
            if name in required:
                continue
            arguments, _ = router_mod._normalise_arguments(
                definition, {**base, name: None}
            )
            assert name not in arguments


class TestSchemaSizesStayUnderTheCompactionLine:
    """A6: Codex COMPACTS an input schema past 5 KB
    (tool_input_schema_max_bytes, default 5000 UTF-8 bytes) — a
    compacted schema silently loses the detail our arguments carry.
    Every schema stays under that line; the whole tools/list payload
    is bounded too (and its actual size is reported in the M9
    report)."""

    COMPACT_LINE = 5000

    @pytest.mark.parametrize('definition', _tools(), ids=lambda d: d.name)
    def test_every_input_schema_is_under_the_line(self, definition):
        size = len(json.dumps(definition.input_schema).encode('utf-8'))
        assert size < self.COMPACT_LINE, (definition.name, size)

    def test_the_tools_list_payload_is_bounded(self):
        payload = json.dumps({'tools': tool_definitions()}).encode('utf-8')
        # A sanity bound well under any client's message limit; the
        # exact number is reported, not pinned, so adding a tool does
        # not break the test — crossing the bound does.
        assert len(payload) < 128 * 1024, len(payload)


@pytest.mark.parametrize('definition', _tools(), ids=lambda d: d.name)
class TestRejectionsNameTheFix:
    def test_an_unknown_argument_names_the_accepted_set(self, definition):
        with pytest.raises(router_mod.ArgumentRejected) as exc_info:
            router_mod._normalise_arguments(
                definition, {**_base_call(definition), 'zzz_scratch': 1}
            )
        message = str(exc_info.value)
        assert 'zzz_scratch' in message, definition.name
        # Every accepted argument is listed, so the model can rename.
        for name in definition.input_schema['properties']:
            assert name in message, (definition.name, name)
        # The detail is a fixed vocabulary: an unknown key the caller
        # typed is never echoed — only a key some tool's schema once
        # served is recorded by name, everything else is 'other'.
        assert exc_info.value.detail == 'unknown_arg:other'
        assert 'zzz_scratch' not in exc_info.value.detail

    def test_a_missing_required_argument_is_named(self, definition):
        required = definition.input_schema.get('required', [])
        if not required:
            pytest.skip('no required arguments')
        base = _base_call(definition)
        dropped = required[0]
        del base[dropped]
        with pytest.raises(router_mod.ArgumentRejected) as exc_info:
            router_mod._normalise_arguments(definition, base)
        assert dropped in str(exc_info.value), definition.name
        assert exc_info.value.detail.startswith('missing_required:')


class TestMaximumsAreAnExplicitAllowlist:
    """Only a declared ``maximum`` clamps — and every maximum the
    toolset declares is a TRANSPORT cap (a page size, a wait length
    under the ~60 s client tool timeout), not business logic. A
    MINIMUM never clamps (below it is a rejection: the caller asked
    for something the product does not do). This allowlist makes a
    future BUSINESS maximum a deliberate decision: adding one here
    means choosing that an over-ask lands on the cap instead of being
    refused."""

    CLAMPED_CAPS = {
        ('get_task_log', 'limit'),
        ('list_tasks', 'limit'),
        ('read_knowledge', 'limit'),
        ('read_knowledge', 'read_limit'),
        ('task_files', 'read_limit'),
        ('wait_task', 'timeout_seconds'),
        ('workspace_assistant', 'wait_seconds'),
        ('workspace_file', 'limit'),
        ('workspace_file', 'read_limit'),
        ('workspace_file', 'max_count'),
    }

    def test_every_declared_maximum_is_on_the_allowlist(self):
        declared = {
            (definition.name, name)
            for definition in _tools()
            for name, spec in (
                definition.input_schema.get('properties', {}).items()
            )
            if 'maximum' in spec
        }
        assert declared == self.CLAMPED_CAPS

    def test_no_business_argument_declares_a_maximum(self):
        """The recurrence intervals (business logic) stay
        minimum-only: an over-ask there must remain a refusal, so it
        can never appear on the clamp allowlist."""
        for definition in _tools():
            for name, spec in definition.input_schema.get(
                'properties', {}
            ).items():
                if name == 'interval_value':
                    assert 'maximum' not in spec, (definition.name, name)


class TestRejectionsNameTheFixTypedArguments:
    """A wrong type names its argument — the shape phase 1 saw fail
    268 times without the model ever being told why."""

    @pytest.mark.parametrize(
        'tool,argument,bad_value',
        [
            ('get_task', 'task_id', 12345),
            ('wait_task', 'timeout_seconds', []),
            ('list_tasks', 'limit', {}),
            ('task_files', 'path', True),
            ('workspace_file', 'action', 7),
        ],
    )
    def test_a_wrong_type_names_the_argument(self, tool, argument, bad_value):
        base = _base_call(find_tool(tool))
        with pytest.raises(router_mod.ArgumentRejected) as exc_info:
            router_mod._normalise_arguments(
                find_tool(tool), {**base, argument: bad_value}
            )
        assert argument in str(exc_info.value)
        assert exc_info.value.detail == f'bad_type:{argument}'
