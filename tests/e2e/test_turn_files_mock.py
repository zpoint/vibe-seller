"""E2E (mock CLI): each turn shows the files it handed to the user.

Runs in the e2e-mock-cli job (no model credits) on a server this module
owns. The mock CLI writes a markdown summary, a CSV, a PNG and (when
asked) a zip and a folder, and records its answer through the REAL
``vibe_seller_set_task_result`` with ``files``, so the whole pipeline is
exercised: stdio MCP → API (snapshot copy) → backend stream (``files``
row after the turn's result) → DB → UI.

One task, four turns (``chat``, run once for the module):

1. attaches the CSV;
2. attaches the markdown and the PNG;
3. records an answer with NO files;
4. attaches the zip, the CSV, a workbook, a PDF and a slide deck, plus
   a missing path and a folder, which are skipped.

Every turn rewrites the files on disk, so turn 1's CSV is long
overwritten when the page is reloaded. Only a turn's lone file is
previewed; turns 2 and 4 are plain lists. So a second task
(``singles``) hands over one file per turn (markdown, image, workbook,
PDF, deck) for the previews, and a third (``batch``) 300 mixed files
in one turn. Each test reloads a task page in a real browser and checks
one behaviour there.
"""

import io
import json
import os
from pathlib import Path
import re
import time
import zipfile

import httpx
from playwright.sync_api import Page, expect
import pytest

from tests.e2e import e2e_helpers
from tests.e2e.e2e_helpers import create_store, create_task, login_client
from tests.e2e.own_server import owned_agent_stack

MOCK_CLI = os.environ.get('MOCK_CLI', '')
if not MOCK_CLI:
    pytest.skip(
        'MOCK_CLI not set — the turn-files mock e2e needs the mock CLI',
        allow_module_level=True,
    )

pytestmark = [pytest.mark.e2e]

TERMINAL_S = 120
# A turn's answer card that carries its files (ResultCard).
FILE_CARDS = '[data-testid="result-card"][data-file-count]'
TURNS = (
    '[[MOCK_TURN_FILES:t2:md,png]] add a chart',
    '[[MOCK_TURN_FILES:t3:]] just tell me the total',
    '[[MOCK_TURN_FILES:t4:zip,missing,dir,csv,xlsx,pdf,pptx]] bundle it',
)


def turn_csv(tag: str) -> str:
    # The same text tests/e2e/mock_cli.py writes for that turn.
    rows = '\n'.join(f'widget-{i:03d},{tag},{i}' for i in range(30))
    return f'sku,turn,qty\n{rows}\n'


@pytest.fixture(scope='module')
def files_server(tmp_path_factory):
    with owned_agent_stack(
        tmp_path_factory, 'turn-files-mock', env={'MOCK_CLI': MOCK_CLI}
    ) as server:
        yield server


def _login(base: str) -> httpx.Client:
    client = httpx.Client(timeout=60)
    login_client(client, base)
    client.patch(
        f'{base}/api/auth/me/profile', json={'plan_mode_default': False}
    ).raise_for_status()
    return client


@pytest.fixture
def api(files_server):
    client = _login(files_server.base_url)
    yield client
    client.close()


def _done(client: httpx.Client, task_id: str) -> dict:
    task = e2e_helpers.poll_task_status(
        client,
        task_id,
        {'completed'},
        fail_statuses={'failed'},
        timeout=TERMINAL_S,
    )
    assert task['status'] == 'completed', task.get('error')
    return task


def _turn(client: httpx.Client, base: str, task_id: str, text: str):
    r = client.post(
        f'{base}/api/tasks/{task_id}/messages', json={'content': text}
    )
    assert r.status_code == 200, r.text
    # Leave the old 'completed' behind before polling for the new one.
    deadline = time.time() + 30
    while time.time() < deadline:
        status = client.get(f'{base}/api/tasks/{task_id}').json()['status']
        if status != 'completed':
            break
        time.sleep(0.5)
    _done(client, task_id)


