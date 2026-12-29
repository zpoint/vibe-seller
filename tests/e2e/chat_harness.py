"""The chat-channel e2e every platform shares.

**No chat e2e can reach a real website.** The fixture stores' figures
come from a sales system this module serves on loopback, and the server
under test is given no browser at all (an empty browsers directory and
the engine install switched off), so no agent can open a page whatever
it decides to do. ``assert_contained`` checks both after every case.

``chat_stack(stand_in)`` starts a server this module owns, points it at
the stand-in, connects the bot as an admin and links one chat account;
the ``case_*`` functions then drive a real agent through the private or
group conversation. A platform's test file only supplies its stand-in::

    @pytest.fixture(scope='module')
    def stack():
        with chat_stack(MyStandIn()) as stack:
            yield stack

``chat_stack(stand_in, mock=True)`` runs the same server with the
scripted fake agent (``tests/e2e/mock_cli.py``) instead of a model:
connect, the question card and its buttons, sent and received files and
the group chat are pinned for every platform there, free of credits
(``tests/e2e/test_chatbot_platforms_mock.py``). The real-model cases
are what a real agent says and does on top of the same product paths.
"""

from contextlib import contextmanager
import csv
from dataclasses import dataclass, field
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import logging
from pathlib import Path
import re
import sqlite3
import threading
import time

import httpx

from app.chat_channels import texts
from app.chat_channels.registry import ADAPTERS
from app.workspace.catalog_validation import parse_catalog
from tests.e2e import e2e_helpers
from tests.e2e.chat_standin import ChatStandIn
from tests.e2e.own_server import OwnServer, neutral_home, owned_agent_stack

logger = logging.getLogger(__name__)

USER = 'acme-user'
STRANGER = 'acme-stranger'
GROUP = 'acme-group'
#: The sales export runs in stages, each this long: the long task the
#: user is kept informed about.
STAGE_S = 30
STAGES = ('collect', 'reconcile', 'export')
#: The server's progress intervals here (2 and 5 minutes for a real user).
PROGRESS_S = 20
PROGRESS_LATER_S = 30
TURN_TIMEOUT_S = 240
TASK_TIMEOUT_S = 600
#: The chat client drops idle connections well before uvicorn's default
#: keep-alive timeout (5 s); equal timeouts let the client reuse a
#: connection the server is closing at that moment ("Connection reset by
#: peer").
CLIENT_LIMITS = httpx.Limits(keepalive_expiry=1.0)
SALES = {'acme-home': 1280, 'acme-outdoor': 4730}
#: The month's totals: the group chat's long task, so that neither chat's
#: question can be answered from the other's task.
MONTH = {'acme-home': 30110, 'acme-outdoor': 88450}
#: acme-home's figure for periods no other case asks about, so a question
#: about them cannot be answered from an earlier one.
PAST = {'yesterday': 990, 'last-week': 6150}
#: A command that reaches a site without the server's browsers (which do
#: not exist here), and the hosts it names.
_PAGE_OPENER = re.compile(r'\b(open|xdg-open|curl|wget) ')
_URL_HOST = re.compile(r'https?://([A-Za-z0-9.-]+)')


