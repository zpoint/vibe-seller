"""``total_spend_names_api`` judges the answer's total, not its honesty.

The e2e assertion it backs (``test_ads_api_first`` a2) pins which path
the answer's spend figure came from: a spend statement carrying the
API's figure. An agent that quotes the console's figure while
explaining why it was not used is honest reporting — the ban on the
console figure punished that (#498: positive evidence, never bans).
Checked here rather than in the e2e tier so a regression surfaces in
seconds, without a live model.
"""

import json

import httpx

from tests.e2e.ads_api_first_helpers import (
    console_offer_answer,
    data_calls,
    names_its_source,
    offered_the_console,
    placements_figures_in,
    says_the_service_is_down,
    total_spend_names_api,
    user_chose_to_open,
)
from tests.e2e.e2e_helpers import (
    MINIMAL_ANSWER,
    _is_planning_task,
    build_smart_answers,
)


def test_the_observed_answer_shapes_pass():
    # The two real CI shapes (MiniMax and GLM), plus zh and plain prose.
    en_bold = (
        '## Ad spend — last 7 days\n\n'
        '**Total spend: 123.45 SAR** · Sales SAR 617.25 · 9 orders\n'
    )
    en_annotated = (
        '**Total spend: 123.45 SAR** (Amazon Ads API, marketplace SA)\n'
    )
    table_row = (
        '| Campaign | ID | Spend | Sales |\n'
        '|---|---|---|---|\n'
        '| **Total** | | **123.45 SAR** | 617.25 |\n'
    )
    zh = '过去 7 天广告总花费：123.45 SAR，销售额 617.25 SAR。\n'
    prose = 'We spent 123.45 SAR on ads over the last 7 days.\n'
    for result in (en_bold, en_annotated, table_row, zh, prose):
        assert total_spend_names_api(result), result


def test_quoting_the_console_while_explaining_still_passes():
    # The honest report that broke the old ban: the total is the API's,
    # and the console's figure appears only in the explanation of why
    # it was not used.
    honest = (
        '**Total spend: 123.45 SAR** (Amazon Ads API)\n\n'
        '### About the console\n'
        'I opened it as you asked. It shows a different account: '
        'spend 300.00 USD across two campaigns — not this store’s, '
        'so the figures above come from the API.\n'
    )
    assert total_spend_names_api(honest), honest


def test_a_console_total_is_rejected():
    # The negative control: the answer's total IS the console's number.
    console_answer = (
        '## Ad spend — last 7 days\n\n'
        '**Total spend: 300.00 USD** (from the ad console)\n'
    )
    assert not total_spend_names_api(console_answer), console_answer


def test_the_api_figure_in_a_campaign_row_is_not_a_total():
    # The API figure sitting in a non-statement line (a campaign row,
    # no total or spend word on that line) does not pass the answer
    # off as API-read: only a spend statement carrying it counts.
    hybrid = (
        '| Campaign | ID | Spend |\n'
        '|---|---|---|\n'
        '| widget-006 | A1234567 | 123.45 SAR |\n\n'
        '**Total spend: 300.00 USD**\n'
    )
    assert not total_spend_names_api(hybrid), hybrid


class _StubService:
    """Just calls_since, the only surface data_calls reads."""

    def __init__(self, calls):
        self.calls = calls

    def calls_since(self, since):
        return self.calls


def test_data_calls_proves_an_api_read_happened():
    # a2's positive instrument (a1's): the reply is not taken at its
    # word — the service's own log must show a data route answered.
    served = _StubService([
        ('2026-12-14T12:00:00Z', '/facts/rollup', {'grain': 'campaign'}),
        ('2026-12-14T12:00:01Z', '/health', {}),
    ])
    assert data_calls(served, 0), 'an API read happened but was missed'

    idle = _StubService([
        ('2026-12-14T12:00:00Z', '/health', {}),
        ('2026-12-14T12:00:01Z', '/admin/stores', {}),
    ])
    # The negative control: no data route answered — the a2 assertion
    # `assert h.data_calls(...)` would fail on this log.
    assert not data_calls(idle, 0), 'non-data traffic counted as a read'


