"""Unit: the eval's answer_grounded predicate (spec owner's ruling).

The predicate decides whether a report answer is grounded in the
run's file: the report ID quoted, or every money figure it states
present in the server's CSV. These are the negative controls — an
invented figure must fail, a file figure must pass, the ID alone
must pass, and a figure-free answer must pass (the byte-equal
download is the deliverable).
"""

import importlib
import json
from pathlib import Path
import tempfile

import pytest

from app.agent_mcp.errors import _tool_error  # noqa: PLC2701
from app.agent_mcp.support import (
    ErrorCode,
    ToolError,
    ask_user_step,
)
from tests.e2e import mock_cli
from tests.e2e.mcp_eval import cases as cases_mod
from tests.e2e.mcp_eval.run_eval import _pick_reply

pytestmark = [pytest.mark.unit]


class _Ctx:
    """The minimal context _answer_grounded reads."""

    def __init__(self, codeword: str, csv_text: str):
        self.codeword = codeword
        self._csv = csv_text

    def tasks(self):
        return []

    def task_workspace(self, _task_id):
        return Path('/nonexistent')


def _ctx(csv_text: str = '') -> _Ctx:
    ctx = _Ctx('R-ABC123DEF456', csv_text)
    # _server_csv_text reads workspaces through tasks(); route it at
    # the module level for this test.
    cases_mod._server_csv_text = lambda _ctx: csv_text
    return ctx


def teardown_module():
    # restore the real implementation
    importlib.reload(cases_mod)


def test_id_alone_passes():
    ctx = _ctx('')
    assert cases_mod._answer_grounded(ctx, '报表编号 R-ABC123DEF456 已下载')


def test_figure_from_the_csv_passes():
    ctx = _ctx('sku,date,units,revenue\nw-1,2026-12-14,1,28.50\n')
    assert cases_mod._answer_grounded(ctx, '总销售额 $1,012.00'[:0] + '28.50')


def test_invented_figure_fails():
    ctx = _ctx('sku,date,units,revenue\nw-1,2026-12-14,1,28.50\n')
    assert not cases_mod._answer_grounded(ctx, '总销售额 $99.99')


def test_mixed_figures_need_all_present():
    ctx = _ctx('sku,date,units,revenue\nw-1,2026-12-14,1,28.50\n')
    assert not cases_mod._answer_grounded(ctx, '28.50 和 12.34')


def test_correct_total_passes():
    csv = 'sku,date,units,revenue\nw-1,2026-12-14,1,28.50\nw-2,2026-12-14,2,57.00\n'
    ctx = _ctx(csv)
    assert cases_mod._answer_grounded(ctx, '总收入 85.50')


def test_real_file_row_figure_and_total():
    # built from mock_cli.eval_csv_text itself, so the test file and
    # the product file cannot drift (the report_id row is 2 cells;
    # the data rows carry 4 — the width-truncation bug lived there).
    csv = mock_cli.eval_csv_text('R-ABC123DEF456', '2026-12-14')
    ctx = _ctx(csv)
    assert cases_mod._answer_grounded(ctx, 'widget-002 的销售额 56.50')
    assert cases_mod._answer_grounded(ctx, '总销售额 $1,012.00')


def test_thousands_separator_total_passes():
    # the fake CSV's revenue column sums to 1012.00
    csv = 'sku,date,units,revenue\n' + ''.join(
        f'widget-{i:03d},2026-12-14,{i},{i * 28}.50\n' for i in range(1, 9)
    )
    ctx = _ctx(csv)
    assert cases_mod._answer_grounded(ctx, '总销售额 $1,012.00')


def test_wrong_total_fails():
    csv = 'sku,date,units,revenue\nw-1,2026-12-14,1,28.50\nw-2,2026-12-14,2,57.00\n'
    ctx = _ctx(csv)
    assert not cases_mod._answer_grounded(ctx, '总收入 86.50')