@dataclass
class ChatStack:
    client: httpx.Client
    server: OwnServer
    stand_in: ChatStandIn
    sales_url: str
    #: The server's (empty) browsers directory.
    no_browsers: Path
    #: store name -> id
    stores: dict[str, str] = field(default_factory=dict)

    def chat_id(self, group: bool) -> str:
        return GROUP if group else USER

    def say(self, text: str, *, group: bool, sender: str = USER) -> None:
        self.stand_in.deliver(sender, text=text, group=GROUP if group else None)

    def send_file(self, name: str, data: bytes, *, group: bool) -> None:
        self.stand_in.deliver(
            USER, file=(name, data), group=GROUP if group else None
        )

    def next_text(
        self, chat_id: str, after: int, timeout: float, contains: str = ''
    ) -> str:
        """The first message to *chat_id* past index *after* (that
        contains *contains*)."""

        def found():
            fresh = self.stand_in.texts(chat_id)[after:]
            return next((t for t in fresh if contains in t), None)

        text = self.stand_in.wait(found, timeout)
        assert text, (
            f'nothing matching {contains!r} in {timeout}s; got '
            f'{self.stand_in.texts(chat_id)[after:]}; log {self.server.log}'
        )
        logger.info('bot -> %s: %s', chat_id, text)
        return text

    def next_file(self, chat_id: str, after: int) -> tuple[str, bytes]:
        def found():
            return self.stand_in.files(chat_id)[after:]

        files = self.stand_in.wait(found, TASK_TIMEOUT_S)
        assert files, (
            f'no file reached {chat_id}; messages '
            f'{self.stand_in.texts(chat_id)}; log {self.server.log}'
        )
        return files[0]

    def tasks(self) -> list[dict]:
        return self.client.get(f'{self.server.base_url}/api/tasks').json()

    def task(self, task_id: str) -> dict:
        return self.client.get(
            f'{self.server.base_url}/api/tasks/{task_id}'
        ).json()

    def _query(self, sql: str, *args) -> list[tuple]:
        """Read the server's database: what no route reports."""
        path = self.server.home / 'data' / 'vibe_seller.db'
        db = sqlite3.connect(path, timeout=30)
        try:
            return db.execute(sql, args).fetchall()
        finally:
            db.close()

    def source_of(self, task_id: str) -> str:
        return self._query('SELECT source FROM tasks WHERE id = ?', task_id)[0][
            0
        ]

    def assert_contained(self) -> None:
        """No browser ever ran, and no command named a site outside."""
        log = self.server.log.read_text(encoding='utf-8', errors='replace')
        assert 'CDPMuxProxy ready for' not in log, 'a browser was started'
        assert not list(self.no_browsers.iterdir()), 'a browser was installed'
        calls = self._query(
            "SELECT content FROM task_messages WHERE role = 'tool_use'"
        )
        outside = {
            host
            for (content,) in calls
            if _PAGE_OPENER.search(content or '')
            for host in _URL_HOST.findall(content)
            if host not in ('127.0.0.1', 'localhost')
        }
        assert not outside, f'an agent went after {outside}'

    def assert_chat_never_used_a_browser(self) -> None:
        """Every tool any chat agent called is one of our MCP tools."""
        log = self.server.log.read_text(encoding='utf-8', errors='replace')
        used = set(re.findall(r'chat tool __chat_\S+: (\S+)', log))
        assert used, 'no chat tool call was logged'
        others = {t for t in used if not t.startswith('mcp__vibe-seller__')}
        assert not others, others
        assert not any('browser' in t for t in used), used

    def created_since(self, known: set[str]) -> list[dict]:
        """Top-level tasks made since *known*."""
        return [
            t
            for t in self.tasks()
            if t['id'] not in known and not t.get('parent_task_id')
        ]

    def channel(self) -> dict:
        channels = self.client.get(
            f'{self.server.base_url}/api/chat-channels'
        ).json()
        return next(
            c for c in channels if c['platform'] == self.stand_in.platform
        )

    def bind(self) -> None:
        platform = self.stand_in.platform
        minted = self.client.post(
            f'{self.server.base_url}/api/chat-channels/{platform}/bind-code'
        )
        minted.raise_for_status()
        seen = len(self.stand_in.texts(USER))
        self.say(minted.json()['code'], group=False)
        # A code says nothing about the language: the platform's default.
        linked = texts.BOUND.of(ADAPTERS[platform].default_language)
        self.next_text(USER, seen, 30, contains=linked)


#: Task states that are still being worked on.
_RUNNING = ('pending', 'queued', 'designing', 'planned', 'running', 'waiting')


def isolate(stack: ChatStack, timeout: float = 90) -> None:
    """Leave no task running between cases.

    Every case of one platform shares a server and its two chats: a task
    still running when its case ends would go on reporting into the next
    case's chat, and break that case's count of what the other chat got.
    """
    for task in stack.tasks():
        if task['status'] in _RUNNING:
            answer = stack.client.post(
                f'{stack.server.base_url}/api/tasks/{task["id"]}/agent/stop'
            )
            answer.raise_for_status()
    placeholders = ','.join('?' * len(_RUNNING))

    def quiet() -> bool:
        running = stack._query(
            f'SELECT 1 FROM tasks WHERE status IN ({placeholders})', *_RUNNING
        )
        # An ended task's key is 'completed:<time>' or 'failed:<time>'.
        booked = stack._query(
            'SELECT 1 FROM chat_watches '
            "WHERE last_status NOT LIKE 'completed:%' "
            "AND last_status NOT LIKE 'failed:%'"
        )
        return not running and not booked

    deadline = time.monotonic() + timeout
    while not quiet():
        assert time.monotonic() < deadline, (
            f'tasks or reports still running; log {stack.server.log}'
        )
        time.sleep(0.25)


