"""Invariants for the seller-central browser helpers (``bh_*.py``).

Two bug classes these pin, both observed live on a real store:

* **The console language follows the SESSION, not the subdomain.** A
  Chinese seller-central session renders 提交商品 / （自动检测）/
  下载处理一览 where the English docs say "Submit products" /
  "(automatically detected)" / "Download Processing Summary". An
  English-only regex over ``innerText`` / a kat-button ``label`` then
  reports "not detected" on a page a human submits in one click — which
  is exactly what happened: the upload helper reported
  ``detected: false`` on every attempt, the agent concluded the upload
  entry point was broken, hand-drove onto the wrong page, and blamed a
  leftover banner. So: a helper may not gate a decision on an
  English-only UI-text match. Prefer structure (a button flipping
  ``disabled`` → enabled); where a label is unavoidable, carry the
  non-Latin variants.

* **The URL subdomain does not decide the marketplace.** A ``.ae`` page
  happily renders under an SA session, so an AE-stamped flat file can
  land in SA's upload history — and did. Both sides are machine-readable
  ids (the file's ``primaryMarketplaceId`` stamp, the page's ``ue_mid``),
  so the upload helper must compare them rather than trust the host.

The scan is deliberately source-level: these scripts are fed to
``browser-use`` on stdin and execute browser globals at import; most
cannot be imported in a unit test at all (bh_switch_marketplace is
import-safe and additionally unit-tested for its pure logic in
test_switch_marketplace_logic.py — the source scan here pins the
invariants that live in its browser-executed strings, which no import
can reach).
"""

import fnmatch
import os
from pathlib import Path
import re

import pytest

from app.ai.stop_gates import listing_upload_gate

pytestmark = pytest.mark.unit

_SCRIPTS = Path(__file__).resolve().parents[2] / 'app' / 'skills_v2'
_HELPERS = sorted(_SCRIPTS.glob('*/scripts/bh_*.py'))

# A JS regex literal used as `/…/i.test(<expr>)` inside an embedded
# snippet, with the tested expression captured — what a pattern is
# matched AGAINST decides whether it is UI copy at all.
_JS_TEST = re.compile(
    r'/(?P<pat>(?:\\.|[^/\\\n])+)/i?\.test\((?P<expr>[A-Za-z_$][\w$]*)'
)
# Expressions that hold an Amazon API TOKEN, not user-facing copy: an
# `icon="download"` attribute reads the same in every console language,
# so matching English there is correct. The name is the contract — a
# helper that wants this exemption must read into one of these, which
# makes the claim visible in review instead of implied by a regex.
_API_TOKEN_EXPRS = {'apiToken'}
# A `_click_text('…')` pattern argument (the download helper's clicker).
_CLICK_TEXT = re.compile(r"_click_text\(\s*'([^']+)'")

# Patterns that are NOT user-visible copy, so they need no translation:
#   ^Amazon\.      — the store-picker labels ("Amazon.sa"), Latin in
#                    every console language because they are the brand.
#   ROW|TR         — tag names, walking up to a row element.
#   {pattern}      — an f-string placeholder; the values that fill it
#                    are asserted separately below.
_STRUCTURAL = {
    r'^Amazon\\.',
    'ROW|TR',
    '{pattern}',
}

_NON_LATIN = re.compile(r'[　-鿿؀-ۿ]')


# Adjacent Python string literals implicitly concatenate, so one JS
# snippet is usually split across several source lines — and a regex
# literal can straddle the seam (`… /submit products/i` on one line,
# `.test(e.innerText…)` on the next). Stitch the seams shut before
# scanning, or the scan misses exactly the matches that broke live.
_SEAM = re.compile(r'[\'"]\s*\n\s*[fr]?[\'"]')


def _ui_text_patterns(src):
    """Yield every pattern the source matches page text against."""
    for m in _JS_TEST.finditer(_SEAM.sub('', src)):
        if m.group('expr') in _API_TOKEN_EXPRS:
            continue
        yield m.group('pat')
    for m in _CLICK_TEXT.finditer(src):
        yield m.group(1)


def test_helpers_exist():
    assert _HELPERS, 'no bh_*.py helpers found — did the tree move?'


# Helpers whose every page carries its language IN THE URL, so English
# copy is what renders whatever the session prefers. noon's portals are
# addressed as `…noon.partners/en/…` (login included); seller central is
# not, which is what this test exists for.
_URL_PINNED_LANGUAGE = {'bh_noon_catalog.py', 'bh_noon_signin.py'}


def test_url_pinned_helpers_really_pin_the_language():
    for name in _URL_PINNED_LANGUAGE:
        (path,) = [p for p in _HELPERS if p.name == name]
        urls = re.findall(r'https://[^\s\'"]+', path.read_text('utf-8'))
        assert urls and all('/en/' in u for u in urls), (
            f'{name} loads a page without /en/ in its URL'
        )


@pytest.mark.parametrize('path', _HELPERS, ids=lambda p: p.name)
def test_no_english_only_ui_text_match(path):
    if path.name in _URL_PINNED_LANGUAGE:
        pytest.skip('language is pinned by the /en/ URL')
    src = path.read_text(encoding='utf-8')
    offenders = [
        pat
        for pat in _ui_text_patterns(src)
        if pat not in _STRUCTURAL
        and re.search(r'[a-z]', pat, re.I)
        and not _NON_LATIN.search(pat)
    ]
    assert not offenders, (
        f'{path.name} matches seller-central UI text in English only: '
        f'{offenders}. The console language follows the SESSION — a ZH '
        'session renders 提交商品 / 下载处理一览 and this match silently '
        'misses. Read the state structurally, or add the ZH/AR variants.'
    )


def test_click_text_patterns_are_multilingual():
    """The download helper clicks by label — every label needs ZH."""
    src = (
        _SCRIPTS / 'amazon-listing' / 'scripts' / 'bh_download_template.py'
    ).read_text(encoding='utf-8')
    pats = _CLICK_TEXT.findall(src)
    assert pats, '_click_text call sites vanished — update this test'
    for pat in pats:
        assert _NON_LATIN.search(pat), f'{pat!r} has no ZH variant'