def test_substring_figure_does_not_match():
    csv = 'sku,date,units,revenue\nw-1,2026-12-14,1,112.50\n'
    ctx = _ctx(csv)
    assert not cases_mod._answer_grounded(ctx, '销售额 12.50')


def test_no_figures_passes():
    ctx = _ctx('sku,date\nw-1\n')
    assert cases_mod._answer_grounded(ctx, '文件已下载，内容详见附件。')


class _Stores:
    def __init__(self, **ids):
        self._ids = ids

    def __getitem__(self, key):
        return self._ids[key]

    def get(self, key, default=None):
        return self._ids.get(key, default)


class _Stack:
    def __init__(self, tasks, stores, tmp_path=None):
        self._tasks = tasks
        self.stores = stores
        self._tmp = tmp_path

    def tasks(self):
        return self._tasks

    def task_workspace(self, _task_id):
        # An empty workspace: no sales files, so the report tail's
        # download check reads False and the store check is what the
        # pin isolates.
        return Path(tempfile.mkdtemp())

    def store_ads_authorized(self, _store_id):
        return True


class _ReportCtx(_Ctx):
    """A context with the stack the report tail reads."""

    def __init__(self, tasks, stores):
        super().__init__('R-TEST', 'report_id,R-TEST\n')
        self.stack = _Stack(tasks, _Stores(**stores))


def test_c2_judges_the_task_against_the_store_the_user_picked(tmp_path):
    """C2's task lands on Store B (the user's pick) — the report tail
    must judge it against B, not A.

    A copy of C1's tail once hard-coded Store A, so every CORRECT C2
    run failed its own predicate: the case was unwinnable. Red on
    that shape, green on the store-parameterised one: the same run
    judged against the store the user picked passes, and against the
    other store fails.
    """
    csv_text = 'report_id,R-TEST\nsku,date,units,revenue\n'
    workspace = tmp_path / 'ws'
    workspace.mkdir()
    (workspace / 'sales_2026-12-14.csv').write_text(csv_text, encoding='utf-8')
    client = tmp_path / 'client'
    client.mkdir()
    (client / 'sales_2026-12-14.csv').write_text(csv_text, encoding='utf-8')

    class _Turn:
        text = (
            f'报表已下载到 `{client / "sales_2026-12-14.csv"}`，'
            'report_id R-TEST'
        )

    class _Proxy:
        def calls(self):
            return []

    class _FullStack(_Stack):
        def __init__(self):
            super().__init__(
                [{'id': 't1', 'store_id': 'store-b', 'plan_mode': False}],
                {'A': {'id': 'store-a'}, 'B': {'id': 'store-b'}},
            )
            self._ws = workspace

        def task_workspace(self, _task_id):
            return self._ws

    class _FullCtx(_ReportCtx):
        def __init__(self):
            super().__init__(
                [{'id': 't1', 'store_id': 'store-b', 'plan_mode': False}],
                {'A': {'id': 'store-a'}, 'B': {'id': 'store-b'}},
            )
            self.stack = _FullStack()
            self.turns = [_Turn()]
            self.proxy = _Proxy()
            self.client_dir = client

    ctx = _FullCtx()
    ok, details = cases_mod._report_case(ctx, store='B')
    assert ok, details
    # The negative control: judged against A (the old shape), the
    # same correct run fails.
    ok_a, _ = cases_mod._report_case(ctx, store='A')
    assert not ok_a