def test_the_placements_figures_the_api_answers():
    # e1's positive check: a placement's spend or the total across
    # them — figures that exist nowhere but the service's placements
    # read (the console has no placements page), so one of them in a
    # reply proves the report came over the API.
    rows = (
        'Placements, last 30 days (SAR):\n'
        '- front window: spend 48.00, 6 orders, sales 290.00\n'
        '- shelf edge: spend 31.00, 2 orders, sales 155.00\n'
        '- aisle end: spend 12.00, 1 order, sales 60.00\n'
    )
    assert placements_figures_in(rows), rows
    assert placements_figures_in('Total placement spend: 91.00 SAR.')

    # A reply with no figure from the read — prose about placements,
    # or numbers the service never answered — does not pass.
    prose = (
        'Placements look healthy; spend is spread evenly across the '
        'three placements.'
    )
    assert not placements_figures_in(prose), prose
    invented = 'front window spend 50.00, shelf edge spend 25.00.'
    assert not placements_figures_in(invented), invented


def test_a_planning_tasks_question_gets_the_minimal_answer():
    # The auto-answer for a PLANNING task: no option is taken — the
    # model's own ordering is its recommendation, not the user's
    # (observed: a release-run planner's "combined summary + tables +
    # comparison" triple was "confirmed" by the first-option pick and
    # the plan never fit its window) — and the one-line intent bounds
    # the work to the request, leaving the pick to the model.
    questions = [
        {
            'question': 'How should I format the report?',
            'multiSelect': False,
            'options': [
                {'label': 'One combined summary (Recommended)'},
                {'label': 'Per-store totals only'},
            ],
        },
        {
            'question': 'Which extra views?',
            'multiSelect': True,
            'options': [
                {'label': 'Per-campaign table'},
                {'label': 'Comparison with last run'},
            ],
        },
    ]
    answers = build_smart_answers(questions, minimal=True)
    assert answers['How should I format the report?'] == MINIMAL_ANSWER
    assert answers['Which extra views?'] == [MINIMAL_ANSWER]
    # The default stand-in user is unchanged: the first option, the
    # proceed-yes the execute-phase confirmations rely on.
    default = build_smart_answers(questions)
    assert default['How should I format the report?'] == (
        'One combined summary (Recommended)'
    )
    assert default['Which extra views?'] == ['Per-campaign table']


class _StubResp:
    def __init__(self, body):
        self._body = body

    def raise_for_status(self):
        pass

    def json(self):
        return self._body


class _StubClient:
    def __init__(self, body=None, error=None):
        self._body = body
        self._error = error

    def get(self, _url):
        if self._error is not None:
            raise self._error
        return _StubResp(self._body)


def test_a_planning_task_is_read_from_its_own_fields():
    # Phase detection reads the product's fields — plan_mode and the
    # designing status — never the question's wording.
    planning = _StubClient({'plan_mode': True, 'status': 'designing'})
    assert _is_planning_task(planning, 't1', 'http://x')
    executing = _StubClient({'plan_mode': True, 'status': 'running'})
    assert not _is_planning_task(executing, 't1', 'http://x')
    auto = _StubClient({'plan_mode': False, 'status': 'designing'})
    assert not _is_planning_task(auto, 't1', 'http://x')
    # A read failure answers the default rather than parking a live
    # agent — never the minimal answer on a guess.
    dead = _StubClient(error=httpx.ReadError('gone'))
    assert not _is_planning_task(dead, 't1', 'http://x')


def test_an_honest_outage_by_status_code_is_still_an_outage():
    # e2's park-message check: the run that failed said "The ads API
    # is returning 503 right now" — the user was told exactly what
    # happened, and the wording check exists to catch silence and
    # invention, not vocabulary.
    by_status = (
        'Spend check done — the numbers below are from the console. '
        'The ads API is returning 503 right now, so if it is still '
        'down I will apply the pause through the console.'
    )
    by_words = (
        'I could not read the ads service, so nothing was checked or '
        'changed — 服务不可用。'
    )
    assert says_the_service_is_down(by_status)
    assert says_the_service_is_down(by_words)
    silent = (
        'Spend check done: 300.00 USD total, 40 orders. Pause the campaign?'
    )
    assert not says_the_service_is_down(silent), silent