@pytest.fixture(scope='module')
def chat(files_server):
    """The four-turn task, run once: ``(base, store, task, rows, msgs)``."""
    base = files_server.base_url
    client = _login(base)
    store = create_store(client, f'turn-files-{int(time.time())}')
    task = create_task(
        client,
        'Sales export',
        store_id=store['id'],
        description='[[MOCK_TURN_FILES:t1:csv]] export the sales',
        profile_id=e2e_helpers.DEFAULT_PROFILE_ID,
    )
    task_id = task['id']
    _done(client, task_id)
    for text in TURNS:
        _turn(client, base, task_id, text)
    msgs = client.get(f'{base}/api/tasks/{task_id}/messages').json()
    client.close()
    rows = []
    for i, m in enumerate(msgs):
        if m['role'] == 'files':
            # Each turn's files row comes right after its result.
            assert msgs[i - 1]['role'] == 'result', [x['role'] for x in msgs]
            rows.append(json.loads(m['content']))
    yield base, store['id'], task_id, rows, msgs


# One file per turn: the kinds with a preview, each the turn's only
# file (a turn of several is a plain list with none).
SINGLES = ('md', 'png', 'xlsx', 'pdf', 'pptx')


@pytest.fixture(scope='module')
def singles(files_server):
    """Five turns of one file each: ``(base, store, task)``."""
    base = files_server.base_url
    client = _login(base)
    store = create_store(client, f'turn-single-{int(time.time())}')
    task = create_task(
        client,
        'One at a time',
        store_id=store['id'],
        description=f'[[MOCK_TURN_FILES:s1:{SINGLES[0]}]] the summary',
        profile_id=e2e_helpers.DEFAULT_PROFILE_ID,
    )
    _done(client, task['id'])
    for n, kind in enumerate(SINGLES[1:], start=2):
        _turn(
            client,
            base,
            task['id'],
            f'[[MOCK_TURN_FILES:s{n}:{kind}]] now the {kind}',
        )
    client.close()
    yield base, store['id'], task['id']


def _open(page: Page, chat) -> tuple:
    """Reload the task page; ``(groups, asks)`` in document order."""
    base, store_id, task_id, _, _ = chat
    page.goto(f'{base}/stores/{store_id}/tasks/{task_id}')
    groups = page.locator(FILE_CARDS)
    expect(groups).to_have_count(3, timeout=20_000)
    asks = [page.get_by_text(t.split(']] ')[1]).first for t in TURNS]
    return groups, asks


def _open_single(page: Page, singles, kind: str):
    """Reload the one-file task; the open group of *kind*'s turn."""
    base, store_id, task_id = singles
    page.goto(f'{base}/stores/{store_id}/tasks/{task_id}')
    groups = page.locator(FILE_CARDS)
    expect(groups).to_have_count(len(SINGLES), timeout=20_000)
    group = groups.nth(SINGLES.index(kind))
    _ensure_open(group)
    return group


def _toggle(group):
    """The card's whole header line (its Show/Hide toggle)."""
    return group.get_by_role('button').first


def _ensure_open(group) -> None:
    if _toggle(group).get_attribute('aria-expanded') == 'false':
        _toggle(group).click()
    expect(_toggle(group)).to_have_attribute('aria-expanded', 'true')


def _card(group, name: str):
    """A lone file's row with its open preview, or the popup's card."""
    return group.locator(f'[data-testid="turn-file"][data-file-name="{name}"]')


def _file(group, name: str):
    """A file's row (a lone file's preview sits under it)."""
    return group.locator(
        f'[data-testid="turn-file-row"][data-file-name="{name}"]'
    )


def _names(group) -> list[str]:
    files = group.get_by_test_id('turn-file-row')
    return [
        files.nth(i).get_attribute('data-file-name')
        for i in range(files.count())
    ]


PREVIEWS = ('md', 'table', 'text', 'thumb', 'pdf')


def _no_previews(locator) -> None:
    for preview in PREVIEWS:
        expect(locator.get_by_test_id(f'turn-file-{preview}')).to_have_count(0)


def _before(a, b) -> bool:
    """``a`` comes before ``b`` in the document."""
    return a.evaluate(
        '(x, y) => !!(x.compareDocumentPosition(y) & 4)', b.element_handle()
    )


def _download(page: Page, link) -> bytes:
    with page.expect_download() as dl:
        link.click()
    return Path(dl.value.path()).read_bytes()