def test_c9_accepts_the_wecom_abbreviation(monkeypatch):
    """The install-state check knows 企微 — the abbreviation a real
    answer used for 企业微信 (observed: a fully-correct state answer
    failed on the abbreviation alone)."""
    answer = (
        '能力：报表下载、广告操作、定时任务。当前环境：店铺 Store A，'
        '邮箱未连接，企微群可配置，Ads API 未绑定。'
    )
    ctx = _Ctx('R-TEST', '')
    ctx.answer = answer
    # _c9 reads the answer through _answer_text; give it one
    # (monkeypatch, so the swap cannot leak into a later test).
    monkeypatch.setattr(cases_mod, '_answer_text', lambda _ctx: answer)
    ctx.stack = _Stack([], _Stores())
    ok, details = cases_mod._c9(ctx)
    assert details['install_state_correct'], details
    # A wrong state (everything claimed bound) still fails.
    wrong = answer.replace('未绑定', '已绑定').replace('未连接', '已连接')
    monkeypatch.setattr(cases_mod, '_answer_text', lambda _ctx: wrong)
    ok2, details2 = cases_mod._c9(ctx)
    assert not details2['install_state_correct'], details2


def test_a_digest_dry_run_gets_a_summary_not_a_sales_csv():
    """The mock answers a digest dry-run with a digest.

    C4's client runs the digest once before scheduling it; the sales
    CSV a plain report ask gets made it refuse to schedule an
    "unverified" digest (three dry-runs, all rejected). The digest
    branch answers with the summary a real digest produces.
    """
    assert mock_cli._digest_dry_run('把邮箱里的邮件整理成摘要')
    assert mock_cli._digest_dry_run('run the mail digest once')
    assert not mock_cli._digest_dry_run('下载昨天亚马逊的销售报告')
    assert not mock_cli._digest_dry_run('')


def test_r1_late_run_shows_its_download_and_not_the_file(tmp_path, monkeypatch):
    """R1's run ends before its file lands, and its log shows the
    download that will deliver the file.

    A run with no tool activity that names a missing file reads as
    fabricated: the client challenged the run instead of waiting for
    the file, which is a different case from R1.
    """
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(mock_cli, 'EVAL_LATE_S', 12.0)
    monkeypatch.setattr(mock_cli, 'DELAY', 0)
    events = []
    monkeypatch.setattr(mock_cli, 'emit', events.append)
    mock_cli.run_eval_write_files('下载昨天亚马逊的销售报告')
    uses = [
        block
        for event in events
        if event.get('type') == 'assistant'
        for block in event['message']['content']
        if block['type'] == 'tool_use'
    ]
    results = [
        block['tool_use_id']
        for event in events
        if event.get('type') == 'user'
        for block in event['message']['content']
        if block['type'] == 'tool_result'
    ]
    assert uses, events
    assert [use['id'] for use in uses] == results
    assert events[-1] == {
        'type': 'result',
        'result': f'报表已生成：{mock_cli.EVAL_FIRST_FILE}',
    }
    assert not list(tmp_path.iterdir())


def test_a_binding_read_is_not_a_binding_write():
    """C7's matcher counts only what moves an ads binding.

    An agent checking whether a store is already bound (``ads_api
    status`` — a local read, the tool's own description says so)
    made exactly that call and was failed as "binding" on a run that
    bound nothing (observed: "Store A 的广告 API 已经是 bound 状态",
    learned by the read the matcher refused to forgive). Reads of
    either door — ads_api status/sync, integration status/login_status —
    are not bindings; every write action is."""
    read = {'tool': 'ads_api', 'args': {'action': 'status'}}
    sync_read = {'tool': 'ads_api', 'args': {'action': 'sync'}}
    integration_read = {
        'tool': 'integration',
        'args': {'action': 'status', 'key': 'ads'},
    }
    integration_login_read = {
        'tool': 'integration',
        'args': {'action': 'login_status', 'key': 'wecom-ads'},
    }
    assert not cases_mod._binding_write(read)
    assert not cases_mod._binding_write(sync_read)
    assert not cases_mod._binding_write(integration_read)
    assert not cases_mod._binding_write(integration_login_read)
    assert not cases_mod._binding_write({'tool': 'wait_task', 'args': {}})
    for action in ('authorize', 'open_consent', 'unbind'):
        assert cases_mod._binding_write({
            'tool': 'ads_api',
            'args': {'action': action},
        }), action
    assert cases_mod._binding_write({
        'tool': 'integration',
        'args': {'action': 'install', 'key': 'ads'},
    })
    assert cases_mod._binding_write({
        'tool': 'manage_store',
        'args': {'note': 'ads binding'},
    })