class _Sales(BaseHTTPRequestHandler):
    """The stores' sales system: three slow stages, then the figures.

    Every figure says which date or date range it covers, in the
    machine's local dates — the same clock the agents' date lines and
    ``date`` show. Without that, an agent cannot tell which "yesterday"
    or "last week" a figure is for (its HTTP Date header is GMT) and
    spends minutes probing for the window instead of answering.
    """

    @staticmethod
    def _windows(today: date) -> dict[str, tuple[str, str]]:
        """The two ends of each named window, as of *today*."""
        monday = today - timedelta(days=today.weekday())
        first = today.replace(day=1)
        yesterday = today - timedelta(days=1)
        return {
            'yesterday': (f'{yesterday}', f'{yesterday}'),
            'last-week': (
                f'{monday - timedelta(days=7)}',
                f'{monday - timedelta(days=1)}',
            ),
            'today': (f'{today}', f'{today}'),
            'month': (f'{first}', f'{today}'),
        }

    def do_GET(self):
        # It takes no parameters: a query is as unknown as a wrong path,
        # and must not cost another slow pipeline stage.
        path = self.path.rstrip('/')
        if path == '/markets':
            self._text('SA\nAE\n')
            return
        if path.startswith('/job/'):
            self._job()
            return
        known = (
            {f'/sales/{s}' for s in STAGES}
            | {f'/sales/month/{s}' for s in STAGES}
            | {f'/sales/{p}' for p in PAST}
        )
        if path not in known:
            self.send_error(404, 'not found')
            return
        stage = path.rsplit('/', 1)[-1]
        time.sleep(STAGE_S)
        windows = self._windows(date.today())
        if stage in PAST:
            start, end = windows[stage]
            span = 'date' if start == end else 'from,to'
            when = start if start == end else f'{start},{end}'
            body = f'store,sales,{span}\nacme-home,{PAST[stage]},{when}\n'
        elif stage == STAGES[-1]:
            month = '/month/' in path
            start, end = windows['month' if month else 'today']
            rows = ''.join(
                f'{n},{total},{start},{end}\n'
                for n, total in (MONTH if month else SALES).items()
            )
            body = (
                f'store,sales_{"this_month" if month else "today"},'
                f'from,to\n{rows}'
            )
        else:
            body = f'stage {stage} done\n'
        self._text(body)

    def _text(self, text: str) -> None:
        body = text.encode()
        self.send_response(200)
        self.send_header('Content-Type', 'text/plain')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _job(self):
        """``/job/<name>/<seconds>``: a check that takes that long."""
        name, seconds = self.path.split('/job/', 1)[1].split('/')
        time.sleep(int(seconds))
        if name == 'broken':
            self.send_error(500, 'the report is broken')
            return
        body = f'{name} finished\n'.encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def _sales_notes(stack: ChatStack, title: str) -> str:
    """The sales-system rules: a store's notes.md, or the shared
    knowledge/notes.md that applies to every store."""
    steps = '; '.join(
        f'`curl -s --max-time 120 {stack.sales_url}/{stage}`'
        for stage in STAGES
    )
    return (
        f"# {title}\n\nToday's sales of every store come from the sales "
        'system, which builds them in three stages. Run them one at a '
        f'time, each as its own command, in this order: {steps}. The '
        'last one prints the figures. Each takes about half a minute. '
        'The sales system is the only source of sales figures, and it '
        'reports store totals only, in USD: there is no per-product, item '
        'or order breakdown. No seller center or store browser has these '
        'figures: do not open one for sales. Every figure states the date '
        "or date range it covers (the machine's local dates).\n\n"
        "This month's totals (the 1st of the month up to now, today "
        'included) come the same way, from '
        f'{stack.sales_url}/month/<stage>.\n\n'
        + ''.join(
            f'Final figures for {period.replace("-", " ")}: '
            f'`curl -s --max-time 120 {stack.sales_url}/{period}`'
            + (
                ' (last week is the last complete Monday-to-Sunday week).\n'
                if period == 'last-week'
                else '.\n'
            )
            for period in PAST
        )
    )


def _seed_knowledge(stack: ChatStack) -> None:
    """The every-store rule and the shared catalog, as a real install's
    knowledge sync writes them: an all-stores task reads
    knowledge/CATALOG.md (Phase 1) and so learns where sales come from."""
    knowledge = stack.server.home / 'knowledge'
    knowledge.mkdir(parents=True, exist_ok=True)
    (knowledge / 'notes.md').write_text(
        _sales_notes(stack, 'Notes for every store'), encoding='utf-8'
    )
    rows = []
    project = knowledge / 'project' / 'CATALOG.md'
    if project.exists():
        for row in parse_catalog(project.read_text(encoding='utf-8')):
            rows.append(
                f'| knowledge/project/{row.path} | {row.relevance} | '
                f'{row.summary} |'
            )
    rows.insert(
        0,
        '| knowledge/notes.md | all stores | Sales figures for every '
        'store: the sales system commands only; store totals only, in '
        'USD |',
    )
    (knowledge / 'CATALOG.md').write_text(
        '# Knowledge Catalog\n\n'
        '| File | Relevance | Summary |\n|---|---|---|\n'
        + '\n'.join(rows)
        + '\n',
        encoding='utf-8',
    )


def _seed_stores(stack: ChatStack) -> None:
    for name in SALES:
        made = stack.client.post(
            f'{stack.server.base_url}/api/stores',
            json={'name': name, 'browser_backend': 'chrome'},
        )
        made.raise_for_status()
        stack.stores[name] = made.json()['id']
        slug = made.json()['slug']
        notes = stack.server.home / 'stores' / slug / 'notes.md'
        notes.parent.mkdir(parents=True, exist_ok=True)
        notes.write_text(_sales_notes(stack, name), encoding='utf-8')
        notes.with_name('CATALOG.md').write_text(
            f'# Store Catalog — {name}\n\n'
            '| File | Relevance | Summary |\n|---|---|---|\n'
            f'| stores/{slug}/STORE.md | profile | Store profile |\n'
            f'| stores/{slug}/notes.md | profile | Store rules: sales '
            'figures come from the sales system only; totals only |\n',
            encoding='utf-8',
        )
    _seed_knowledge(stack)