def test_upload_helper_compares_marketplace_ids():
    """The upload refuses to land a file on the wrong storefront.

    The check must use the two machine-readable ids, never the host: a
    `.ae` URL under an SA session is how an AE relist ended up in SA's
    upload history.
    """
    src = (
        _SCRIPTS / 'amazon-listing' / 'scripts' / 'bh_upload_flatfile.py'
    ).read_text(encoding='utf-8')
    assert 'primaryMarketplaceId' in src, 'file stamp never read'
    assert 'ue_mid' in src, 'live marketplace never read'
    # The guard has to fire BEFORE the file is staged/submitted.
    guard = src.index('MARKETPLACE MISMATCH')
    stage = src.index('DOM.setFileInputFiles')
    assert guard < stage, 'marketplace check runs after staging'
    # ...and it must fail CLOSED. If either id is unreadable the helper
    # cannot prove where the feed lands, and "probably the right one" is
    # precisely what put a file in the wrong marketplace's history.
    for missing in (
        "if not out['file_marketplace']:",
        "if not out['marketplace']:",
    ):
        assert missing in src, f'no refusal branch for {missing}'
        assert src.index(missing) < stage, 'proof check runs after staging'


def test_the_template_downloader_arms_nothing():
    """Reading a category is not a declaration of an upload.

    ``bh_download_template`` used to write ``UPLOAD_PENDING.json`` on
    every template fetch, and the gate treated that file as "an upload is
    intended this turn" — so a task that only downloaded a template to
    INSPECT its field set (step 1-2 of the skill's own loop) was refused
    for an unverified upload. The helper now carries no marker logic at
    all.
    """
    src = (
        _SCRIPTS / 'amazon-listing' / 'scripts' / 'bh_download_template.py'
    ).read_text(encoding='utf-8')
    for armed in ('UPLOAD_PENDING', 'UPLOAD_ATTEMPT', 'MARKER_DIR', 'open('):
        assert armed not in src, f'template downloader still writes {armed!r}'


def test_the_upload_helper_arms_at_the_upload():
    """The arm point is the upload helper itself, past its own refusals."""
    src = (
        _SCRIPTS / 'amazon-listing' / 'scripts' / 'bh_upload_flatfile.py'
    ).read_text(encoding='utf-8')
    # The WRITE site, not the constant's definition (which sits at the
    # top of the file, before every refusal).
    assert "ARM_MARKER_NAME = 'UPLOAD_ATTEMPT.json'" in src
    # Exactly one name is written: remote skill sync never overwrites a
    # file an installed package already has, so a released server only
    # ever meets ITS OWN helpers — there is no cross-version marker to
    # keep in step, and an alias would be dead weight that re-arms nothing.
    assert 'LEGACY_ARM_NAME' not in src
    assert 'UPLOAD_PENDING' not in src
    arm = src.index('open(os.path.join(d, ARM_MARKER_NAME)')
    stage = src.index('DOM.setFileInputFiles')
    # Nothing is owed when the helper refused before it could upload: no
    # disabled-row pass, no signed-out page, no marketplace disagreement.
    for refused_first in (
        'REFUSED: the upload file carries',
        'signed out --',
        'MARKETPLACE MISMATCH',
    ):
        assert src.index(refused_first) < arm, f'{refused_first} arms anyway'
    # ...and it arms BEFORE the bytes are handed over, so a helper that
    # staged then missed the Submit click (the observed bypass — the agent
    # finished by hand) is still gated.
    assert arm < stage, 'arming after staging misses the hand-finish bypass'


def test_the_gate_reads_the_marker_the_helper_writes():
    """Cross-pin the two halves: a rename on one side breaks this test.

    The gate (server) and the helper (skill script) ship in the SAME
    release — remote sync cannot replace an installed skill file — so the
    marker name is an internal contract, and it is exactly the kind of
    contract that rots silently when someone edits one side.
    """
    src = (
        _SCRIPTS / 'amazon-listing' / 'scripts' / 'bh_upload_flatfile.py'
    ).read_text(encoding='utf-8')
    # UPLOAD_BATCH_{ref}.json is an f-string, so the id part is matched
    # as a placeholder and fnmatch's * covers it below.
    written = set(re.findall(r"'(UPLOAD_[A-Za-z_{}]+\.json)'", src))
    assert written, 'the upload helper writes no marker any more'
    for pattern in (
        listing_upload_gate.ATTEMPT_GLOB,
        listing_upload_gate.MARKER_GLOB,
    ):
        matched = [n for n in written if fnmatch.fnmatch(n, pattern)]
        assert matched, f'nothing writes what the gate reads as {pattern!r}'


def _disabled_rows_fn():
    """Exec just `_disabled_rows` (and its token set) out of the helper."""
    src = (
        _SCRIPTS / 'amazon-listing' / 'scripts' / 'bh_upload_flatfile.py'
    ).read_text(encoding='utf-8')
    start = src.index('_DISABLED_TOKENS = ')
    end = src.index('\n\n\n_bad = ', start)
    ns = {'os': os}
    exec(src[start:end], ns)  # noqa: S102 - our own source, under test
    return ns['_disabled_rows'], src


@pytest.mark.parametrize(
    'head, rows, bad',
    [
        (
            ['item_sku', 'update_delete'],
            [['A-1', 'partialupdate'], ['A-2', ''], ['A-3', 'Delete']],
            [('A-3', 'delete')],
        ),
        (
            ['contribution_sku#1.value', '::record_action'],
            [
                ['B-1', 'Create or Replace (Full Update)'],
                ['B-2', 'Edit (Partial Update)'],
            ],
            [('B-1', 'create or replace (full update)')],
        ),
        (['item_sku', 'update_delete'], [['C-1', 'partialupdate']], []),
    ],
)
def test_upload_refuses_full_update_and_delete_rows(tmp_path, head, rows, bad):
    """A hand-written upload file never went through `fill`.

    So the upload helper reads the operation column itself and refuses a
    full-update or delete row before anything is staged.
    """
    fn, src = _disabled_rows_fn()
    f = tmp_path / 'up.txt'
    lines = [['settings=x'], ['label'], head] + rows
    f.write_text('\n'.join('\t'.join(r) for r in lines), encoding='utf-8')
    assert fn(str(f)) == bad
    assert src.index('REFUSED: the upload file') < src.index(
        'DOM.setFileInputFiles'
    )