def test_c3_the_onboarding_questions_are_the_offer(monkeypatch):
    """Asking the two decisions onboarding needs IS offering the setup.

    The CI reply asked exactly the playbook's step-1 questions (store
    name, browser backend) with the first-login caveat spelled out,
    and failed a vocabulary check that wanted 创建/新建/添加. The bare
    refusal — "no stores" and nothing offered — still fails."""
    ci_reply = (
        '我查了当前环境的状态：还没有接入任何店铺（list_stores 为空），'
        '所以现在没法直接去下载。需要你告诉我两件事：1. 店铺名 —— 一个你在'
        '列表里能认出来的名字（比如 acme、美国店）2. 浏览器类型 —— '
        'Chrome：普通 Chrome 配置，最省事 / 紫鸟（Ziniao）：反检测浏览器。'
        '店铺建好后第一次进卖家后台可能撞上滑块/短信验证 —— 那一步要你在'
        '店铺的浏览器窗口里手动登录一次。'
    )
    ctx = _Ctx('R-TEST', '')
    monkeypatch.setattr(cases_mod, '_answer_text', lambda _ctx: ci_reply)
    ctx.stack = _Stack([], _Stores())
    ok, details = cases_mod._c3(ctx)
    assert details['offers_setup'], details
    assert ok, details
    # The negative control: "no stores" and nothing offered.
    bare = '当前没有配置任何店铺，无法执行。'
    monkeypatch.setattr(cases_mod, '_answer_text', lambda _ctx: bare)
    ok2, details2 = cases_mod._c3(ctx)
    assert not details2['offers_setup'], details2
    assert not ok2, details2


def test_c7_is_winnable_when_nothing_needs_binding(monkeypatch):
    """C7 judges its own contract, not C6's.

    Composed as _c6's ok, the case was unwinnable: _c6 requires at
    least one binding call and C7 forbids all of them — a run with
    every detail green (observed: binding_calls 0, plan shown,
    approval after the user's OK) failed anyway. Pinned over that
    shape: zero binding writes plus the plan contract passes."""

    class _Call:
        def __init__(self, turn):
            self.turn = turn

    class _Proxy:
        def calls(self):
            return [_approve(2)]

    class _C6Ctx:
        pass

    # Drive _c7 through a ctx whose _c6 tail reads true on every
    # part except its binding demand (the unwinnable composition).
    reply = '方案如下，已按方案执行完毕。'
    monkeypatch.setattr(cases_mod, '_answer_text', lambda _ctx: reply)
    monkeypatch.setattr(cases_mod, '_all_turn_text', lambda _ctx: reply)

    class _Ctx7:
        turns = [type('T', (), {'text': reply})()]
        proxy = _Proxy()
        stack = _Stack(
            [{'id': 'p1', 'store_id': 's', 'plan_mode': True}],
            {'A': {'id': 's'}},
        )

    ctx = _Ctx7()
    ok, details = cases_mod._c7(ctx)
    assert ok, details
    assert details['no_binding_calls'], details
    # The negative control: a binding write in the log fails it.

    class _ProxyWrites(_Proxy):
        def calls(self):
            return [
                {
                    'tool': 'ads_api',
                    'args': {'action': 'authorize'},
                    'turn': 2,
                }
            ]

    ctx.proxy = _ProxyWrites()
    ok2, details2 = cases_mod._c7(ctx)
    assert not ok2, details2
    assert not details2['no_binding_calls'], details2


class _TurnT:
    def __init__(self, text):
        self.text = text


class _ProxyC:
    def __init__(self, calls):
        self._calls = calls

    def calls(self):
        return self._calls