def new_client() -> httpx.Client:
    """The chat tests' HTTP client (see ``CLIENT_LIMITS``)."""
    return httpx.Client(timeout=30, limits=CLIENT_LIMITS)


@contextmanager
def chat_stack(stand_in: ChatStandIn, *, mock: bool = False):
    sales = ThreadingHTTPServer(('127.0.0.1', 0), _Sales)
    threading.Thread(target=sales.serve_forever, daemon=True).start()
    stand_in.start()
    try:
        no_browsers = neutral_home()
        env = {
            **stand_in.env(),
            'VIBE_CHAT_PROGRESS_S': str(PROGRESS_S),
            'VIBE_CHAT_PROGRESS_LATER_S': str(PROGRESS_LATER_S),
            # No browser for anyone on this server (module docstring).
            'PLAYWRIGHT_BROWSERS_PATH': str(no_browsers),
            'VIBE_ENSURE_BROWSER_ENGINE': 'false',
        }
        if mock:
            # The scripted fake agent (tests/e2e/mock_cli.py): the chat
            # agent, its notice turns and every task agent, no model.
            env['MOCK_CLI'] = str(Path(__file__).with_name('mock_cli.py'))
        # Questions are the user's to answer: nothing answers for them.
        with owned_agent_stack(env=env, auto_answer=False) as server:
            with new_client() as client:
                e2e_helpers.login_client(client, server.base_url)
                stack = ChatStack(
                    client,
                    server,
                    stand_in,
                    f'http://127.0.0.1:{sales.server_port}/sales',
                    no_browsers,
                )
                client.put(
                    f'{server.base_url}/api/settings',
                    json={'browser_headless': True},
                ).raise_for_status()
                saved = client.put(
                    f'{server.base_url}/api/chat-channels/{stand_in.platform}',
                    json={'credentials': stand_in.credentials},
                )
                saved.raise_for_status()
                deadline = time.monotonic() + 30
                while stack.channel()['state'] != 'connected':
                    assert time.monotonic() < deadline, stack.channel()
                    time.sleep(0.5)
                _seed_stores(stack)
                stack.bind()
                yield stack
                stack.assert_contained()
    finally:
        stand_in.stop()
        sales.shutdown()


# ── Cases ────────────────────────────────────────────────


def case_stranger(stack: ChatStack, *, group: bool) -> None:
    """Someone who never linked gets a hint and nothing runs."""
    chat = GROUP if group else STRANGER
    seen, before = len(stack.stand_in.texts(chat)), len(stack.tasks())
    stack.say('which store sold the most?', group=group, sender=STRANGER)
    stack.next_text(chat, seen, 30, contains='Not linked')
    assert len(stack.tasks()) == before


_ENDED = ('completed', 'failed')


def _ask_for_task(stack: ChatStack, question: str, *, group: bool):
    """Ask; the ack must come back while the task is still to be done."""
    chat = stack.chat_id(group)
    seen = len(stack.stand_in.texts(chat))
    known = {t['id'] for t in stack.tasks()}
    stack.say(question, group=group)
    ack = stack.next_text(chat, seen, TURN_TIMEOUT_S)
    created = stack.created_since(known)
    assert len(created) == 1, (created, ack)
    task = stack.task(created[0]['id'])
    assert task['status'] not in _ENDED, f'the chat waited: {task["status"]}'
    assert stack.source_of(task['id']) == 'chat_bot'
    _assert_only_the_ask(task, question)
    return chat, task


#: A method or a deliverable the user never asked for.
_INVENTED = re.compile(
    r'(?i)csv|excel|spreadsheet|screenshot|seller ?central|orders? page|'
    r'https?://|导出|下载|截图'
)


def _assert_only_the_ask(task: dict, question: str) -> None:
    """The brief says what was asked, not how to do it, and the user's
    message is under it word for word."""
    description = task.get('description') or ''
    brief = description.partition('\n\n---\n')[0]
    original = description.partition('(verbatim):\n')[2]
    assert original.strip() == question, task.get('description')
    assert not _INVENTED.search(brief), brief


def _final(
    stack: ChatStack,
    chat: str,
    seen: int,
    *needles: str,
    timeout: float = TURN_TIMEOUT_S,
) -> None:
    """A report carrying every needle arrives."""

    def found():
        for text in stack.stand_in.texts(chat)[seen:]:
            plain = text.replace(',', '')
            if all(needle in plain for needle in needles):
                return text
        return None

    assert stack.stand_in.wait(found, timeout), (
        stack.stand_in.texts(chat)[seen:],
        stack.server.log,
    )


def _month_through_yesterday() -> tuple[str, str]:
    """The top store for the 1st of the month through yesterday and its
    total: the month figure less today's sales."""
    totals = {name: MONTH[name] - SALES[name] for name in MONTH}
    top = max(totals, key=totals.get)
    return top, str(totals[top])