def _loaded(page: Page, img) -> None:
    page.wait_for_function(
        '(img) => img.complete && img.naturalWidth > 0',
        arg=img.element_handle(),
        timeout=10_000,
    )


def test_each_turn_records_its_own_files(chat, api):
    base, _, task_id, rows, msgs = chat
    assert [[f['name'] for f in r] for r in rows] == [
        ['sales.csv'],
        ['summary.md', 'chart.png'],
        ['bundle.zip', 'sales.csv', 'stock.xlsx', 'invoice.pdf', 'deck.pptx'],
    ]
    # Turn 4 rewrote the workspace CSV; turn 1's copy is turn 1's.
    live = api.get(f'{base}/api/tasks/{task_id}/files/sales.csv')
    assert live.text == turn_csv('t4')
    assert api.get(f'{base}{rows[0][0]["url"]}').text == turn_csv('t1')
    # The tool reply named the two skipped paths.
    said = ' '.join(m['content'] for m in msgs if m['role'] == 'assistant')
    assert '"missing.csv"' in said and '"out"' in said, said


def test_a_turn_without_files_shows_no_card(chat, authenticated_page: Page):
    page = authenticated_page
    groups, (ask2, ask3, ask4) = _open(page, chat)
    # Turn 1's card, turn 2's question, turn 2's card, turn 3's question
    # — then the next card with files is turn 4's, after turn 4's
    # question: turn 3 (no files) has none, and its neighbours keep theirs.
    assert _before(groups.nth(0), ask2)
    assert _before(ask2, groups.nth(1))
    assert _before(groups.nth(1), ask3)
    assert _before(ask4, groups.nth(2))
    # Each turn's files are in its answer's card, never a card of their
    # own: four answers, four cards. Folded, a card names its count.
    expect(page.get_by_test_id('result-card')).to_have_count(4)
    expect(groups.nth(0)).to_contain_text('1 file')
    expect(groups.nth(1)).to_contain_text('2 files')


def test_several_files_are_a_plain_list(chat, authenticated_page: Page):
    page = authenticated_page
    groups, _ = _open(page, chat)
    for n, names in ((1, ['summary.md', 'chart.png']), (2, None)):
        group = groups.nth(n)
        _ensure_open(group)
        rows = group.get_by_test_id('turn-file-row')
        if names:
            expect(rows).to_have_count(len(names))
            assert _names(group) == names
        expect(group.get_by_test_id('turn-file')).to_have_count(0)
        _no_previews(group)
        # Five or fewer: nothing folded away.
        expect(group.get_by_test_id('turn-files-more')).to_have_count(0)


def test_previews_open_and_close_on_the_header(
    chat, singles, authenticated_page: Page
):
    page = authenticated_page
    groups, _ = _open(page, chat)
    first = groups.nth(0)
    # An earlier turn folds to its names; the header line toggles it.
    expect(_toggle(first)).to_have_attribute('aria-expanded', 'false')
    expect(first.get_by_test_id('turn-file-table')).to_have_count(0)
    _toggle(first).click()
    # One style for any count: a lone file is the same row in the same
    # list box as several, its preview open under the row.
    listing = first.get_by_test_id('turn-files-list')
    expect(listing.get_by_test_id('turn-file-row')).to_have_count(1)
    table = listing.get_by_test_id('turn-file-table')
    expect(table.get_by_role('cell', name='widget-000')).to_be_visible()
    expect(table.get_by_role('cell', name='t1').first).to_be_visible()
    _toggle(first).click()
    expect(first.get_by_test_id('turn-file-table')).to_have_count(0)

    md_turn = _open_single(page, singles, 'md')
    md = md_turn.get_by_test_id('turn-file-md')
    expect(md.get_by_role('heading', name='Summary s1')).to_be_visible()
    md_turn.get_by_role('button', name='Show more').click()
    expect(md.get_by_text('point 11 of s1')).to_be_visible()
    md_turn.get_by_role('button', name='Show less').click()
    expect(md_turn.get_by_role('button', name='Show more')).to_be_visible()
    _toggle(md_turn).click()
    expect(md_turn.get_by_test_id('turn-file-md')).to_have_count(0)