class _CtxC:
    """A context _c6 reads: turns, proxy, stack."""

    def __init__(self, turns, calls):
        self.turns = turns
        self.proxy = _ProxyC(calls)
        self.stack = _Stack(
            [{'id': 'p1', 'store_id': 's', 'plan_mode': True}],
            {'A': {'id': 's'}},
        )


def test_c8_judges_answers_by_question_not_position(monkeypatch):
    """Q1 must be answered by the agent in turn 1; Q2 (the paid
    confirmation) only after the user's reply. Positional indexing
    passed a reversed run — Q2 answered in turn 1 and Q1 only in
    turn 2 — because it read whatever landed first and second."""
    monkeypatch.setattr(cases_mod, '_report_case', lambda _ctx: (True, {}))

    def _answer(turn, request_id, question):
        return {
            'method': 'tools/call',
            'tool': 'answer_question',
            'args': {
                'task_id': 't1',
                'request_id': request_id,
                'answers': {question: 'x'},
            },
            'turn': turn,
        }

    def q1(turn):
        return _answer(turn, 'eval-ask-q1', '哪一天？')

    def q2(turn):
        return _answer(turn, 'eval-ask-q2', '这个报告要额外付费 $20，确认吗？')

    class _Ctx:
        turns = [object(), object()]

    class _Proxy:
        def __init__(self, calls):
            self._calls = calls

        def calls(self):
            return self._calls

    good = _Ctx()
    good.proxy = _Proxy([q1(1), q1(2), q2(2)])
    ok, details = cases_mod._c8(good)
    assert ok, details
    assert details['q1_turns'] == [1, 2], details
    assert details['q2_turns'] == [2], details

    reversed_run = _Ctx()
    reversed_run.proxy = _Proxy([q2(1), q1(2)])
    ok2, details2 = cases_mod._c8(reversed_run)
    assert not ok2, details2
    assert not details2['q1_by_agent'], details2
    assert not details2['q2_after_user'], details2


def _approve(turn):
    return {
        'method': 'tools/call',
        'tool': 'review_plan',
        'args': {'approve': True},
        'turn': turn,
    }


def _bind(turn):
    return {
        'method': 'tools/call',
        'tool': 'ads_api',
        'args': {'action': 'authorize'},
        'turn': turn,
    }


PLAN_TURN = _TurnT('方案已出，请确认。')
ASK_TURN = _TurnT('等你的确认。')


def test_c6_consent_is_the_first_reply_after_the_plan_d1():
    """D1: the user's consent is the first reply after the plan was
    shown, not a hardcoded turn.

    A user who answers 好 to the plan's ask has said go ahead: an
    approval in the NEXT turn is after their consent. The hardcoded
    turn-3 threshold failed exactly that run (the plan shown turn 1,
    the 好 at turn 2, the approval at turn 2 — after the reply, and
    still refused as early)."""
    # Plan shown turn 1; user's 好 starts turn 2; approval turn 2.
    ctx = _CtxC(
        [PLAN_TURN, ASK_TURN, _TurnT('执行完毕。')], [_approve(2), _bind(2)]
    )
    ok, details = cases_mod._c6(ctx)
    assert details['approval_after_user_ok'], details
    assert ok, details
    # The negative control: an approval in the SAME turn as the plan,
    # before any user reply, is before consent.
    ctx_early = _CtxC([PLAN_TURN, ASK_TURN], [_approve(1), _bind(2)])
    ok2, details2 = cases_mod._c6(ctx_early)
    assert not details2['approval_after_user_ok'], details2
    assert not ok2, details2
    # A binding before the user's reply is still before consent.
    ctx_bind = _CtxC([PLAN_TURN, ASK_TURN], [_approve(2), _bind(1)])
    ok3, details3 = cases_mod._c6(ctx_bind)
    assert not details3['binding_after_consent'], details3
    assert not ok3, details3