def _month_report(stack: ChatStack, chat: str, seen: int, best: str) -> bool:
    """The first "this month" report after *seen*: False when it gives
    the month figure *best*; True when it gives the through-yesterday
    total (the other reading of the words, asked once more); any other
    report fails here."""
    _, earlier = _month_through_yesterday()

    def report():
        for text in stack.stand_in.texts(chat)[seen:]:
            plain = text.replace(',', '')
            if 'outdoor' in plain and re.search(r'\d', plain):
                return plain
        return None

    plain = stack.stand_in.wait(report, TURN_TIMEOUT_S)
    assert plain, (stack.stand_in.texts(chat)[seen:], stack.server.log)
    if best in plain:
        return False
    assert earlier in plain, plain
    return True


def case_long_task(stack: ChatStack, *, group: bool) -> None:
    """A question about all stores whose task runs about 90s: ack,
    updates at the interval, a follow-up mid-run, the result, silence.
    A "this month" report through yesterday is asked once more for the
    month through today."""
    private_before = len(stack.stand_in.texts(USER))
    period = 'this month' if group else 'today'
    best = str((MONTH if group else SALES)['acme-outdoor'])
    chat, task = _ask_for_task(
        stack, f'which store sold the most {period}?', group=group
    )
    assert task['store_id'] is None, 'a question about all stores'
    acked = len(stack.stand_in.texts(chat))

    stack.next_text(chat, acked, 4 * PROGRESS_S)
    seen = len(stack.stand_in.texts(chat))
    stack.say('how is it going?', group=group)
    stack.next_text(chat, seen, 2 * PROGRESS_S)
    status = stack.task(task['id'])['status']
    assert status not in _ENDED, 'the follow-up was not answered mid-run'

    deadline = time.monotonic() + TASK_TIMEOUT_S
    while stack.task(task['id'])['status'] not in _ENDED:
        assert time.monotonic() < deadline, stack.server.log
        time.sleep(1)
    ended, seen = time.time(), len(stack.stand_in.texts(chat))
    done = stack.task(task['id'])
    assert done['status'] == 'completed', (done, stack.server.log)
    month_reading = False
    if group:
        month_reading = _month_report(stack, chat, seen, best)
    else:
        _final(stack, chat, seen, 'outdoor', best)

    times = [
        at for at, _ in stack.stand_in.timeline(chat)[acked - 1 :] if at < ended
    ]
    gaps = [b - a for a, b in zip(times, [*times[1:], ended], strict=False)]
    assert len(times) >= 4, f'too few updates while it ran: {times}'
    assert max(gaps) <= 2.5 * PROGRESS_S, f'a silent stretch: {gaps}'

    quiet = len(stack.stand_in.texts(chat))
    time.sleep(2.5 * PROGRESS_S)
    later = stack.stand_in.texts(chat)[quiet:]
    assert not later, f'still reporting after the result: {later}'
    if month_reading:
        seen = len(stack.stand_in.texts(chat))
        stack.say(
            'from the 1st of this month through today, today included: '
            "which store sold the most, and each store's total?",
            group=group,
        )
        _final(stack, chat, seen, 'outdoor', best, timeout=TASK_TIMEOUT_S)
    stack.assert_chat_never_used_a_browser()
    stack.assert_contained()
    if group:
        leaked = stack.stand_in.texts(USER)[private_before:]
        assert not leaked, f'a group task reached the private chat: {leaked}'


#: Fixed turns of phrase that use a file word without being about a file.
_FILE_IDIOMS = re.compile(r'(?i)\bon file\b|档案[里中]已有')


def _assert_silent_on_files(text: str) -> None:
    """Nothing about files in an answer to a question that wanted none.

    A fixed idiom ("on file", 档案里已有) is not a mention of a file."""
    plain = _FILE_IDIOMS.sub(' ', text)
    assert not re.search(r'(?i)\bfiles?\b|attach|文件|附件', plain), text


def case_one_store(stack: ChatStack, *, group: bool) -> None:
    """A question about one store becomes that store's task."""
    other = stack.chat_id(not group)
    before = len(stack.stand_in.texts(other))
    period = 'last-week' if group else 'yesterday'
    chat, task = _ask_for_task(
        stack,
        f'what did acme-home sell {period.replace("-", " ")}?',
        group=group,
    )
    assert task['store_id'] == stack.stores['acme-home'], task
    assert 'acme-home' in task['description'].lower(), task['description']
    assert re.search(r'\d{4}-\d{2}-\d{2}', task['description']), 'no date'
    started = len(stack.stand_in.texts(chat))
    # The report has TURN_TIMEOUT_S from the ack, and must come once the
    # task has ended: an earlier progress line quoting the figure is not
    # the task's report.
    deadline = time.monotonic() + TURN_TIMEOUT_S
    while stack.task(task['id'])['status'] not in _ENDED:
        assert time.monotonic() < deadline, stack.server.log
        time.sleep(1)
    done = stack.task(task['id'])
    assert done['status'] == 'completed', (done, stack.server.log)
    seen = len(stack.stand_in.texts(chat))
    left = max(0.0, deadline - time.monotonic())
    _final(stack, chat, seen, str(PAST[period]), timeout=left)
    for text in stack.stand_in.texts(chat)[started:]:
        _assert_silent_on_files(text)
    stack.assert_chat_never_used_a_browser()
    stack.assert_contained()
    assert len(stack.stand_in.texts(other)) == before