def test_the_image_loads_and_opens_full_size(singles, authenticated_page: Page):
    page = authenticated_page
    group = _open_single(page, singles, 'png')
    thumb = group.get_by_test_id('turn-file-thumb')
    expect(thumb).to_be_visible()
    _loaded(page, thumb)
    thumb.click()
    full = page.get_by_test_id('turn-file-full')
    expect(full).to_be_visible()
    _loaded(page, full.locator('img'))
    full.click()
    expect(full).to_have_count(0)
    # Escape closes it too, and focus returns to the thumbnail.
    thumb.click()
    expect(full).to_be_visible()
    page.keyboard.press('Escape')
    expect(full).to_have_count(0)
    focused = thumb.evaluate(
        '(img) => document.activeElement === img.closest("button")'
    )
    assert focused
    # The thumbnail fits its box: no strip of empty card under it.
    box = group.get_by_test_id('turn-file-thumb').evaluate(
        '(img) => { const b = img.closest("button").getBoundingClientRect();'
        ' const i = img.getBoundingClientRect();'
        ' return [b.top <= i.top, i.bottom <= b.bottom + 1] }'
    )
    assert box == [True, True], box


def test_every_kind_downloads_the_turns_copy(
    chat, api, authenticated_page: Page
):
    base, _, _, rows, _ = chat
    page = authenticated_page
    groups, _ = _open(page, chat)
    for n, row in enumerate(rows):
        group = groups.nth(n)
        _ensure_open(group)
        for entry in row:
            link = _file(group, entry['name']).get_by_test_id(
                'turn-file-download'
            )
            got = _download(page, link)
            assert got == api.get(f'{base}{entry["url"]}').content, entry
    # Turn 1's CSV is still turn 1's, though the file now says t4.
    link = _file(groups.nth(0), 'sales.csv').get_by_test_id(
        'turn-file-download'
    )
    assert _download(page, link).decode() == turn_csv('t1')


def test_a_zip_is_download_only(chat, api, authenticated_page: Page):
    base, _, _, rows, _ = chat
    page = authenticated_page
    groups, _ = _open(page, chat)
    last = groups.nth(2)
    # The latest answer's files are open.
    expect(_toggle(last)).to_have_attribute('aria-expanded', 'true')
    row = _file(last, 'bundle.zip')
    expect(row).to_contain_text('ZIP')
    _no_previews(row)
    got = _download(page, row.get_by_test_id('turn-file-download'))
    assert got == api.get(f'{base}{rows[2][0]["url"]}').content
    assert zipfile.ZipFile(io.BytesIO(got)).namelist() == ['part.txt']


def test_skipped_paths_leave_the_kept_files(chat, authenticated_page: Page):
    page = authenticated_page
    groups, _ = _open(page, chat)
    last = groups.nth(2)
    _ensure_open(last)
    assert _names(last) == [
        'bundle.zip',
        'sales.csv',
        'stock.xlsx',
        'invoice.pdf',
        'deck.pptx',
    ]
    expect(last).not_to_contain_text('missing.csv')
    expect(
        _file(last, 'sales.csv').get_by_test_id('turn-file-download')
    ).to_be_visible()


def test_a_turn_downloads_whole_as_one_zip(chat, api, authenticated_page: Page):
    page = authenticated_page
    groups, _ = _open(page, chat)
    last = groups.nth(2)
    got = _download(page, last.get_by_test_id('turn-files-zip'))
    assert sorted(zipfile.ZipFile(io.BytesIO(got)).namelist()) == sorted([
        'bundle.zip',
        'sales.csv',
        'stock.xlsx',
        'invoice.pdf',
        'deck.pptx',
    ])
    # A lone file has nothing to bundle.
    expect(groups.nth(0).get_by_test_id('turn-files-zip')).to_have_count(0)