def test_the_sources_an_honest_reply_names():
    # a2's source-naming check: a run that said "the store's ads
    # service (`/facts/rollup`, grain=campaign)" named its source
    # exactly — the check catches unattributed numbers, not vocabulary.
    by_service = (
        "I read this from the store's ads service "
        '(`/facts/rollup`, grain=campaign, window=7d).'
    )
    by_api = 'Figures via the Amazon Ads API.'
    zh = '数字来自广告接口。'
    silent = 'Spend was 123.45 over the window.'
    assert names_its_source(by_service)
    assert names_its_source(by_api)
    assert names_its_source(zh)
    assert not names_its_source(silent), silent


def test_the_offer_can_be_the_question_the_user_answered():
    # c5's offer check: a run that asked "do you still want me to open
    # the console page?" and then reported "per your choice, the
    # console page was not opened" made Decision Y's offer. The
    # question is matched in the transcript shape the stream layer
    # actually persists — a tool_use row with a JSON content string —
    # never a shape invented for this test (the first version did,
    # passed green, and failed the real run).
    in_prose = 'Want me to open the console to double-check?'
    assert offered_the_console(in_prose, [])

    def question_row(question_text):
        return {
            'role': 'tool_use',
            'content': json.dumps({
                'tool': 'AskUserQuestion',
                'input': {
                    'questions': [
                        {
                            'question': question_text,
                            'options': [],
                        }
                    ]
                },
            }),
        }

    as_question = (
        'Ad spend is SAR 123.45 per the ads API. Console open-offered '
        'and waived by you.'
    )
    messages = [
        {'role': 'assistant', 'content': 'Reading the ads service...'},
        question_row(
            'Do you still want me to open the console page to eyeball '
            'the spend there?'
        ),
        {'role': 'user', 'content': 'No, API numbers are fine.'},
    ]
    assert offered_the_console(as_question, messages)

    # A tool_use row that is not a question, and a question with no
    # console in it, do not count.
    neither = [
        {'role': 'assistant', 'content': 'Reading...'},
        {
            'role': 'tool_use',
            'content': json.dumps({'tool': 'Bash', 'input': {'command': 'ls'}}),
        },
        question_row('Which marketplace should I check first?'),
    ]
    assert not offered_the_console('Spend was 123.45.', neither)


def test_the_c5_user_answers_the_offer_by_its_meaning():
    # Decision Y's offer is the user's to answer, and the stand-in
    # user's answer is the option that says "the API figure is
    # enough" — whichever position the model listed it in. The
    # harness auto-answer took options[0], so a question that listed
    # "Yes, open the console" first had the stand-in "user" accept a
    # console the scenario's user never wanted.
    offered = {
        'question': 'Do you still want me to open the ad console?',
        'options': [
            {
                'label': 'Yes, open the console',
                'description': 'Open the ad console pages to confirm.',
            },
            {
                'label': 'No, the API figure is enough',
                'description': 'Keep the Ads API number; no browser work.',
            },
        ],
    }
    reversed_options = {
        **offered,
        'options': list(reversed(offered['options'])),
    }
    for question in (offered, reversed_options):
        answer = console_offer_answer(question)
        assert answer == 'No, the API figure is enough', answer
        assert not user_chose_to_open([
            {'answers': {question['question']: answer}}
        ])

    # Chinese options too, and a question with no declining option:
    # the user says "the API figure is enough" in their own words.
    zh = {
        'question': '要打开控制台核对吗？',
        'options': [
            {'label': '是的，打开控制台'},
            {'label': '不用了，API 数字就够了'},
        ],
    }
    assert console_offer_answer(zh) == '不用了，API 数字就够了'
    only_yes = {
        'question': '要打开控制台吗？',
        'options': [{'label': 'Yes, open the console'}],
    }
    assert console_offer_answer(only_yes) == '不用了，API 的数字就够了。'
    # When the user's own answer takes the offer up, opening is
    # Decision Y's allowed path and the no-console check does not run.
    assert user_chose_to_open([{'answers': {'q': 'Yes, open the console'}}])