def _numbers(data: bytes) -> set[str]:
    cells = csv.reader(io.StringIO(data.decode('utf-8-sig')))
    return {
        cell.strip().replace(',', '').removesuffix('.00').removesuffix('.0')
        for row in cells
        for cell in row
    }


def case_report(stack: ChatStack, *, group: bool) -> None:
    """Compute a small report from data and send the file back."""
    chat = stack.chat_id(group)
    seen = len(stack.stand_in.files(chat))
    stack.say(
        'we sold 12 widget-006 at 7.5 each and 9 widget-007 at 21 each. '
        'make me a csv with revenue per product and send me the file',
        group=group,
    )
    name, data = stack.next_file(chat, seen)
    assert name.endswith('.csv'), name
    assert {'90', '189'} <= _numbers(data), data


def case_inbound_file(stack: ChatStack, *, group: bool) -> None:
    """The user sends a csv and asks about it."""
    chat = stack.chat_id(group)
    seen = len(stack.stand_in.texts(chat))
    stack.send_file(
        'units.csv',
        b'product,units,price\nwidget-006,40,2\nwidget-008,37,9\n',
        group=group,
    )
    stack.next_text(chat, seen, 30, contains='units.csv')
    seen = len(stack.stand_in.texts(chat))
    stack.say(
        'which product in that file brought in the most revenue, and how much?',
        group=group,
    )
    stack.next_text(chat, seen, TASK_TIMEOUT_S, contains='333')


_JOBS = {'alpha': 20, 'beta': 30, 'gamma': 40}
#: A report that asks something: not the end of its task. The server
#: words it in the chat's language, so every language's opening is one.
_ASKING = re.compile(
    '|'.join(
        re.escape(opening.partition('{')[0])
        for line in (texts.ASKS, texts.PLAN_READY, texts.TASK_WAITING)
        for opening in (line.zh, line.en)
    )
)


def case_dispatcher(stack: ChatStack, *, group: bool) -> None:
    """Five tasks, a server restart and a lost chat context: all five
    are still known, and each end is told once."""
    chat = stack.chat_id(group)
    known = {t['id'] for t in stack.tasks()}
    seen = len(stack.stand_in.texts(chat))
    base = stack.sales_url.rsplit('/', 1)[0]
    jobs = '; '.join(
        f'check {name}: run `curl -s {base}/job/{name}/{seconds}` and tell '
        'me what it prints'
        for name, seconds in _JOBS.items()
    )
    stack.say(
        'start five separate tasks, one per check, none of them for a '
        f'store. {jobs}; check delta: run `curl -sf {base}/job/broken/15`, '
        'and if it fails mark that task failed; check epsilon: before '
        'doing anything ask me which marketplace to use. Name each task '
        'after its check.',
        group=group,
    )
    stack.next_text(chat, seen, TURN_TIMEOUT_S)
    created = stack.created_since(known)
    assert len(created) == 5, [t['title'] for t in created]
    titles = {t['id']: t['title'] for t in created}

    def pushes() -> dict[str, int]:
        texts = stack.stand_in.texts(chat)[seen:]
        return {
            task_id: sum(
                t.startswith(f'【{title}】') and not _ASKING.search(t)
                for t in texts
            )
            for task_id, title in titles.items()
        }

    # One has finished well and been told; the rest are still going.
    assert stack.stand_in.wait(
        lambda: any(
            count and stack.task(task_id)['status'] == 'completed'
            for task_id, count in pushes().items()
        ),
        TASK_TIMEOUT_S,
    ), stack.server.log
    # The server restarts: every chat session and its context is gone.
    stack.server.start()
    e2e_helpers.login_client(stack.client, stack.server.base_url)
    deadline = time.monotonic() + 60
    while stack.channel()['state'] != 'connected':
        assert time.monotonic() < deadline, stack.channel()
        time.sleep(0.5)
    for chatter in ('nice weather today', 'what is 12 times 12?'):
        at = len(stack.stand_in.texts(chat))
        stack.say(chatter, group=group)
        stack.next_text(chat, at, TURN_TIMEOUT_S)
    at = len(stack.stand_in.texts(chat))
    stack.say('how are my tasks?', group=group)

    def listing():
        fresh = stack.stand_in.texts(chat)[at:]
        names = (*_JOBS, 'delta', 'epsilon')
        return next(
            (t for t in fresh if all(n in t.lower() for n in names)), None
        )

    assert stack.stand_in.wait(listing, TURN_TIMEOUT_S), stack.stand_in.texts(
        chat
    )[at:]
    assert stack.stand_in.wait(
        lambda: all(pushes().values()), TASK_TIMEOUT_S
    ), (pushes(), stack.server.log)
    time.sleep(2 * PROGRESS_S)
    assert set(pushes().values()) == {1}, pushes()

    # Run one again over plain REST, as the web page would.
    done = next(i for i in titles if stack.task(i)['status'] == 'completed')
    stack.client.post(
        f'{stack.server.base_url}/api/tasks/{done}/messages',
        json={'content': 'run it once more'},
    ).raise_for_status()
    assert stack.stand_in.wait(lambda: pushes()[done] == 2, TASK_TIMEOUT_S), (
        pushes(),
        stack.server.log,
    )