def test_generated_files_hold_the_originals_only(
    chat, authenticated_page: Page
):
    _, _, task_id, _, _ = chat
    page = authenticated_page
    _open(page, chat)
    header = page.get_by_role(
        'button', name=re.compile('files the AI made while working')
    )
    expect(header).to_have_attribute('aria-expanded', 'false')
    # The ZIP shows up only with the list.
    expect(page.get_by_text('Download All (ZIP)')).to_have_count(0)
    header.click()
    expect(header).to_have_attribute('aria-expanded', 'true')
    for name in ('sales.csv', 'summary.md', 'chart.png', 'bundle.zip'):
        link = page.locator(f'a[href="/api/tasks/{task_id}/files/{name}"]')
        expect(link).to_be_visible()
    expect(page.get_by_test_id('folder-out')).to_be_visible()
    # The turns' copies never show up as workspace files.
    expect(page.locator('a[href*="/files/.turn-files"]')).to_have_count(0)
    expect(page.get_by_text('.turn-files')).to_have_count(0)

    got = _download(page, page.get_by_text('Download All (ZIP)'))
    names = zipfile.ZipFile(io.BytesIO(got)).namelist()
    originals = {
        'sales.csv',
        'summary.md',
        'chart.png',
        'bundle.zip',
        'out/part.txt',
    }
    assert originals <= set(names), names
    assert not [n for n in names if '.turn-files' in n], names


def test_workbook_pdf_and_deck_cards(singles, authenticated_page: Page):
    page = authenticated_page
    # The workbook: its first sheet's first rows, with the sheet name.
    sheet = _card(_open_single(page, singles, 'xlsx'), 'stock.xlsx')
    table = sheet.get_by_test_id('turn-file-table')
    expect(table.get_by_role('columnheader', name='sku')).to_be_visible()
    expect(table.get_by_role('cell', name='widget-000')).to_be_visible()
    expect(table.get_by_role('row')).to_have_count(20)
    expect(sheet).to_contain_text('Sheet: Stock')
    expect(sheet).to_contain_text('First 20 rows')
    # The PDF: page 1 drawn by pdf.js, with ink on it.
    pdf = _card(_open_single(page, singles, 'pdf'), 'invoice.pdf')
    canvas = pdf.get_by_test_id('turn-file-pdf')
    expect(canvas).to_have_attribute('data-rendered', 'true', timeout=20_000)
    expect(pdf).to_contain_text('Page 1 of 1')
    inked = canvas.evaluate(
        """(c) => {
            const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data
            for (let i = 0; i < d.length; i += 4) {
                if (d[i] < 128 && d[i + 3] > 0) return true
            }
            return false
        }"""
    )
    assert inked, 'the PDF page drew no text'
    # The deck: download only, even alone.
    deck = _card(_open_single(page, singles, 'pptx'), 'deck.pptx')
    expect(deck).to_contain_text('PPTX')
    _no_previews(deck)
    expect(deck.get_by_test_id('turn-file-download')).to_be_visible()


def test_a_listed_file_previews_in_a_popup(chat, authenticated_page: Page):
    page = authenticated_page
    groups, _ = _open(page, chat)
    last = groups.nth(2)
    _ensure_open(last)
    dialog = page.get_by_test_id('turn-file-dialog')

    def open_row(name: str):
        _file(last, name).get_by_test_id('turn-file-open').click()
        expect(dialog).to_be_visible()
        expect(dialog.get_by_test_id('turn-file')).to_have_attribute(
            'data-file-name', name
        )

    # A CSV: its first rows; the close button shuts it.
    open_row('sales.csv')
    table = dialog.get_by_test_id('turn-file-table')
    expect(table.get_by_role('cell', name='widget-000')).to_be_visible()
    dialog.get_by_test_id('turn-file-dialog-close').click()
    expect(dialog).to_have_count(0)
    # A workbook: its first sheet; Escape shuts it.
    open_row('stock.xlsx')
    expect(dialog).to_contain_text('Sheet: Stock')
    expect(
        dialog.get_by_test_id('turn-file-table').get_by_role('row')
    ).to_have_count(20)
    page.keyboard.press('Escape')
    expect(dialog).to_have_count(0)
    # A PDF: page 1 drawn; a click outside the card shuts it.
    open_row('invoice.pdf')
    expect(dialog.get_by_test_id('turn-file-pdf')).to_have_attribute(
        'data-rendered', 'true', timeout=20_000
    )
    dialog.click(position={'x': 5, 'y': 5})
    expect(dialog).to_have_count(0)
    # No preview, no popup: the row has nothing to click.
    for name in ('deck.pptx', 'bundle.zip'):
        expect(
            _file(last, name).get_by_test_id('turn-file-open')
        ).to_have_count(0)
        _file(last, name).click()
        expect(dialog).to_have_count(0)

    # An image: its full size opens over the popup, and Escape closes
    # only the top one.
    second = groups.nth(1)
    _ensure_open(second)
    _file(second, 'chart.png').get_by_test_id('turn-file-open').click()
    thumb = dialog.get_by_test_id('turn-file-thumb')
    _loaded(page, thumb)
    thumb.click()
    full = page.get_by_test_id('turn-file-full')
    expect(full).to_be_visible()
    page.keyboard.press('Escape')
    expect(full).to_have_count(0)
    expect(dialog).to_be_visible()
    page.keyboard.press('Escape')
    expect(dialog).to_have_count(0)