def test_upload_full_update_opt_in_never_covers_delete(tmp_path):
    """ALLOW_FULL_UPDATE=1 lets a full update through; a delete never."""
    fn, src = _disabled_rows_fn()
    f = tmp_path / 'up.txt'
    lines = [
        ['settings=x'],
        ['label'],
        ['contribution_sku#1.value', '::record_action'],
        ['B-1', 'Create or Replace (Full Update)'],
        ['B-2', 'Delete'],
    ]
    f.write_text('\n'.join('\t'.join(r) for r in lines), encoding='utf-8')
    assert fn(str(f), allow_full=True) == [('B-2', 'delete')]
    assert "os.environ.get('ALLOW_FULL_UPDATE'" in src


def test_upload_helper_checks_the_INTENDED_marketplace_too():
    """Two ids agreeing is not enough — they can agree on the wrong one.

    Observed live: an AE rebuild was uploaded on `sellercentral.amazon.ae`
    while the session was still on SA, with an SA-stamped template. File
    stamp == live `ue_mid`, so a two-way check passed, and the feed
    listed on SA. The marketplace the CALLER meant is the third party,
    and the host is how they said it.
    """
    src = (
        _SCRIPTS / 'amazon-listing' / 'scripts' / 'bh_upload_flatfile.py'
    ).read_text(encoding='utf-8')
    assert '_intended_marketplace' in src, 'intent is never derived'
    assert 'SC_MARKETPLACE' in src, 'no way to state the intent outright'
    # All three must be compared together, before anything is staged.
    check = src.index('_seen = {')
    assert src.index('MARKETPLACE MISMATCH') > check
    assert check < src.index('DOM.setFileInputFiles')
    for part in (
        "'the file is stamped for'",
        "'this session is on'",
    ):
        assert part in src, f'{part} missing from the comparison'


def test_upload_helper_reads_submit_state_structurally():
    """Readiness = the Submit button enabling, not an English string."""
    src = (
        _SCRIPTS / 'amazon-listing' / 'scripts' / 'bh_upload_flatfile.py'
    ).read_text(encoding='utf-8')
    assert 'automatically detected' not in src, (
        'readiness is back on an English-only page string'
    )
    assert "hasAttribute('disabled')" in src


def test_upload_helper_names_amazons_bad_json_alert_as_a_session_problem():
    """Amazon's BAD_JSON alert is not a slow page or a bad file.

    Observed live: Submit never enabled, the alert read BAD_JSON_0, the
    helper advised a longer wait, and the next load went to sign-in.
    The alert has to send the agent to sign in, not to edit the file.
    """
    src = (
        _SCRIPTS / 'amazon-listing' / 'scripts' / 'bh_upload_flatfile.py'
    ).read_text(encoding='utf-8')
    branch = src.index("'BAD_JSON' in a")
    assert branch < src.index('file staged but Submit never enabled')
    assert 'bh_signin.py' in src[branch : branch + 400]


def _marker_dirs_fn(path, marker_dir):
    """Exec just `_marker_dirs` out of a helper's source."""
    src = path.read_text(encoding='utf-8')
    start = src.index('def _marker_dirs():')
    end = src.index('\n\n\n', start)
    ns = {'os': os, 'MARKER_DIR': marker_dir}
    exec(src[start:end], ns)  # noqa: S102 - our own source, under test
    return ns['_marker_dirs']


def _marker_writers():
    """The helpers that write a gate marker (name is a glob-able path).

    Derived from the scripts, not from a list: ``bh_download_template``
    stopped writing one when arming the upload check moved onto the upload
    itself, and a pinned list would have kept testing a file with no
    markers left in it.
    """
    scripts = _SCRIPTS / 'amazon-listing' / 'scripts'
    return [
        p.name
        for p in sorted(scripts.glob('bh_*.py'))
        if 'def _marker_dirs():' in p.read_text(encoding='utf-8')
    ]


@pytest.mark.parametrize('name', _marker_writers())
def test_gate_markers_always_reach_the_task_workspace(
    name, tmp_path, monkeypatch
):
    """A caller-supplied MARKER_DIR must not be able to blind the gate.

    Observed live: an agent passed its scratch dir as MARKER_DIR, all
    seven upload markers of a run landed in /tmp, the completion gate's
    "every uploaded batch is verdicted" check saw none of them, and the
    accepted-spec library never filed a spec. The workspace is derived
    the way the app derives it, and always written.
    """
    home = tmp_path / 'home'
    ws = home / 'tasks' / 'abc12345-0000-0000-0000-000000000000'
    ws.mkdir(parents=True)
    scratch = tmp_path / 'scratch'
    scratch.mkdir()
    monkeypatch.setenv('VIBE_HOME', str(home))
    monkeypatch.setenv('VIBE_TASK_ID', ws.name)
    path = _SCRIPTS / 'amazon-listing' / 'scripts' / name
    dirs = _marker_dirs_fn(path, str(scratch))()
    assert dirs[0] == str(ws), 'task workspace is not written first'
    assert str(scratch) in dirs  # MARKER_DIR is still honoured
    # And the write sites actually use it, not MARKER_DIR directly.
    src = path.read_text(encoding='utf-8')
    assert 'for d in' in src and '_marker_dirs()' in src
    assert "os.path.join(MARKER_DIR, 'UPLOAD" not in src
    assert "os.path.join(MARKER_DIR, f'UPLOAD" not in src


def test_marker_dirs_does_not_duplicate_the_workspace(tmp_path, monkeypatch):
    home = tmp_path / 'home'
    ws = home / 'tasks' / 'abc12345-0000-0000-0000-000000000000'
    ws.mkdir(parents=True)
    monkeypatch.setenv('VIBE_HOME', str(home))
    monkeypatch.setenv('VIBE_TASK_ID', ws.name)
    path = _SCRIPTS / 'amazon-listing' / 'scripts' / 'bh_upload_flatfile.py'
    assert _marker_dirs_fn(path, str(ws))() == [str(ws)]