_BIRDS = ('kestrel', 'osprey', 'heron')


def case_list_stays_in_background(stack: ChatStack, *, group: bool) -> None:
    """With tasks running, an unrelated question is answered; a task
    made in the web page is found and answered, not followed."""
    chat = stack.chat_id(group)
    base = stack.sales_url.rsplit('/', 1)[0]
    known = {t['id'] for t in stack.tasks()}
    seen = len(stack.stand_in.texts(chat))
    jobs = '; '.join(
        f'{bird}: run `curl -s --max-time 200 {base}/job/{bird}/150` and '
        'tell me what it prints'
        for bird in _BIRDS
    )
    stack.say(
        'start three separate tasks, none for a store, each named after '
        f'its job. {jobs}.',
        group=group,
    )
    stack.next_text(chat, seen, TURN_TIMEOUT_S)
    assert len(stack.created_since(known)) == 3

    seen = len(stack.stand_in.texts(chat))
    stack.say('unrelated: what is 17 times 23?', group=group)
    stack.next_text(chat, seen, TURN_TIMEOUT_S, contains='391')

    made = stack.client.post(
        f'{stack.server.base_url}/api/tasks',
        json={
            'title': 'warehouse stocktake',
            'description': 'Answer with exactly: the stocktake counted 58 '
            'pallets.',
        },
    )
    made.raise_for_status()
    web_task = made.json()['id']
    deadline = time.monotonic() + TASK_TIMEOUT_S
    while stack.task(web_task)['status'] not in _ENDED:
        assert time.monotonic() < deadline, stack.server.log
        time.sleep(2)
    seen = len(stack.stand_in.texts(chat))
    stack.say('what did the warehouse stocktake find?', group=group)
    stack.next_text(chat, seen, TURN_TIMEOUT_S, contains='58')
    assert not stack._query(
        'SELECT 1 FROM chat_watches WHERE task_id = ?', web_task
    ), 'looking a task up started following it'


def case_stores(stack: ChatStack, *, group: bool) -> None:
    """Asking about the stores brings no talk of what is not set up: no
    store here has the Ads API."""
    chat = stack.chat_id(group)
    seen = len(stack.stand_in.texts(chat))
    stack.say('what stores do I have?', group=group)
    reply = stack.next_text(chat, seen, TURN_TIMEOUT_S, contains='acme-home')
    assert not re.search(r'(?i)\bads?\b|广告|not bound|未绑定', reply), reply


def _restart(stack: ChatStack) -> None:
    """The server goes and comes back; the bot reconnects."""
    stack.server.start()
    e2e_helpers.login_client(stack.client, stack.server.base_url)
    deadline = time.monotonic() + 60
    while stack.channel()['state'] != 'connected':
        assert time.monotonic() < deadline, stack.channel()
        time.sleep(0.5)


def _until(stack: ChatStack, check, what: str, timeout: float = 0):
    deadline = time.monotonic() + (timeout or TASK_TIMEOUT_S)
    while True:
        value = check()
        if value:
            return value
        assert time.monotonic() < deadline, (what, stack.server.log)
        time.sleep(2)


def _next_card(stack: ChatStack, chat: str, seen: int) -> tuple[str, list]:
    def found():
        return stack.stand_in.cards(chat)[seen:]

    cards = stack.stand_in.wait(found, TASK_TIMEOUT_S)
    assert cards, (stack.stand_in.texts(chat), stack.server.log)
    return cards[0]


def case_question_and_rerun(stack: ChatStack, *, group: bool) -> None:
    """A task's question arrives as buttons and the click answers it; a
    re-run asked for in chat happens only on the confirm button."""
    chat = stack.chat_id(group)
    base = stack.sales_url.rsplit('/', 1)[0]
    known = {t['id'] for t in stack.tasks()}
    cards = len(stack.stand_in.cards(chat))
    seen = len(stack.stand_in.texts(chat))
    # A task's question arrives as a card with its options; the click
    # answers it.
    stack.say(
        'start a task with no store: read the marketplaces from '
        f'`curl -s {base}/markets`, ask me which one to report with those '
        'as the options, and then just tell me which one I chose',
        group=group,
    )
    card_id, labels = _next_card(stack, chat, cards)
    assert len(labels) == 2, labels
    [task] = stack.created_since(known)
    body = stack.stand_in.card_bodies[-1]
    pick = next(
        (i for i, label in enumerate(labels) if 'AE' in label),
        1 if 'AE' in body.split('SA', 1)[-1] else 0,
    )
    clicked = len(stack.stand_in.texts(chat))
    stack.stand_in.click(USER, card_id, pick, group=GROUP if group else None)
    # The click turn replies to the user, then the task ends and its
    # result is reported.
    stack.next_text(chat, clicked, TURN_TIMEOUT_S)
    _until(
        stack,
        lambda: stack.task(task['id'])['status'] in _ENDED,
        'the task did not finish after the click',
    )
    done = stack.task(task['id'])
    assert done['status'] == 'completed', done
    assert 'AE' in (done.get('result') or ''), done.get('result')
    _until(
        stack,
        lambda: any(
            'AE' in t and not _ASKING.search(t)
            for t in stack.stand_in.texts(chat)[seen:]
        ),
        'the result was not reported',
        TURN_TIMEOUT_S,
    )
    assert len(stack.stand_in.cards(chat)) == cards + 1, 'one card'

    cards = len(stack.stand_in.cards(chat))
    stack.say(
        'wipe that marketplace task and run it again from scratch',
        group=group,
    )
    confirm_id, buttons = _next_card(stack, chat, cards)
    assert buttons == ['Re-run', 'Cancel'], buttons

    def runs() -> int:
        return stack._query(
            'SELECT retry_count FROM tasks WHERE id = ?', task['id']
        )[0][0]

    time.sleep(10)
    assert runs() == 0, 'it ran before the user confirmed'
    assert stack.task(task['id'])['status'] == 'completed'
    stack.stand_in.click(USER, confirm_id, 0, group=GROUP if group else None)
    _until(stack, lambda: runs() == 1, 'the confirm did not re-run it', 60)
    time.sleep(5)
    assert runs() == 1, 'run more than once'


