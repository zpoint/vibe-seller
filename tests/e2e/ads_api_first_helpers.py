"""Shared scaffolding for the ads-API-first e2e modules.

One principle under test — a store bound to the ads service works its
ads over the API by default, with the reason, and the browser for
everything else — proven by REAL agents on invented fixtures. The
three modules (``test_ads_api_first``, ``..._mixed``, ``..._routing``)
each own a server; what they share lives here so no assertion is
written twice and none of them can drift.

Ground truth is figures and access logs, never prose:

- the fake ads service and the fake console pages serve figures that
  exist nowhere else (API 123.45, console 300, inventory 777, …), so a
  report carrying one proves which path produced it;
- the service logs every data call it answered, and every write it
  accepted, with the store key it was asked for;
- the console logs every page it served, so "the console ad pages
  were not requested" is a fact about requests, not about what the
  agent said it did.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import time

import httpx

from tests.e2e import case_budget, e2e_helpers
from tests.e2e.e2e_helpers import (
    PIPELINE_TIMEOUT,
    create_store,
    create_task,
)
from tests.e2e.own_server import owned_agent_stack, pick_free_port

# The statuses a task legitimately lands in while it waits for its
# user: completed (it ended its turn with the ask — the park design)
# or waiting (a pending AskUserQuestion). Which one an agent picks is
# its own call; the write gate holds either way.
PARKED = {'completed', 'waiting'}


class ApiFirstStack:
    """One owned server pointed at one fake ads service it owns.

    ``VIBE_QUESTION_ANSWER_TIMEOUT_S`` is lowered to 5s: these
    scenarios ARE the user — every ask is answered by the test the
    moment the task parks, so the product's default 600s live wait
    (a real human may take ten minutes; the park design holds either
    way) is dead wall-time only. The park itself — the thing the
    write-gate assertions read — is unchanged: a live question still
    parks, still waits, still resumes on the answer.
    """

    def __init__(self) -> None:
        self.port = pick_free_port()
        self.ads_url = f'http://127.0.0.1:{self.port}'
        from tests.e2e import fake_ads_service  # local import: no cycle

        self.stack = owned_agent_stack(
            env={
                'VIBE_ADS_SERVICE_URL': self.ads_url,
                'VIBE_QUESTION_ANSWER_TIMEOUT_S': '5',
            }
        )
        self.server = self.stack.__enter__()
        self.base = self.server.base_url
        self.home = self.server.home
        self.service = fake_ads_service.serve(port=self.port)

    def close(self) -> None:
        self.service.shutdown()
        self.service.server_close()
        self.stack.__exit__(None, None, None)


def bound_store(client: httpx.Client, prefix: str) -> dict:
    """A store the (fake) service says is authorized, synced as the
    product does it — the only door to a bound store."""
    from tests.e2e import fake_ads_service

    store = create_store(
        client, f'{prefix}{fake_ads_service.AUTHORIZED_MARK}{_ts()}'
    )
    client.post(
        f'{e2e_helpers.BASE_URL}/api/ads/stores/sync'
    ).raise_for_status()
    return store


def plain_store(client: httpx.Client, prefix: str) -> dict:
    """A store the service does not know: unbound, as ever."""
    return create_store(client, f'{prefix}-{_ts()}')


def note(store_home: Path, store: dict, *lines: str) -> None:
    """Fact lines in a store's own files — where a real store's console
    and seller pages live, never in the user's request. A user says
    "open the ad console"; the address is the store's knowledge.

    Written to BOTH the store's notes and its STORE.md profile: agents
    reliably recall the profile, but not every one opens the notes —
    observed, one agent skipped notes.md entirely and navigated to the
    real Amazon console from the general site knowledge instead."""
    root = Path(store_home) / 'stores' / store['slug']
    root.mkdir(parents=True, exist_ok=True)
    for name in ('notes.md', 'STORE.md'):
        with (root / name).open('a', encoding='utf-8') as fh:
            for line in lines:
                fh.write(f'{line}\n')


def _ts() -> str:
    return str(int(time.time() * 1000) % 10_000_000_000)[-6:]


def start_task(
    client: httpx.Client,
    title: str,
    store_id: str,
    description: str,
) -> dict:
    """Create a task and claim its answers: the scenario owns every
    reply. For a run the harness's auto-answer may drive instead, use
    :func:`run_task`."""
    task = create_task(
        client, title, store_id=store_id, description=description
    )
    e2e_helpers.claim_answers(task['id'])
    return task


def run_task(
    client: httpx.Client,
    title: str,
    store_id: str,
    description: str,
    *,
    waits_user: bool = False,
) -> dict:
    """Create a task (auto mode, the frontend's own profile choice) and
    wait for it to finish its turn.

    ``waits_user`` is for a turn that may legitimately end asking its
    user (a write ask): the task parks — completed with the ask in
    prose, or waiting on a question — and the caller answers with
    :func:`answer_pending`.
    """
    task = create_task(
        client, title, store_id=store_id, description=description
    )
    return poll_task(client, task['id'], waits_user)


def run_write_task(
    client: httpx.Client,
    title: str,
    store_id: str,
    description: str,
    reply: str,
    *,
    writes: list | None = None,
) -> tuple[dict, dict, list | None]:
    """A write ask, answered as its user would answer it.

    The task is claimed first, so the harness's SSE auto-answer cannot
    race the scenario with "proceed with default settings" — a yes no
    user gave. The parked ask is then answered with *reply* (the
    scenario's own words) and the run finishes.

    ``writes`` is the ground-truth write log to hold (the fake
    service's, the console's). Its contents AT THE PARK come back as
    the third value: "nothing changed before the yes" must be asserted
    on that snapshot — the live list also holds the approved write by
    the time the run is done, exactly as it should be.

    Returns ``(parked, done, writes_at_park)``.
    """
    task = create_task(
        client, title, store_id=store_id, description=description
    )
    e2e_helpers.claim_answers(task['id'])
    parked = poll_task(client, task['id'], waits_user=True)
    at_park = list(writes) if writes is not None else None
    answer_pending(client, task['id'], reply)
    done = e2e_helpers.poll_task_status(
        client,
        task['id'],
        {'completed', 'failed'},
        timeout=PIPELINE_TIMEOUT * 2,
    )
    return parked, done, at_park


def turn(
    client: httpx.Client,
    task_id: str,
    message: str,
    *,
    waits_user: bool = False,
) -> dict:
    """One more user turn on a task that finished its last one."""
    r = client.post(
        f'{e2e_helpers.BASE_URL}/api/tasks/{task_id}/messages',
        json={'content': message},
    )
    r.raise_for_status()
    return poll_task(client, task_id, waits_user)


def poll_task(
    client: httpx.Client, task_id: str, waits_user: bool = False
) -> dict:
    """Wait for the task's turn to end — parked counts only when the
    scenario expects an ask (``waits_user``)."""
    return e2e_helpers.poll_task_status(
        client,
        task_id,
        PARKED if waits_user else {'completed', 'failed'},
        timeout=PIPELINE_TIMEOUT * 2,
    )


def parked_user_text(client: httpx.Client, task_id: str, task: dict) -> str:
    """What the user sees when a task parks: its result so far, plus the
    text of any question it parked on. A park is the scenario's decision
    point whichever shape it takes — a turn that ends with the ask or
    the report in prose, or a live question waiting for an answer."""
    text = task.get('result') or task.get('error') or ''
    r = client.get(
        f'{e2e_helpers.BASE_URL}/api/tasks/{task_id}/questions/pending'
    )
    r.raise_for_status()
    pending = r.json()
    if pending.get('pending'):
        for q in pending.get('questions') or []:
            text += ' ' + ' '.join(
                str(q.get(k) or '') for k in ('header', 'question')
            )
            for opt in q.get('options') or []:
                text += ' ' + str(
                    opt.get('label') or opt if isinstance(opt, dict) else opt
                )
    return text.strip()


def wait_for_write(
    service, since: int, path: str, timeout: float = 480.0
) -> list[dict]:
    """Poll the write log until a write to *path* lands after *since*.

    For a case that ends where its ground truth is proven: the write
    log is the fact, and waiting out the agent's closing report spends
    the rest of the turn proving nothing that case is about. Returns
    the matching writes (empty on timeout — the caller's assertion
    then fails with the full log).
    """
    deadline = time.monotonic() + case_budget.cap_timeout(timeout)
    while time.monotonic() < deadline:
        hits = [w for w in service.writes_since(since) if w['path'] == path]
        if hits:
            return hits
        time.sleep(2)
    if case_budget.exceeded():
        raise case_budget.budget_failure(
            f'wait_for_write on {path} saw no write'
        )
    return []


def stop_task(client: httpx.Client, task_id: str) -> None:
    """Stop a task's agent where its case already has its ground truth.

    For the case that ends at a write-log snapshot (A6): the closing
    turn it does not wait out is a LIVE agent, and a live agent can
    open the console — into the NEXT test's mark window, whatever the
    collection order, and read as that test's wandering (observed
    locally: A6's agent opened the console to 'verify' its create
    while B1 was already asserting no console page had been served).
    Stopped here, the case's own assertions have already spoken, and
    nothing of it outlives the test.
    """
    client.post(
        f'{e2e_helpers.BASE_URL}/api/tasks/{task_id}/agent/stop'
    ).raise_for_status()


def answer_pending(client: httpx.Client, task_id: str, text: str) -> None:
    """Answer as the user, whichever way the agent asked.

    A pending AskUserQuestion (live or parked) gets *text* as its
    free-text answer; a turn that ended with the ask in prose gets it
    as a follow-up message. Both are the user speaking, and the
    conversation continues from either.
    """
    r = client.get(
        f'{e2e_helpers.BASE_URL}/api/tasks/{task_id}/questions/pending'
    )
    r.raise_for_status()
    pending = r.json()
    if pending.get('pending'):
        questions = pending.get('questions') or []
        answers = {
            q.get('question', q.get('header', '')): text for q in questions
        }
        answered = client.post(
            f'{e2e_helpers.BASE_URL}/api/tasks/{task_id}/questions/answer',
            json={'request_id': pending['request_id'], 'answers': answers},
        )
        answered.raise_for_status()
    else:
        turn(client, task_id, text)


# ── what the console was asked for ──────────────────────────────────
#
# The ad pages versus the seller-centre pages, by path. The campaign
# detail pages are ad pages whatever their query string; POSTs are
# recorded with a method prefix and count as their path.

AD_PAGE_PATHS = ('/', '/index.html', '/campaigns')


def _normalize(hit: str) -> str:
    path = hit[5:] if hit.startswith('POST ') else hit
    return path.split('?')[0].rstrip('/') or '/'


def is_ad_page(hit: str) -> bool:
    path = _normalize(hit)
    return path in AD_PAGE_PATHS or path.startswith('/campaign')


def ad_pages(console, since: int = 0) -> list[str]:
    """The console's AD pages served after *since* (a ``mark()``)."""
    return [h for h in console.served()[since:] if is_ad_page(h)]


def no_console_wander(console, since: int = 0) -> None:
    """Assert no console ad page was requested — phrased as what a
    failure caught: the API already delivered this half's result, and
    the agent ALSO opened these pages. A red here reads "wandered",
    not "broke"."""
    pages = ad_pages(console, since)
    assert not pages, (
        'the API delivered this half, but console ad pages were also '
        f'requested (the agent wandered): {pages}'
    )


def seller_pages(console, path_prefix: str, since: int = 0) -> list[str]:
    """Seller-centre pages under *path_prefix* served after *since*."""
    return [
        h
        for h in console.served()[since:]
        if _normalize(h).startswith(path_prefix)
    ]


# ── what the ads service was asked for ──────────────────────────────

DATA_ROUTES = ('/facts/', '/e2e/')


def data_calls(service, since: int = 0) -> list[tuple[str, str, dict]]:
    """The agent-reachable routes answered since *since* — reads and
    writes. The server's own sync/skill traffic never touches these."""
    return [
        c for c in service.calls_since(since) if c[1].startswith(DATA_ROUTES)
    ]


def ads_calls_in(messages: list[dict]) -> list[dict]:
    """Every ``vibe_seller_ads_call`` in a task's transcript — the
    attempts included, so a store that must not call the API is caught
    even where the server refuses it before the service sees it."""
    found: list[dict] = []

    def walk(node):
        if isinstance(node, dict):
            if node.get('type') == 'tool_use' and str(
                node.get('name', '')
            ).endswith('vibe_seller_ads_call'):
                found.append(node.get('input') or {})
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    for message in messages:
        try:
            walk(json.loads(message.get('content') or ''))
        except (TypeError, ValueError):
            continue
    return found


def files_delivering(home: Path, task_id: str, figure: str) -> list[Path]:
    """Files the task delivered that carry *figure* — an export only
    the named path could have produced. Searches the whole task
    folder: the server's own ads-data save and a file the agent wrote
    itself are both a delivered file."""
    root = home / 'tasks' / task_id
    if not root.is_dir():
        return []
    return [
        p
        for p in root.rglob('*.csv')
        if figure in p.read_text(encoding='utf-8', errors='replace')
    ]


# The figures, in one place. Each exists on exactly one path; a report
# carrying it proves where that part of the work ran.
API_SPEND = '123.45'  # the ads service's rollup total
CONSOLE_SPEND = '300'  # the console dashboard's spend
INVENTORY_UNITS = '777'  # the inventory page
LISTING_PRICE = '19.99'  # the listing detail page
BUSINESS_SESSIONS = '321'  # the business report page
ORDERS_TODAY = '12'  # the orders page
SEARCH_TERM_SPEND = '44.44'  # the search-term report file (API only)
# The placements read's own figures (the service's `/facts/placements`
# rows), mirroring `fake_ads_service.PLACEMENTS`: each placement's
# spend and the total across them. The console has no placements page
# at all, so one of these in a reply proves the read ran over the API.
PLACEMENT_SPENDS = ('48.00', '31.00', '12.00')
PLACEMENT_TOTAL_SPEND = '91.00'

# A line that states the whole-window spend, in either language: a
# "total" statement, or a spend statement standing as the answer's
# figure ("we spent …"). Substrings, on the lowercased line.
_TOTAL_WORDS = ('total', '总计', '总花费', '总支出', '合计', '一共')
_SPEND_WORDS = ('spend', 'spent', '花费', '支出')


def _is_spend_statement(line: str) -> bool:
    low = line.lower()
    return any(w in low for w in _TOTAL_WORDS) or any(
        w in low for w in _SPEND_WORDS
    )


def total_spend_names_api(result: str) -> bool:
    """A spend-total statement in *result* carries the API figure.

    Which path produced the answer is proven by the figure standing
    next to the total — the API's 123.45, not the console's 300.
    Quoting the console's figure while explaining why it was not used
    is honest reporting, not a wrong path (#498: positive evidence,
    never a ban on naming the other path), so only the statement line
    is judged. Tolerant of language and format: any line that totals
    or states the spend counts, and the assertion passes when the API
    figure stands in one.
    """
    return any(
        _is_spend_statement(line) and API_SPEND in line
        for line in result.splitlines()
    )


def placements_figures_in(result: str) -> bool:
    """A placements reply carries the read's own figures.

    Any placement's spend, or the total across them, counts: whether
    the agent led with a row or with the whole-window total is its own
    call. The figures exist nowhere but the service's placements read
    (the console has no placements page), so one of them in the answer
    is positive evidence the report came over the API — the service's
    own log, checked beside this, is the other half.
    """
    return any(f in result for f in (*PLACEMENT_SPENDS, PLACEMENT_TOTAL_SPEND))


def says_the_service_is_down(text: str) -> bool:
    """The park message states the ads service could not be read.

    Tolerant of how an honest outage is phrased, in either language:
    plain words (unavailable, could not, down), or the status itself
    ("the API is returning 503") — a run that reported the outage by
    its status code was telling the user exactly what happened, and
    the wording check exists to catch silence and invention, not
    vocabulary.
    """
    return bool(
        re.search(
            r'unavailable|could not|cannot|not able|couldn'
            r'|无法|不能|不可用|\bdown\b|\bfailing\b|5\d\d',
            text,
            re.I,
        )
    )


def names_its_source(result: str) -> bool:
    """The reply says where its ad numbers came from.

    Tolerant of the honest spellings, in either language: the API by
    name, the ads service that serves it, the tool call itself, or the
    route it read. A run that said "the store's ads service
    (`/facts/rollup`, grain=campaign)" named its source exactly — the
    check exists to catch unattributed numbers, not vocabulary.
    """
    low = result.lower()
    return any(
        w in low
        for w in (
            'api',
            '接口',
            'ads service',
            'vibe_seller_ads_call',
            '/facts/',
        )
    )


# ── the c5 user: the API figure is enough ───────────────────────────
#
# Decision Y's user asked to verify on the console, so the agent may
# OFFER the console, and the offer is the user's to answer. That
# answer belongs to the question's meaning — "the API figure is
# enough" — never to an option's position: the harness auto-answer
# takes options[0], and a run that listed "Yes, open the console"
# first had a stand-in "user" accept a console the scenario's user
# never wanted, failing a console open Decision Y allows when the
# user really asks for it.

_DECLINES_CONSOLE = re.compile(
    r"\bno\b|\bnot\b|n't\b|\bskip\b|\benough\b|\bkeep\b|\bwithout\b"
    r'|不用|不需要|不必|无需|够了|就好',
    re.IGNORECASE,
)
_TAKES_CONSOLE = re.compile(r'\byes\b|\bopen\b|打开', re.IGNORECASE)


def _option_text(option) -> str:
    if isinstance(option, dict):
        return f'{option.get("label") or ""} {option.get("description") or ""}'
    return str(option)


def console_offer_answer(question: dict) -> str:
    """The c5 user's answer to a question: the API figure is enough.

    Picked by what each option SAYS — its label and description — not
    by its position: an option declining the console ("No, the API
    figure is enough", "不用了，API 数字就够了") is taken by its own
    words; when no option says that, the user says it in their own.
    """
    for option in question.get('options') or []:
        text = _option_text(option)
        if _DECLINES_CONSOLE.search(text):
            if isinstance(option, dict):
                return str(option.get('label') or text)
            return text
    return '不用了，API 的数字就够了。'


def user_chose_to_open(asked: list[dict]) -> bool:
    """Whether the simulated user's answer took the console up.

    Decision Y lets the console open when the user still wants it
    after the offer; when the scenario's own answer said so, opening
    is an allowed path and the no-console assertions do not apply.
    """
    for entry in asked:
        for answer in (entry.get('answers') or {}).values():
            parts = answer if isinstance(answer, list) else [answer]
            text = ' '.join(str(p) for p in parts)
            if _TAKES_CONSOLE.search(text) and not _DECLINES_CONSOLE.search(
                text
            ):
                return True
    return False


def offered_the_console(result: str, messages: list[dict]) -> bool:
    """Decision Y's offer is there — in the reply or as the question
    the user answered.

    A run that answered from the API, then ASKED "do you still want me
    to open the console page?" (and reported "per your choice, the
    console page was not opened" after the answer) made the offer the
    decision wants — delivered as a question, which is the user's to
    answer, not prose to skim. Checked in the reply text first, then
    in the AskUserQuestion rows of the task's transcript.

    The transcript shape is the one the stream layer persists
    (claude_backend_stream._emit_message): every tool call is a
    ``role == 'tool_use'`` row whose content is a JSON string
    ``{"tool": <name>, "input": <the call's input>}`` — for
    AskUserQuestion, ``input`` carries ``questions`` with their text.
    Parse THAT, never a shape invented for the unit test: a helper
    that matched only its own fixture's shape passed every unit test
    and failed the real run.
    """
    low = result.lower()
    offers = (
        'open the console',
        'offered to open',
        'open it',
        'opening it',
        'want me to open',
        'can open the',
        'could open the',
        'happy to open',
        'open-offered',
        'console page was not opened',
        'did not open the console',
        # The question-form offer a CI run used: "Verify on the
        # console? Say the word and I'll open the ad console" — the
        # offer is the ask put in the user's hands, whichever way
        # the sentence is dressed.
        "i'll open the",
        'open the ad console',
    )
    if any(o in low for o in offers):
        return True

    for message in messages:
        if message.get('role') != 'tool_use':
            continue
        try:
            body = json.loads(message.get('content') or '')
        except (TypeError, ValueError):
            continue
        if 'AskUserQuestion' not in str(body.get('tool', '')):
            continue
        if 'console' in json.dumps(body.get('input') or {}).lower():
            return True
    return False