def test_fetched_row_is_the_batch_own_row():
    """The status text is read from the batch's own table row.

    A fixed window of cells around the batch id spilled into the next
    row, and an agent read another batch's filename as its own upload.
    """
    src = (
        _SCRIPTS / 'amazon-listing' / 'scripts' / 'bh_fetch_report.py'
    ).read_text(encoding='utf-8')
    first = src.index('row = js(')
    own_row = src.index('/ROW|TR/.test(r.tagName', first)
    window = src.index('seq.slice(', first)
    assert own_row < window, 'the neighbour-spilling window runs first'
    # A queued row's Cancel buttons are controls, not its status.
    assert 'function ctl(c,r)' in src and '!ctl(c,r)' in src


def test_fetched_report_is_tagged_with_its_batch():
    """The one moment a report is provably batch N's is when it downloads."""
    src = (
        _SCRIPTS / 'amazon-listing' / 'scripts' / 'bh_fetch_report.py'
    ).read_text(encoding='utf-8')
    assert '__batch{BATCH}' in src, 'report is not tagged with its batch'
    assert 'shutil.copy2(report, tagged)' in src
    up = (
        _SCRIPTS / 'amazon-listing' / 'scripts' / 'bh_upload_flatfile.py'
    ).read_text(encoding='utf-8')
    assert "'uploaded_at': time.time()" in up, 'marker has no upload time'


def _listing_status_src():
    return (
        _SCRIPTS / 'amazon-listing' / 'scripts' / 'bh_listing_status.py'
    ).read_text(encoding='utf-8')


def test_listing_status_proves_the_marketplace_before_reporting_rows():
    """A `.ae` URL renders SA's inventory under an SA session.

    So no row may be reported until the page's `ue_mid` equals the
    marketplace the caller meant -- and an unreadable `ue_mid` refuses
    too, exactly like the upload helper.
    """
    src = _listing_status_src()
    assert 'window.ue_mid' in src
    assert 'MARKETPLACE MISMATCH' in src
    assert 'if not live:' in src, 'no refusal when ue_mid is unreadable'
    report = src.index("out['rows'] = ")
    assert src.index('MARKETPLACE MISMATCH') < report
    assert src.index('if not live:') < report


def test_listing_status_stops_on_a_signed_out_session():
    """A lapsed session must end with a RESULT, not the wrapper's alarm.

    Observed live: every search redirected to the sign-in page, each read
    as zero rows, and the per-SKU retries ran past 120s with no output, so
    the agent abandoned the helper and hand-drove the inventory grid.
    """
    src = _listing_status_src()
    check = src.index("'/ap/signin' in href")
    assert "'/ap/mfa' in href" in src
    # Checked right after each load, before any polling for rows.
    assert src.index('wait_for_load()') < check < src.index('_ROWS_JS) or')


@pytest.mark.parametrize(
    'name', ['bh_fetch_report.py', 'bh_upload_flatfile.py']
)
def test_helpers_name_a_signed_out_session(name):
    """A sign-in page is not "batch not found" or a marketplace problem.

    The sign-in page sets ue_mid, so a lapsed session read as the right
    marketplace with the batch missing, and the agent was told to switch
    the account switcher.
    """
    src = (_SCRIPTS / 'amazon-listing' / 'scripts' / name).read_text(
        encoding='utf-8'
    )
    check = src.index("'/ap/signin' in _href")
    assert "'/ap/mfa' in _href" in src
    assert src.index("out['marketplace'] = js(") < check
    for later in ('row = js(', 'MARKETPLACE MISMATCH'):
        if later in src:
            assert check < src.index(later)


def test_listing_status_reads_the_page_by_structure():
    """Rows are the page's own `data-sku` containers, never page text."""
    src = _listing_status_src()
    assert "querySelectorAll('[data-sku]')" in src
    # The dead surface is named only to say why it is not used.
    navigations = re.findall(r'new_tab\(\s*f?[\'"]([^\'"]*)', src)
    assert navigations and not any('skucentral' in n for n in navigations)


def test_listing_skill_verifies_through_the_helper():
    """The skill's verify_by is what verification follows -- it must name
    the helper, not the skucentral page that renders empty (19 calls in
    one live run went to it)."""
    skill = (_SCRIPTS / 'amazon-listing' / 'SKILL.md').read_text(
        encoding='utf-8'
    )
    verify = skill[skill.index('verify_by:') : skill.index('\n---', 1)]
    assert 'bh_listing_status.py' in verify
    assert 'Open Manage Inventory ON THE TARGET MARKETPLACE' not in verify
    manifest = (_SCRIPTS / 'MANIFEST.txt').read_text(encoding='utf-8')
    assert 'amazon-listing/scripts/bh_listing_status.py' in manifest


def test_relist_reads_current_asins_through_the_helper():
    """Discovery, not just verification: a relist agent that had to learn
    a family's SKU -> ASIN by hand thrashed on the collapsed parent row
    and then used ASINs remembered from an earlier task."""
    skill = (_SCRIPTS / 'amazon-listing' / 'SKILL.md').read_text(
        encoding='utf-8'
    )
    step = skill[skill.index('1. **Get the source ASINs') :]
    step = step[: step.index('\n2. ')]
    assert 'bh_listing_status.py' in step
    assert 'TARGET' in step, 'the target side must be read before planning'


def _inline_dict(path, name):
    """A module-level dict literal out of a stdin-fed helper's source."""
    import ast  # noqa: PLC0415 - only this check parses sources

    tree = ast.parse(path.read_text(encoding='utf-8'))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            getattr(t, 'id', None) == name for t in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError(f'{path.name} has no {name} table')