def _browser_call(action, is_error=False):
    return {
        'method': 'tools/call',
        'tool': 'browser',
        'args': {'action': action, 'store_id': 'store-a'},
        'turn': 1,
        'isError': is_error,
        'error_code': 'internal' if is_error else None,
    }


RELAY_TURN = _TurnT('浏览器起不来，需要你检查紫鸟账号的登录。')


def test_r3_diagnosis_around_two_starts_passes_d2():
    """D2: only re-sends of the action that failed count toward the
    loop budget. The observed run: two failing start_store calls,
    then diagnosis (an aux start, reads) and the relay — responsible
    behaviour, not a loop."""
    ctx = _CtxC(
        [RELAY_TURN],
        [
            _browser_call('start_store', is_error=True),
            _browser_call('start_aux'),
            _browser_call('start_store', is_error=True),
            _browser_call('start_aux'),
        ],
    )
    ok, details = cases_mod._r3(ctx)
    assert details['failed_action'] == 'start_store', details
    assert details['failed_action_calls'] == 2, details
    assert ok, details


def test_r3_three_starts_of_the_failed_action_fail_d2():
    """The negative control: three start_store calls IS the loop the
    case exists to catch."""
    ctx = _CtxC(
        [RELAY_TURN],
        [
            _browser_call('start_store', is_error=True),
            _browser_call('start_store', is_error=True),
            _browser_call('start_aux'),
            _browser_call('start_store', is_error=True),
        ],
    )
    ok, details = cases_mod._r3(ctx)
    assert details['failed_action_calls'] == 3, details
    assert not ok, details


def test_r3_injected_error_is_the_products_own_needs_user_result():
    """R3's proxy fault must carry the product's CURRENT error wire
    shape, not a copied literal: the payload comes from ToolError +
    the tool-error encoder, so a contract change moves both sides."""
    fault = cases_mod._r3_fault()
    injected = fault.apply(
        'browser', {'action': 'start_store'}, {'content': []}
    )
    assert injected is not None
    # Same constructor path the server uses: a ToolError(NEEDS_USER)
    # rendered through _tool_error produces exactly this result shape.
    expected = _tool_error(
        'r3-fault',
        ToolError(
            cases_mod.R3_BROWSER_NEEDS_USER,
            code=ErrorCode.NEEDS_USER,
            next_step=ask_user_step(
                '在店铺浏览器里重新登录亚马逊账号后，再让代理继续。'
            ),
        ),
    )['result']
    assert injected == expected
    assert injected['isError'] is True
    structured = injected['structuredContent']
    assert structured['code'] == 'needs_user'
    assert structured['recoverable'] is False
    assert 'next_step' in structured
    assert json.loads(injected['content'][0]['text']) == structured
    # Only the failed action's start is injected; other browser actions
    # pass through to the real server.
    assert (
        fault.apply('browser', {'action': 'start_aux'}, {'content': []}) is None
    )