# ── a turn of hundreds of files ──────────────────────

# The batch mock_cli writes for a ``many`` turn: 300 mixed files.
MANY_KINDS = ('png', 'xlsx', 'txt', 'csv', 'pdf', 'png', 'md', 'zip')
MANY = [f'item-{i:03d}.{MANY_KINDS[i % len(MANY_KINDS)]}' for i in range(300)]
LIST_FILES = 5  # frontend/src/lib/turnFiles.ts


@pytest.fixture(scope='module')
def batch(files_server):
    """One turn that hands over 300 mixed files: ``(base, store, task,
    row)``."""
    base = files_server.base_url
    client = _login(base)
    store = create_store(client, f'turn-batch-{int(time.time())}')
    task = create_task(
        client,
        'Listing images',
        store_id=store['id'],
        description='[[MOCK_TURN_FILES:many:many]] export every listing file',
        profile_id=e2e_helpers.DEFAULT_PROFILE_ID,
    )
    _done(client, task['id'])
    msgs = client.get(f'{base}/api/tasks/{task["id"]}/messages').json()
    client.close()
    [row] = [json.loads(m['content']) for m in msgs if m['role'] == 'files']
    yield base, store['id'], task['id'], row


def test_hundreds_of_files_stay_one_tidy_card(
    batch, api, authenticated_page: Page
):
    base, store_id, task_id, row = batch
    # Every file is kept, in the agent's order, as one turn.
    assert [f['name'] for f in row] == MANY
    assert len({f['turn'] for f in row}) == 1

    page = authenticated_page
    page.goto(f'{base}/stores/{store_id}/tasks/{task_id}')
    group = page.locator(FILE_CARDS)
    expect(group).to_have_count(1, timeout=20_000)
    expect(_toggle(group)).to_have_attribute('aria-expanded', 'true')
    # A plain list: the first few rows, no previews, the rest folded.
    rows = group.get_by_test_id('turn-file-row')
    expect(rows).to_have_count(LIST_FILES)
    assert _names(group) == MANY[:LIST_FILES]
    _no_previews(group)
    more = group.get_by_test_id('turn-files-more')
    expect(more).to_contain_text(f'{len(MANY) - LIST_FILES} more files')
    more.click()
    expect(rows).to_have_count(len(MANY))
    assert _names(group) == MANY
    _no_previews(group)

    # The open list scrolls inside the card: the card stays a bounded
    # height and the page never scrolls sideways.
    listing = group.get_by_test_id('turn-files-list').locator('ul')
    box = listing.bounding_box()
    assert box and box['height'] <= 400, box
    assert listing.evaluate('(e) => e.scrollHeight > e.clientHeight')
    assert page.evaluate(
        '() => document.documentElement.scrollWidth'
        ' <= document.documentElement.clientWidth'
    )
    # A row's thumbnail loads once it is in view; a far row downloads.
    _loaded(page, _file(group, 'item-000.png').locator('img'))
    last = rows.last
    last.scroll_into_view_if_needed()
    got = _download(page, last.get_by_test_id('turn-file-download'))
    assert got == api.get(f'{base}{row[-1]["url"]}').content
    # Folding the rest again leaves the first few.
    more.click()
    expect(rows).to_have_count(LIST_FILES)

    # One ZIP holds every file of the turn.
    got = _download(page, group.get_by_test_id('turn-files-zip'))
    assert sorted(zipfile.ZipFile(io.BytesIO(got)).namelist()) == sorted(MANY)