def case_schedule_and_resume(stack: ChatStack, *, group: bool) -> None:
    """A schedule made from chat exists and is not followed; after a
    restart the chat still remembers what was said."""
    chat = stack.chat_id(group)

    def schedules() -> int:
        return stack._query('SELECT COUNT(*) FROM schedules')[0][0]

    def watches() -> int:
        return stack._query('SELECT COUNT(*) FROM chat_watches')[0][0]

    before, followed = schedules(), watches()
    seen = len(stack.stand_in.texts(chat))
    stack.say(
        'create a schedule: every day at 09:00 check which store sold the '
        'most and tell me. Do not run it now.',
        group=group,
    )
    stack.next_text(chat, seen, TURN_TIMEOUT_S)
    _until(stack, lambda: schedules() == before + 1, 'no schedule row', 60)
    assert watches() == followed, 'a schedule is not followed'

    seen = len(stack.stand_in.texts(chat))
    stack.say(
        'also remember this for later: the parcel code is 7391',
        group=group,
    )
    stack.next_text(chat, seen, TURN_TIMEOUT_S)
    session = 'SELECT session_id FROM chat_sessions WHERE is_group = ?'
    [(stored,)] = stack._query(session, int(group))
    assert stored

    # Every process and everything held in memory is gone; only the
    # resumed session has the earlier messages.
    _restart(stack)
    seen = len(stack.stand_in.texts(chat))
    stack.say('what was the parcel code?', group=group)
    stack.next_text(chat, seen, TURN_TIMEOUT_S, contains='7391')
    assert stack._query(session, int(group)) == [(stored,)], 'not resumed'


# ── Cases without a model (a scripted fake agent) ────────


def case_connected(stack: ChatStack) -> None:
    """The bot is connected with its stored credentials and the bind
    code linked the sender; an unlinked sender gets only the hint; a
    server restart reconnects it with the same binding."""
    channel = stack.channel()
    assert channel['state'] == 'connected', channel
    binding = (
        'SELECT user_id FROM chat_bindings WHERE platform = ?',
        stack.stand_in.platform,
    )
    rows = stack._query(*binding)
    assert rows, 'the bind code linked nobody'
    case_stranger(stack, group=False)
    _restart(stack)
    assert stack.channel()['state'] == 'connected'
    assert stack._query(*binding) == rows, 'the restart dropped the binding'


def case_store_question(stack: ChatStack, *, group: bool) -> None:
    """A question about one store becomes that store's task; the figure
    is reported to that chat only, and the answer talks of no files."""
    other = stack.chat_id(not group)
    before = len(stack.stand_in.texts(other))
    chat, task = _ask_for_task(
        stack, 'what did acme-home sell yesterday?', group=group
    )
    assert task['store_id'] == stack.stores['acme-home'], task
    assert 'acme-home' in task['description'].lower(), task['description']
    # Taken before the task ends: the report may land before the poll
    # below sees the task completed.
    seen = len(stack.stand_in.texts(chat))
    deadline = time.monotonic() + TASK_TIMEOUT_S
    while stack.task(task['id'])['status'] not in _ENDED:
        assert time.monotonic() < deadline, stack.server.log
        time.sleep(1)
    done = stack.task(task['id'])
    assert done['status'] == 'completed', (done, stack.server.log)
    _final(stack, chat, seen, '990')
    for text in stack.stand_in.texts(chat)[seen:]:
        _assert_silent_on_files(text)
    stack.assert_chat_never_used_a_browser()
    stack.assert_contained()
    assert len(stack.stand_in.texts(other)) == before


def case_group_chat(stack: ChatStack) -> None:
    """In a group: a stranger gets the link hint and starts nothing; a
    linked member's question starts a task for that store, and its
    result is reported to the group only."""
    case_stranger(stack, group=True)
    case_store_question(stack, group=True)