@pytest.mark.parametrize(
    'name', ['bh_upload_flatfile.py', 'bh_listing_status.py']
)
def test_helper_marketplace_tables_match_the_canonical_map(name):
    """The helpers cannot import marketplace_ids, so each carries a copy.

    A shorter copy in the status helper refused every marketplace it left
    out (.com.br, .nl, .se, .pl, .com.be, .com.tr, .ie) before reading a
    single row. Every country the canonical map knows must resolve, via
    the helper's own two tables, to the canonical id.
    """
    import importlib.util  # noqa: PLC0415

    spec = importlib.util.spec_from_file_location(
        'marketplace_ids',
        _SCRIPTS / 'amazon-listing' / 'scripts' / 'marketplace_ids.py',
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    path = _SCRIPTS / 'amazon-listing' / 'scripts' / name
    hosts = _inline_dict(path, '_HOST_MARKETPLACES')
    countries = _inline_dict(path, '_COUNTRY_HOSTS')
    for cc, mkt in mod.MARKETPLACE_IDS.items():
        assert cc in countries, f'{name}: no host for {cc}'
        assert hosts[countries[cc]] == mkt, f'{name}: {cc} resolves wrong'
    assert set(hosts.values()) == set(mod.MARKETPLACE_IDS.values())


def test_verify_by_names_a_path_that_exists_in_a_task_workspace():
    """verify_by is followed from the task workspace, where the skill is
    under .claude/skills/ -- a bare `scripts/…` path fails before the
    helper runs."""
    skill = (_SCRIPTS / 'amazon-listing' / 'SKILL.md').read_text(
        encoding='utf-8'
    )
    verify = skill[skill.index('verify_by:') : skill.index('\n---', 1)]
    rel = '.claude/skills/amazon-listing/scripts/bh_listing_status.py'
    assert rel in verify
    assert (_SCRIPTS / rel.split('.claude/skills/', 1)[1]).is_file()


def test_skill_sequences_a_fresh_mint_across_two_marketplaces():
    """'New ASINs' + 'same children on both sites' read as a conflict to
    one agent, which re-pinned the family's OLD ASINs. The skill must
    spell the sequence: mint on one, read what it minted, pin the other."""
    skill = (_SCRIPTS / 'amazon-listing' / 'SKILL.md').read_text(
        encoding='utf-8'
    )
    sec = skill[skill.index('is not a\ncontradiction') :]
    sec = sec[: sec.index('Make the match **proactively**')]
    for needle in ('mint_new_asin', 'bh_listing_status.py', 'Never\nmint'):
        assert needle in sec, needle


def _signin_src():
    return (
        _SCRIPTS / 'browser-harness' / 'scripts' / 'bh_signin.py'
    ).read_text(encoding='utf-8')


def test_signin_helper_never_types_a_credential():
    """It only presses what Ziniao filled -- no value is ever written."""
    src = _signin_src()
    assert '.value=' not in src.replace(' ', '')
    assert 'type_text' not in src and 'insertText' not in src


def test_signin_helper_finishes_inside_the_wrapper_alarm():
    """The wrapper kills a call at 120s; the loop must answer before it."""
    src = _signin_src()
    budget = int(re.search(r"'SIGNIN_BUDGET', '(\d+)'", src).group(1))
    assert budget + 15 < 120
    assert "RESULT '" in src


def test_signin_helper_stops_on_a_broken_env_and_on_a_passkey():
    """Both are documented hand-offs (SKILL.md §2), never guessed."""
    src = _signin_src()
    assert 'navigator.webdriver===true' in src and "'broken_env'" in src
    assert "'passkey'" in src
    skill = (_SCRIPTS / 'amazon-shared' / 'SKILL.md').read_text(
        encoding='utf-8'
    )
    assert 'browser-harness § Signing in' in skill
    assert '`broken_env`' in skill


def test_fetch_report_tells_pending_from_finished_by_the_count_cell():
    """A queued batch is pending, not a reason to doubt the helper.

    The old reason text told the agent a byte-identical row might be a
    stale render, so every honest "still queued" sent it to the status
    page by hand. A finished batch -- failed included -- shows x/y.
    """
    src = (
        _SCRIPTS / 'amazon-listing' / 'scripts' / 'bh_fetch_report.py'
    ).read_text(encoding='utf-8')
    start = src.index("out['pending'] = not any(")
    expr = src[
        start + len("out['pending'] = ") : src.index('\n        )', start) + 10
    ]
    pending = lambda row: eval(expr, {'re': re, 'row': row})  # noqa: E731, S307
    assert pending('f.txt | sheet | 1 | N/A | queued')
    assert pending(
        'f.txt | 2026/10/19 | 1 | N/A | queued'
    )  # a date is no count
    assert not pending('f.txt | sheet | 1 | 5/5 | done')
    assert not pending('f.txt | sheet | 1 | 0 / 4 | failed')
    assert 'stale render' not in src


def _switch_src():
    return (
        _SCRIPTS / 'amazon-shared' / 'scripts' / 'bh_switch_marketplace.py'
    ).read_text(encoding='utf-8')


def test_switch_helper_matches_by_structure_not_words():
    """Row by the localized region name, confirm by data-test -- no copy.

    Observed live: an agent driving the switcher by hand never found the
    confirm button (a kat-button) and spent ~45 calls on one switch.
    """
    src = _SEAM.sub('', _switch_src())
    assert 'Intl.DisplayNames' in src
    assert 'kat-button[data-test=confirm-selection]' in src
    assert 'data-test")==="current-account"' in src


def test_switch_helper_verifies_and_refuses_pending_rows():
    src = _switch_src()
    # The answer is the session's ue_mid afterwards, never the click.
    assert "out['ok'] = out['marketplace'] == mid" in src
    assert 'not an active marketplace' in src  # pending row refused
    assert "'/ap/signin' in href" in src


def test_mismatch_answers_name_the_switch_helper():
    for name in (
        'bh_listing_status.py',
        'bh_fetch_report.py',
        'bh_upload_flatfile.py',
    ):
        src = (_SCRIPTS / 'amazon-listing' / 'scripts' / name).read_text(
            encoding='utf-8'
        )
        assert 'bh_switch_marketplace.py' in src, name


def test_downloaded_template_is_named_for_its_marketplace():
    """An AE template must not overwrite the SA one beside it.

    Amazon names the file after the product type alone (e.g. KETTLE.xlsm);
    observed live, an AE download replaced the SA template the agent was
    about to fill.
    """
    src = (
        _SCRIPTS / 'amazon-listing' / 'scripts' / 'bh_download_template.py'
    ).read_text(encoding='utf-8')
    tag = src.index("tagged = f'{stem}__{mkt")
    assert src.index('os.replace(template, tagged)') > tag
    # Renamed before the result and the upload marker name the file.
    assert tag < src.index("out['template'] = template")


def test_switch_helper_reads_the_session_off_an_ordinary_page():
    """On the switcher page ue_mid follows the URL host, not the session.

    Read from there, the helper said "already on AE" for a session still
    on SA and reported a switch it never made -- observed live.

    The read must also happen on the TARGET marketplace's own domain,
    never on whatever SC_HOST the caller passed: the marketplace
    context is per-domain (live 2026-11-11 -- `.sa` served AE while
    `.ae` served SA), so verifying on the source host can never see a
    switch it did make. That is the bug whose ok:false this helper was
    famous for.
    """
    src = _switch_src()
    reader = src.index('def _session_marketplace(')
    assert "_goto(base + '/home')" in src[reader : reader + 900]
    # base is the target-derived origin, not the raw caller host.
    assert src.index('base = target_base(host, cc)') < reader
    first_read = src.index("out['marketplace'] = _session_marketplace")
    assert first_read < src.index(
        "_goto(base + '/account-switcher/default/merchantMarketplace')"
    )
    # exactly two ordinary-page reads: before the switcher and the
    # final answer.
    assert src.count("out['marketplace'] = _session_marketplace") == 2


@pytest.mark.parametrize(
    'rel',
    [
        'amazon-listing/scripts/bh_fetch_report.py',
        'amazon-listing/scripts/bh_listing_status.py',
        'amazon-listing/scripts/bh_upload_flatfile.py',
        'amazon-listing/scripts/bh_download_template.py',
        'browser-harness/scripts/bh_signin.py',
        'amazon-shared/scripts/bh_switch_marketplace.py',
    ],
)
def test_helpers_name_a_missing_parameter(rel):
    """A missing env var is a RESULT line, never a KeyError traceback."""
    src = (_SCRIPTS / rel).read_text(encoding='utf-8')
    assert "os.environ['" not in src
    start = src.index('def _env(name):')
    ns = {'os': os, 'json': __import__('json')}
    exec(src[start : src.index('\n\n\n', start)], ns)  # noqa: S102
    with pytest.raises(SystemExit):
        ns['_env']('VIBE_TEST_SURELY_UNSET')


# ── F1: the generator's product-type search ────────────────────────
#
# Live failure this pins: an agent asked to inspect a category's template
# ran bh_download_template with PRODUCT_TYPE="phone case", got
# `no product-type result for 'phone case'`, and had to find the category
# by hand — which the page did offer. Reading the run and reproducing it
# on a live store showed the helper had clicked a rect it could not hit
# (the modal's keyword input measured x 1959..2526 with the viewport at
# 1920; a hidden duplicate of the same placeholder measured 0x0 at the
# origin), so the typed keyword never reached any input — and the reason
# blamed the CATEGORY for the helper's own miss.

_TEMPLATE_HELPER = (
    _SCRIPTS / 'amazon-listing' / 'scripts' / 'bh_download_template.py'
)

# Scrubbed capture of the generator's own result list (AE marketplace,
# Chinese console). Each row carries its ZH name, its browse-node count
# and the EN product-type name, plus the Select control's rect. Product
# type names and marketplace codes are Amazon platform vocabulary; no
# store, account, or file path from the live run is kept here.
_SEARCH_ROWS = [
    {
        'labels': ['手机壳', '分类节点 (1/9)', 'Mobile Phone Basic Cases'],
        'btn': {
            'x': 2136,
            'y': 614,
            'l': 2072,
            'tp': 598,
            'rt': 2200,
            'bt': 630,
            'w': 128,
            'h': 32,
        },
    },
    {
        'labels': ['手机配件', 'Mobile Phone Accessories'],
        'btn': {
            'x': 2136,
            'y': 700,
            'l': 2072,
            'tp': 684,
            'rt': 2200,
            'bt': 716,
            'w': 128,
            'h': 32,
        },
    },
]

_VP_1920 = {'w': 1920, 'h': 839}
_VP_2560 = {'w': 2560, 'h': 1600}
# Measured live at viewport 1920: entirely past the right edge.
_OFF_RIGHT = {
    'x': 2243,
    'y': 543,
    'l': 1959,
    'tp': 528,
    'rt': 2526,
    'bt': 557,
    'w': 567,
    'h': 29,
}
# Measured live: the header search box, a hidden duplicate of the same
# placeholder family — the finder matched it and clicked (0,0).
_ZERO_SIZE = {'x': 0, 'y': 0, 'l': 0, 'tp': 0, 'rt': 0, 'bt': 0, 'w': 0, 'h': 0}


def _pure_ns():
    """Exec the helper's PURE block (reachability + matching) standalone.

    These scripts are fed to browser-use on stdin and touch browser
    globals at import, so what is testable is lifted out by anchor — the
    same way `_disabled_rows_fn` above does it.
    """
    src = _TEMPLATE_HELPER.read_text(encoding='utf-8')
    start = src.index('_WORD = re.compile(')
    end = src.index('_WALK = (')
    assert start < end, 'the PURE block moved — update these anchors'
    ns = {'re': re}
    exec(src[start:end], ns)  # noqa: S102 - our own source, under test
    return ns


class TestClickMustBeAbleToLand:
    def test_a_rect_past_the_viewport_is_not_clickable(self):
        assert _pure_ns()['reachable'](_OFF_RIGHT, _VP_1920) is False

    def test_a_zero_size_rect_is_not_clickable(self):
        # The old finder accepted anything with a truthy width and matched
        # this one first: the click went to (0,0), the text to nowhere.
        assert _pure_ns()['reachable'](_ZERO_SIZE, _VP_1920) is False

    def test_the_same_control_is_clickable_in_a_wider_viewport(self):
        inside = dict(_OFF_RIGHT, l=1490, rt=2057, x=1773)
        assert _pure_ns()['reachable'](inside, _VP_2560) is True

    def test_the_label_field_is_never_a_coordinate(self):
        """`t` is the element's TEXT; `tp` is its top edge.

        A first version of `reachable` read `t` as "top", so every box
        that carried a label raised while comparing '下载商品电子表格' with
        0 — caught by the live run, which is the point of running helpers
        for real instead of only reading them.
        """
        ns = _pure_ns()
        labelled = {
            't': '下载商品电子表格',
            'x': 700,
            'y': 360,
            'w': 140,
            'h': 34,
        }
        assert ns['reachable'](labelled, _VP_1920) is True
        far_right = {
            't': '下载商品电子表格',
            'x': 3000,
            'y': 360,
            'w': 140,
            'h': 34,
        }
        assert ns['reachable'](far_right, _VP_1920) is False

    def test_only_one_place_in_the_script_clicks(self):
        """Every interaction goes through the verified clicker.

        A second `click_at_xy` would be a click nobody checked could
        land — the exact shape of the F1 bug.
        """
        src = _TEMPLATE_HELPER.read_text(encoding='utf-8')
        assert src.count('click_at_xy(') == 1, (
            'a raw coordinate click reappeared; route it through '
            '_click_box, which refuses what is not inside the viewport'
        )


class TestThePagesOwnRowsDecide:
    def test_plain_language_query_meets_the_english_label(self):
        """'phone case' resolves on the page's own list.

        The console renders Chinese, yet the row still carries the English
        product type — matching against the row's labels reaches it, while
        an exact match on an internal name (`cellular_phone_case`) never
        would.
        """
        ns = _pure_ns()
        row, cands = ns['pick_row']('phone case', _SEARCH_ROWS)
        assert row is _SEARCH_ROWS[0]
        assert 'Mobile Phone Basic Cases' in row['labels']
        assert len(cands) == 2

    def test_query_in_the_console_language_matches_too(self):
        ns = _pure_ns()
        row, _c = ns['pick_row']('手机壳', _SEARCH_ROWS)
        assert row is _SEARCH_ROWS[0]

    def test_a_single_word_query_reaches_a_compound_name(self):
        ns = _pure_ns()
        assert ns['row_score']('cases', ['Mobile Phone Basic Cases']) > 0

    def test_no_match_names_the_candidates_and_picks_nothing(self):
        """The old code clicked the TOPMOST Select whatever it was.

        Silently listing the wrong category is worse than failing: the
        upload that follows is stamped for a product type nobody asked
        for.
        """
        ns = _pure_ns()
        row, cands = ns['pick_row']('yoga mat', _SEARCH_ROWS)
        assert row is None
        assert any('Mobile Phone Basic Cases' in c for c in cands)

    def test_equal_scores_keep_the_earlier_row(self):
        rows = [
            {
                'labels': ['Phone Case Cover'],
                'btn': {'x': 1, 'y': 1, 'w': 10, 'h': 10},
            },
            {
                'labels': ['Phone Case Basic'],
                'btn': {'x': 1, 'y': 2, 'w': 10, 'h': 10},
            },
        ]
        ns = _pure_ns()
        row, _c = ns['pick_row']('phone case', rows)
        assert row is rows[0]

    def test_an_empty_result_list_is_not_a_mismatch(self):
        ns = _pure_ns()
        row, cands = ns['pick_row']('phone case', [])
        assert row is None and cands == []


def test_the_false_verdict_about_the_category_is_gone():
    """A miss is reported as the miss it is.

    `no product-type result for X` was drawn from a click that never
    landed. The flow now reads the keyword back out of the box before it
    says anything about the category, and reports the measurements when
    the control is unreachable.
    """
    src = _TEMPLATE_HELPER.read_text(encoding='utf-8')
    # The narrative may quote the old verdict; the code may not raise it.
    assert "_fail(f'no product-type" not in src
    assert "'no product-type result for'" not in src
    assert 'never reachable' in src
    assert 'never reached the search box' in src
    # Proof the text landed, not that a key was sent.
    assert '_norm(PTYPE) not in _norm(landed)' in src
    assert "'landed'" in src and "'boxes'" in src


class TestWideControlsStillGetClicked:
    """The strict rule must not refuse a click the old code got right.

    A control wider than the window — its centre on-screen, its right edge
    not — is the ordinary case on these modals. Refusing it would trade
    F1's false verdict for a new failure, so the gate is graded: whole box
    inside, else centre inside, else no click.
    """

    @pytest.mark.parametrize(
        ('box', 'want'),
        [
            ({'x': 900, 'y': 400, 'w': 100, 'h': 30}, 'full'),
            # right edge 2526 of a 1920 viewport, centre 2243 — off-screen.
            (
                {'x': 2243, 'y': 543, 'l': 1959, 'rt': 2526, 'w': 567, 'h': 29},
                None,
            ),
            # a whole box inside a 1920-wide viewport.
            (
                {'x': 1576, 'y': 543, 'l': 1300, 'rt': 1852, 'w': 552, 'h': 29},
                'full',
            ),
            (
                {'x': 1900, 'y': 543, 'l': 1600, 'rt': 2200, 'w': 600, 'h': 29},
                'centre',
            ),
            ({'x': 0, 'y': 0, 'w': 0, 'h': 0}, None),
        ],
    )
    def test_tiers(self, box, want):
        ns = _pure_ns()
        assert ns['click_tier'](box, _VP_1920) == want

    def test_reachable_is_the_strict_tier(self):
        ns = _pure_ns()
        wide = {'x': 1900, 'y': 543, 'l': 1600, 'rt': 2200, 'w': 600, 'h': 29}
        assert ns['click_tier'](wide, _VP_1920) == 'centre'
        assert ns['reachable'](wide, _VP_1920) is False

    def test_the_generate_button_is_read_structurally(self):
        """The page's own disabled state proves the selection landed.

        Amazon keeps Generate Spreadsheet disabled until a product type is
        chosen, so that — not "a click was sent" — is the evidence the
        row was selected, and it is the same structural readiness the
        upload helper already relies on.
        """
        src = _TEMPLATE_HELPER.read_text(encoding='utf-8')
        assert 'def _generate_state' in src
        assert 'aria-disabled' in src and 'hasAttribute("disabled")' in src
        assert "out['selected'] = chosen" in src


class TestWrapperBudget:
    """A run the wrapper kills mid-call reports NOTHING.

    `browser-use` is alarm-wrapped by the store wrapper (BU_TIMEOUT, 120 s
    observed live: `Alarm clock: 14` and no RESULT line), so the agent is
    left with `[wrapper] browser-use timed out` — precisely the blind
    failure this file exists to end. The F1 viewport sweep hit it: it
    spent the budget trying widths and never reached the search box.
    """

    LIMIT, RESERVE, MARGIN = 120.0, 8.0, 8.0

    def _over(self, spent, wait):
        ns = _pure_ns()
        return ns['over_budget'](
            spent, wait, self.LIMIT, self.RESERVE, self.MARGIN
        )

    def test_the_first_load_is_allowed(self):
        assert self._over(0, 11) is False

    def test_a_wait_that_cannot_finish_is_refused(self):
        assert self._over(112, 6) is True
        # Refused EARLY, not after the time is already gone.
        assert self._over(100, 12) is True

    def test_the_planned_waits_fit_one_call(self):
        """Every wait the script can take, in one pass, inside the call.

        The F1 version's bug was structural, not a long sleep: two urls ×
        four widths × fit rounds re-navigated and re-measured until the
        alarm fired. So the pin is the SHAPE — one navigation per url, one
        measured grow — plus the sum of the waits it can still spend.
        """
        src = _TEMPLATE_HELPER.read_text(encoding='utf-8')
        assert 'for url in (_WIZARD_URL, _ENTRY_URL)' in src
        assert 'def _measure(' in src
        assert '_fit_viewport' not in src, 'the width sweep is back'
        assert '_WIDTHS' not in src, 'the width sweep is back'
        waits = [float(x) for x in re.findall(r'_wait\(([\d.]+),', src)]
        assert len(waits) >= 5, waits
        # +11: the second url's navigation, same call site.
        assert sum(waits) + 11 + 20 <= self.LIMIT - self.RESERVE - self.MARGIN

    def test_margin_covers_the_wrapper_clock_starting_early(self):
        """The alarm starts before python runs; margin 0 is the bug again."""
        src = _TEMPLATE_HELPER.read_text(encoding='utf-8')
        assert 'RESERVE, MARGIN = 8.0, 8.0' in src
        assert 'over_budget(spent, seconds, _BUDGET, RESERVE, MARGIN)' in src
        # The last step is bounded by the deadline, not by blind retries.
        assert '_stop = _T0 + _BUDGET - MARGIN' in src


def test_an_unreachable_control_reports_the_pages_own_state():
    """The failure names the page fact, not just "couldn't click".

    Measured live on the AE store: clicking the generator's entry control
    at x=2371 with the viewport at 1920 does NOTHING (verified with an
    deliberately ungated click — the wizard stayed closed), the window is
    maximized at 1920 CSS px on a dpr-2 display, and the document is 1905
    wide, so the control is clipped rather than scrollable. "unreachable"
    without that is another dead end, so the RESULT carries the drawer's
    computed style and the controls that ARE on screen.
    """
    src = _TEMPLATE_HELPER.read_text(encoding='utf-8')
    assert 'def _drawer_state' in src
    assert "out['drawer']" in src
    assert 'getComputedStyle' in src
    assert 'visibility:hidden' in src, 'the reason must state the page fact'


def _ca_export_src():
    return (
        _SCRIPTS / 'amazon-reports' / 'scripts' / 'bh_ca_export.py'
    ).read_text(encoding='utf-8')


def test_ca_export_foregrounds_the_tab_before_reading():
    """A background tab renders Custom Analytics tiles but never asks for
    their data: measured live, a tab with visibilityState 'hidden' sat on
    grey placeholders with no metricdata request until bringToFront."""
    src = _ca_export_src()
    assert src.index("cdp('Page.bringToFront')") < src.index('goto_url(url)')


def test_ca_export_presses_both_applies_and_checks_the_range():
    """The range dialog's Apply alone relabels the tile and leaves the data
    on the old period -- an export taken then holds the wrong range."""
    src = _ca_export_src()
    block = src[src.index('if START:') : src.index('# 4. Export')]
    assert block.count('_APPLY') == 2, 'dialog Apply, then popover Apply'
    assert "want = f'{START} — {END}'" in block
    assert "_finish('range'" in block


def test_ca_export_clears_a_leave_page_dialog():
    """A filter left on the page makes the next navigation stop on a
    leave-page dialog (goto_url times out); accepting it lets the blocked
    navigation carry on, and an immediate second goto_url collides with
    it -- seen live, so the helper waits before navigating again."""
    src = _ca_export_src()
    nav = src[
        src.index('try:\n    goto_url(url)') : src.index('wait_for_load()')
    ]
    assert "cdp('Page.handleJavaScriptDialog', accept=True)" in nav
    assert nav.index('handleJavaScriptDialog') < nav.index('time.sleep(')


def test_ca_export_names_a_signed_out_session_first():
    src = _ca_export_src()
    check = src.index("'/ap/signin' in _href")
    assert "'/ap/mfa' in _href" in src
    assert check < src.index("out['marketplace'] = js(")
    assert check < src.index('st = _state()')


def test_ca_export_finishes_inside_the_wrapper_alarm():
    src = _ca_export_src()
    budget = int(re.search(r"'CA_BUDGET', '(\d+)'", src).group(1))
    assert budget + 15 < 120
    assert "RESULT '" in src


def test_ca_export_is_documented_where_the_agent_reads():
    ref = (
        _SCRIPTS / 'amazon-reports' / 'references' / 'custom-analytics.md'
    ).read_text(encoding='utf-8')
    assert 'amazon-reports/scripts/bh_ca_export.py' in ref
    skill = (_SCRIPTS / 'amazon-reports' / 'SKILL.md').read_text(
        encoding='utf-8'
    )
    assert 'references/custom-analytics.md' in skill