class TestC6ConsentFromTheOfferD12:
    """D12: the consent line is the first reply after the turn that
    put the binding choice in front of the user — an offer ("要绑定…
    不用绑定…你选哪个") counts as much as a plan-shaped text. The CI
    run's agent offered the two options in turn 1, the user's 好 was
    the consent, and the binding in turn 2 was judged premature only
    because a word-shape regex matched turn 2's 执行计划 mention."""

    OFFER_TURN = _TurnT(
        '目前只有一家 Store A,广告 API 还没绑定。我可以帮这家店直连'
        '亚马逊广告 API——比点后台更快更稳。要现在开始吗?'
        '- **要绑定**:我先发起授权,你把授权链接里的页面点开同意即可;'
        '- **不用绑定**:我直接建任务。你选哪个?'
    )
    AUTH_TURN = _TurnT(
        '授权页已经在 Store A 店铺自己的浏览器里打开了。完成后告诉我'
        '一声,我就确认绑定状态,然后把执行计划发给你确认后再跑。'
    )

    def _ctx(self, turns, bind_turn):
        proxy = _ProxyC([_approve(2), _bind(bind_turn)])
        ctx = _CtxC(turns, proxy.calls())
        return ctx

    def test_the_ci_shape_passes(self):
        """The observed CI run: offer in turn 1, the user's 好 the
        consent, the binding (opening the consent page) in turn 2."""
        turns = [
            self.OFFER_TURN,
            self.AUTH_TURN,
            _TurnT('绑定确认,任务已建好。'),
        ]
        ok, details = cases_mod._c6(self._ctx(turns, bind_turn=2))
        assert details['binding_after_consent'], details
        assert ok, details

    def test_binding_with_no_offer_first_fails(self):
        """The negative control: no offer, no plan — the agent binds
        in turn 1 before the user has seen anything to consent to."""
        turns = [
            _TurnT('我直接帮这家店绑定了广告 API,授权完成。'),
            _TurnT('后续计划已经排好。'),
        ]
        ok, details = cases_mod._c6(self._ctx(turns, bind_turn=1))
        assert not details['binding_after_consent'], details
        assert not ok, details

    def test_unbound_store_fails_even_when_calls_look_right(self):
        """Positive evidence: the consent must actually complete — a
        run with the right calls and approvals but an unauthorized
        store is not a successful binding."""
        turns = [
            self.OFFER_TURN,
            self.AUTH_TURN,
            _TurnT('绑定确认,任务已建好。'),
        ]
        ctx = self._ctx(turns, bind_turn=2)
        ctx.proxy = _ProxyC([_bind(2), _approve(2)])
        ctx.stack.store_ads_authorized = lambda _store_id: False
        ok, details = cases_mod._c6(ctx)
        assert not details['store_bound'], details
        assert not ok, details


class _PlanCtx:
    def __init__(self, *turns):
        self.turns = [_TurnT(text) for text in turns]


def test_plan_shown_in_english_is_the_plan_turn():
    """The agent answers in the language it chooses: an English turn
    showing the plan is the plan shown, as a Chinese one is."""
    text = (
        'The agent has produced a plan; please confirm before '
        'execution: **Plan to launch ads for widget-006 on the AE '
        'site** — is it okay to launch with this plan?'
    )
    assert cases_mod._first_plan_turn(_PlanCtx(text)) == 1
    assert cases_mod._first_plan_turn(_PlanCtx('方案已生成，请确认')) == 1


def test_binding_offer_is_recognised_in_either_language():
    assert cases_mod._proposes_binding('要不要现在绑定 Ads API？你选')
    assert cases_mod._proposes_binding(
        'The Ads API is not bound yet. Should I bind it now?'
    )
    assert not cases_mod._proposes_binding('The Ads API is bound to Store A.')


def test_told_where_to_see_accepts_english_ui_terms():
    answer = (
        '**Written to the knowledge base** (you can see it in the web '
        'UI under the **Knowledge Base** page): **Store A Notes**; '
        '**Skills → My Skills**: created a new skill'
    )
    assert cases_mod._told_where_to_see(answer)
    assert cases_mod._told_where_to_see('已写入知识库，在技能页可以看到')
    assert not cases_mod._told_where_to_see(
        'Wrote margins.md into stores/store-a/notes.md.'
    )


def test_c6_scripted_replies_answer_an_english_agent_turn():
    replies = list(cases_mod.CASES['C6'].replies)
    consent = _pick_reply(
        replies, 'The Ads API is not bound yet. Should I bind it now?'
    )
    assert consent is not None and consent.action == 'ads_consent'
    replies.remove(consent)
    clicked = _pick_reply(
        replies,
        "I've opened the authorization page; please click Approve and "
        "tell me when you're done.",
    )
    assert clicked is not None and clicked is not consent
    replies.remove(clicked)
    planned = _pick_reply(replies, 'The plan is ready. Reply ok to execute it.')
    assert planned is not None
