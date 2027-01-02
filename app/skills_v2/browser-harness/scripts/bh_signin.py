# ruff: noqa: F821 — browser-harness globals (new_tab, js, wait_for_load, ...)
"""Sign in with what the store's browser fills in, on any platform's page.

An anti-detect browser fills the saved account, password and 2FA code but
never submits, and offers a hosted passkey in a popup of its own. This does
the step the page shows, once: it submits a field when the browser has
filled it, and presses the popup's own button. Run it through the wrapper:

  LOGIN_URL=https://seller.example.com/home browser-use < \
      .claude/skills/browser-harness/scripts/bh_signin.py

Give LOGIN_URL the page you need after signing in; it redirects to the
sign-in page when the session is gone.

Prints exactly one ``RESULT {json}`` line:
  ok          -- true once no sign-in step is left on the page
  steps, url  -- what was submitted, in order, and where it stopped
  panel       -- what the store browser drew on the page, when no button in it
                 was known (see SIGNIN_BUTTON)
  needs       -- when not ok: 'not_filled' (the browser left a field empty),
                 'picture_code' (only a picture's characters are missing),
                 'rejected' (a submitted value came back), 'passkey' (none was
                 offered, or it did not sign in), 'unknown' (a step this does
                 not recognise), 'stuck' (a submit did not move the page),
                 'broken_env' (navigator.webdriver is true)
  field, text -- the step it stopped at, and the start of the page's text
  screenshot  -- the page; null when nothing is drawn (a locked screen)
  reason      -- what to do next

It never types a value and never guesses a code. A password or a passkey
is used at most once; a refused code is followed by the next one, once.
"""

import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import threading
import time
from urllib.parse import quote


def _env(name):
    """A required parameter, or one RESULT line saying how to pass it."""
    value = os.environ.get(name, '').strip()
    if not value:
        reason = f'{name} is not set -- write {name}=value browser-use < script'
        print('RESULT ' + json.dumps({'ok': False, 'reason': reason}))
        raise SystemExit(0)
    return value


URL = _env('LOGIN_URL')
# The wrapper kills a call at 120s; leave room for the RESULT line.
_DEADLINE = time.time() + int(os.environ.get('SIGNIN_BUDGET', '95'))
# What was begun before the deadline is waited for until here.
_END = _DEADLINE + 13


def _until(seconds):
    return min(time.time() + seconds, _END)


def _loaded():
    wait_for_load(max(0.5, _until(15) - time.time()))


# Seconds. A value with no known length is complete once it stops changing for
# this long: a covered window fills a code about one digit a second.
_STABLE_S = 1.5
_ODD_CODE_STABLE_S = 3.0  # the same for a code that is not six digits
_FILL_S = 20.0  # the browser starts filling a field
_MOVE_S = 15.0  # a submit moves the page
_PASSKEY_AFTER_S = 6.0  # an unfilled password, then the page's passkey
_POPUP_S = 8.0  # the browser shows its passkey popup
_NEXT_CODE_S = 35.0  # a refused code is replaced (they change every 30)
_NO_OP_S = 4.0  # no reaction and nothing sent: press the button
_SETTLED_S = 4.0  # an empty page has no sign-in step

# Buttons store browsers draw, in the vendors' own words, so Chinese whatever
# language the page is in. Hosted passkey: "使用该Passkey登录" (Ziniao, Zhanfu,
# Wenmai). Feikua asks in a window of its own, see _press_outside.
_USE_PASSKEY = re.compile(r'^使用.{1,8}Passkey\s*登录$', re.I)
# The same on a page that asks for the account first (Wenmai).
_USE_ACCOUNT = re.compile(r'^填入账号并继续$')
# A new code after the old one expired (Feikua, Zhanfu, Wenmai).
_NEW_CODE = re.compile(r'^重新获取验证码$')
# A button worded differently is named here, by whoever read it in `panel`.
_NAMED = os.environ.get('SIGNIN_BUTTON', '').strip()
_used_named = []

# What the user can do; whoever asks them offers these.
_WAYS = (
    'Ask the user once. Ways on: sign in by hand in the store browser window '
    '(it lasts for later tasks), save what is missing in the browser if it '
    'can keep it, or another way your instructions name for this browser.'
)
_READ_PANEL = (
    '`panel` is what the store browser drew on this page. If a button there '
    '{does}, run this script again with SIGNIN_BUTTON set to its exact text, '
    'and note it for this browser once it worked. Otherwise: '
)

out = {'ok': False, 'steps': [], 'url': None}

# Finds the current sign-in step by the page's structure, never by its
# language. `f` holds the elements; nothing here writes to the page.
_FIND_JS = r"""
var all=(q,r)=>[...(r||document).querySelectorAll(q)];
var vis=e=>{var r=e.getBoundingClientRect();return r.width>1&&r.height>1
  &&getComputedStyle(e).visibility!=='hidden'&&!e.disabled;};
var words=e=>[e.name,e.id,e.autocomplete].join(' ').toLowerCase();
var label=e=>[e.placeholder,e.ariaLabel].join(' ').toLowerCase();
var text=all('input').filter(e=>vis(e)
  &&['text','tel','email','number','password'].includes(e.type));
var pw=text.filter(e=>{var apiToken=words(e);
  return e.type==='password'&&!/one-time-code|otp/.test(apiToken);});
var rest=text.filter(e=>!pw.includes(e));
var boxes=rest.filter(e=>e.maxLength===1);
var isCode=e=>{var apiToken=words(e);
  return !/post|zip|promo|coupon|country|area|captcha/.test(apiToken)
  &&(/one-time-code|otp|mfa|2fa|totp|verif|passcode/.test(apiToken)
    ||/verification code|one-time|验证码|动态码|رمز التحقق/.test(label(e))
    ||(/code/.test(apiToken)&&e.maxLength>=4&&e.maxLength<=8));};
var code=boxes.length>=4&&boxes.length<=8?boxes:rest.filter(isCode).slice(0,1);
var user=rest.filter(e=>{var apiToken=words(e);return !code.includes(e)&&(
  e.type==='email'||/user|email|account|login|phone|mobile/.test(apiToken));
}).slice(0,1);
// A website may draw its sign-in form in a frame, also of another address.
var frames=all('iframe').filter(e=>vis(e)&&e.offsetHeight>99);
var at=[location.host+location.pathname+location.hash,
  ...frames.map(e=>e.src.split('?')[0])].join(' ').toLowerCase();
var loginUrl=new RegExp('(^|[^a-z])(ap|log-?in|sign-?in|logon|sso|passport'
  +'|oauth2?|authorize|authenticate|mfa|2fa|otp|verify|verification|challenge|captcha)([^a-z]|$)').test(at);
var passkey=all(
  'a,button,[role=button],input[type=submit],#auth-signin-via-passkey-btn')
  .filter(e=>vis(e)&&/passkey|通行密钥|密钥登录/i.test(e.id+' '
    +(e.getAttribute('href')||'')+' '+(e.innerText||e.value||'')))
  .slice(0,1);
var f={kind:null,el:null};
if(pw.length===1)f={kind:'password',el:pw[0]};
else if(!pw.length&&code.length)f={kind:'code',el:code[code.length-1]};
else if(!pw.length&&user.length&&loginUrl)f={kind:'account',el:user[0]};
else if(!pw.length&&passkey.length&&loginUrl)f={kind:'passkey',el:passkey[0]};
var value=!f.el||f.kind==='passkey'?''
  :(f.kind==='code'?code:[f.el]).map(e=>e.value).join('');
var button=()=>{
  var ok=b=>vis(b)&&b.type!=='reset';
  var own=f.el.form?all('button:not([type]),[type=submit]',f.el.form)
    .filter(ok):[];
  if(own.length)return own[0];
  var at=f.el.getBoundingClientRect();
  var below=b=>b.getBoundingClientRect().top>=at.bottom-2;
  // Same row, after the field; without a letter it is an icon, such as
  // the one that shows the password.
  var beside=b=>{var r=b.getBoundingClientRect();
    return r.top<at.bottom&&r.bottom>at.top
      &&/\p{L}/u.test(b.innerText||b.value||'')
      &&!!(f.el.compareDocumentPosition(b)&4);};
  var nearest=where=>{
    for(var n=f.el.parentElement,k=0;n&&k<8;n=n.parentElement,k++){
      var near=all('button,input[type=submit],input[type=button],'
        +'[role=button]',n).filter(b=>ok(b)&&where(b));
      if(near.length)return near[0];}
    return null;};
  return nearest(below)||nearest(beside);};
"""

_STATE_JS = (
    _FIND_JS
    + r"""
var auto=e=>{try{return e.matches(':autofill');}catch(x){return false;}};
var max=f.kind!=='code'?0:(code.length>1?code.length:code[0].maxLength);
var open=f.kind==='password'&&code.length>0&&!code[0].value;
var picture=e=>{var r=e.getBoundingClientRect();return vis(e)
  &&r.width>=40&&r.width<=300&&r.height>=16&&r.height<=120;};
var hasLogin=e=>{try{return !!e.contentDocument.querySelector('input[type=password]');}catch(x){return false;}};
return JSON.stringify({url:location.href,ready:document.readyState,
  webdriver:navigator.webdriver===true,login_url:loginUrl,kind:f.kind,
  passwords:pw.length,value:value,max:max,boxes:code.length>1,account:user.length>0,framed:frames.some(hasLogin),
  foreign:frames.filter(e=>!e.contentDocument).length,
  held:!!(f.el&&!f.el.value&&auto(f.el)),extra_code:open,
  account_empty:!!(f.kind==='password'&&user.length&&!user[0].value
    &&!auto(user[0])),
  picture:open&&all('img,canvas,svg',code[0].form).some(picture),
  passkey:passkey.length>0,in_form:!!(f.el&&f.el.form),same:window.__signinMark===1,submitted:window.__signinSubmit===1});
"""
)


def _state():
    try:
        return json.loads(js(_STATE_JS) or '{}')
    except (TypeError, ValueError, RuntimeError):
        return {}  # between two pages


def _screenshot():
    """The page as a PNG path, or None while the browser draws nothing.

    On a locked screen no frame is drawn; a screenshot would wait a minute.
    """
    js(
        'window.__signinFrame=0;requestAnimationFrame(function(){'
        'window.__signinFrame=1;});return 1;'
    )
    time.sleep(1)
    if js('return window.__signinFrame') != 1:
        return None
    return capture_screenshot()


def _finish(needs=None, reason=None, field=None):
    try:
        out['url'] = js('return location.href')
        if needs:
            out['text'] = js(
                'return document.body.innerText.replace(/\\s+/g," ")'
                '.slice(0,400);'
            )
            if time.time() < _END:
                out['screenshot'] = _screenshot()
    except (RuntimeError, TimeoutError):
        pass  # the page is changing; the reason still stands
    said = {'needs': needs, 'field': field, 'reason': reason}
    out.update({key: value for key, value in said.items() if value})
    print('RESULT ' + json.dumps(out, ensure_ascii=False))
    raise SystemExit(0)


def _complete(st, still_s):
    """Whether the browser has finished filling this step."""
    value = st['value'].strip()
    if not value or st['account_empty'] or st['extra_code']:
        return False
    six = re.fullmatch(r'\d{6}', value)
    if st['kind'] == 'code' and 4 <= st['max'] <= 8:
        # A field can allow more than the code has; boxes cannot.
        fits = six and not st['boxes'] and still_s >= _ODD_CODE_STABLE_S
        return len(value) == st['max'] or bool(st['max'] > 6 and fits)
    if st['kind'] == 'code' and not six:
        return still_s >= _ODD_CODE_STABLE_S
    return still_s >= _STABLE_S


def _texts(node, drawn=False):
    """Every text on the page: (text, its element's node id, drawn).

    Reads closed shadow roots too, which page JS cannot. ``drawn`` tells what
    the store browser put there: it is in a shadow root, or beside <body>.
    """
    name = node.get('nodeName')
    if name in ('STYLE', 'SCRIPT', 'HEAD', 'INPUT', 'TEXTAREA'):
        return
    text = ' '.join((node.get('nodeValue') or '').split())
    if node.get('nodeType') == 3 and text:
        yield text, node.get('parentId'), drawn
    for root in node.get('shadowRoots') or []:
        yield from _texts(
            root, drawn or root.get('shadowRootType') != 'user-agent'
        )
    for child in node.get('children') or []:
        beside = name == 'HTML' and child.get('nodeName') != 'BODY'
        yield from _texts(child, drawn or beside)


def _all_texts():
    tree = cdp('DOM.getDocument', depth=-1, pierce=True)
    return list(_texts(tree['root']))


def _see_panel():
    """Keep what the browser drew for the RESULT line."""
    texts = dict.fromkeys(t[:60] for t, _, drawn in _all_texts() if drawn)
    if texts:
        out['panel'] = list(texts)[:20]


def _panel_hint(does):
    return _READ_PANEL.format(does=does) if out.get('panel') else ''


def _move_and_click(x, y):
    """A click with the mouse move before it, also on a page nobody sees.

    With the screen locked Chromium draws no frames and answers a move only
    with the next one. The press takes the move along, so its own answer is
    not waited for.
    """

    def move():
        try:
            cdp('Input.dispatchMouseEvent', type='mouseMoved', x=x, y=y)
        except (TimeoutError, RuntimeError):
            pass  # answered late or never; the click below tells

    mover = threading.Thread(target=move, daemon=True)
    mover.start()
    time.sleep(0.15)
    click_at_xy(x, y)
    mover.join(6)


def _press_own(words):
    """Press a button the store browser drew into the page, if it is there.

    The words known here are the vendors' own and count anywhere, as some
    draw their popup into the page itself. A button named by SIGNIN_BUTTON
    counts only where no website draws.
    """
    texts = _all_texts()
    node = next((n for text, n, _ in texts if words.match(text)), None)
    named = not node and _NAMED and words is not _USE_ACCOUNT
    if named:
        node = next((n for t, n, d in texts if d and t == _NAMED), None)
    if not node:
        return False
    try:
        q = cdp('DOM.getBoxModel', nodeId=node)['model']['content']
    except RuntimeError:
        return False  # not laid out yet
    x, y = (q[0] + q[4]) / 2, (q[1] + q[5]) / 2
    # The whole gesture: a press without the move before it is ignored.
    _move_and_click(x, y)
    if named:
        _used_named.append(_NAMED)
    return True


def _press_account_row():
    """Pick the account in a popup that lists the saved passkeys.

    Yuehulian draws one row per account (two lines: account and kind)
    above a row that leads to Chromium's own window, which must not be
    pressed. Only the account the page names is ours; the single row also
    when the page names none.
    """
    return _click(
        _FIND_JS
        + r"""
var name=b=>b.querySelector('span span').textContent.trim().toLowerCase();
var rows=all('#kpxc-passkey-chooser button').filter(b=>all('span span',b).length>=2);
var say=t=>t.toLowerCase().split(/[\s,;:()<>]+/).filter(Boolean);
var help=all('a[href^=mailto]').map(a=>a.innerText.trim().toLowerCase());
var named=say(document.body.innerText).filter(w=>w.indexOf('@')>0
  &&!/[*•]/.test(w)&&!help.includes(w))
  .concat(...user.map(e=>say(e.value)));
var ours=rows.filter(b=>named.includes(name(b))),e=ours.length===1?ours[0]:rows.length===1&&!named.length?rows[0]:null;
"""
    )


def _press_outside():
    """Press the same button in a window that is not in the page.

    Only in this browser's own process: another store's can show one too.
    Windows: a file Vibe Seller installs. macOS: needs its Accessibility.
    """
    try:
        own = cdp('Target.attachToBrowserTarget')['sessionId']
        found = cdp('SystemInfo.getProcessInfo', session_id=own)['processInfo']
        pid = [int(p['id']) for p in found if p['type'] == 'browser'][0]
        own = Path(os.getenv('BH_AGENT_WORKSPACE', '-')).glob('*_window.py')
        pressed = any(runpy.run_path(str(p))['press'](pid) for p in own)
        if pressed or sys.platform != 'darwin':
            return pressed
        listing = (
            'tell application "System Events"\n'
            f'repeat with p in (processes whose unix id is {pid})\n'
            'repeat with w in windows of p\nrepeat with s in sheets of w\n'
            'repeat with b in buttons of s\n'
            'if (name of b) starts with "使用" and (name of b) contains '
            '"Passkey" then\nclick b\nreturn "pressed"\nend if\n'
            'end repeat\nend repeat\nend repeat\nend repeat\nend tell'
        )
        done = subprocess.run(
            ['osascript', '-e', listing], capture_output=True, timeout=10
        )
    except (RuntimeError, LookupError, OSError, subprocess.SubprocessError):
        return False
    return done.stdout.strip() == b'pressed'


def _moved(kind):
    """Whether the page left this step; then wait for the next one."""
    st = _state()
    moved = bool(st) and st['kind'] not in (kind, 'passkey')
    if moved:
        _loaded()
    return moved


def _passkey(kind):
    """Sign in with the passkey the browser hosts, once.

    Opens the popup from the page's own link when it is not up yet, and
    presses its button. False when the browser hosts none for this page.
    """
    pressed = _press_own(_USE_PASSKEY)
    if not pressed:
        _click(_FIND_JS + 'var e=passkey[0];')
        end = _until(_POPUP_S)
        while not pressed and time.time() < end:
            time.sleep(0.5)
            if _moved(kind):
                # The browser answered without asking.
                out['steps'].append('passkey')
                return True
            pressed = (
                _press_own(_USE_PASSKEY)
                or _press_account_row()
                or _press_outside()
            )
    if not pressed:
        _see_panel()
        return False
    out['steps'].append('passkey')
    end = _until(_MOVE_S)
    while time.time() < end:
        time.sleep(0.5)
        if _moved(kind):
            return True
    _finish(
        'passkey',
        'the website did not accept the passkey. It works only on the address '
        'it was made for: when another address of this website is known, run '
        f'this script once with that one. {_WAYS}',
        'passkey',
    )


def _no_passkey(kind):
    _finish(
        'passkey',
        _panel_hint('signs in with the saved passkey')
        + f'no hosted passkey was offered here. {_WAYS}',
        kind,
    )


def _click(expression):
    """A trusted click on the element ``expression`` returns, if any."""
    box = js(
        expression + 'if(!e)return null;var r=e.getBoundingClientRect();'
        'return JSON.stringify([r.x+r.width/2,r.y+r.height/2]);'
    )
    if box:
        click_at_xy(*json.loads(box))
    return bool(box)


def _calls():
    """The requests the page made since the last look."""
    return [
        e['params']
        for e in drain_events()
        if e.get('method') == 'Network.requestWillBeSent'
    ]


def _address(call):
    return call['request'].get('url', '').split('?')[0]


def _carries_step(call, st, value, usual):
    """Whether a request can be this step being sent.

    A form that is sent loads a document. A script sends it by a call: one
    with the value in it, or one to this website that the page did not make
    before. Without a form every call counts; pings never do.
    """
    kind, sent = call.get('type'), call['request']
    if kind not in ('XHR', 'Fetch') or sent.get('method') == 'GET':
        return kind == 'Document'
    body, url = sent.get('postData') or '', _address(call)
    known = {value, quote(value), json.dumps(value)[1:-1]}
    ours = url.split('/')[2:3] == st['url'].split('/')[2:3]
    return (
        not st['in_form']
        or any(v in body for v in known)
        or (ours and url not in usual)
    )


# "Don't require code on this browser", "Trust this device", 不再要求验证码:
# by the box's own name or its label, in the languages seen on such pages.
_TRUST_BOX = (
    r'remember|trust|(don.?t|do not|skip).*(ask|require|code)'
    r'|不再|记住|信任|免验证'
)


def _trust_this_browser():
    """Tick the box that spares this browser the next code, if there is one.

    The website honours it only together with a right code. Any other box,
    and one of several, is the user's to decide.
    """
    js(
        _FIND_JS
        + f'var spares=new RegExp({json.dumps(_TRUST_BOX)},"i");'
        + r"""
var means=e=>spares.test([e.name,e.id,e.getAttribute('aria-label')||'',
  ...[...(e.labels||[])].map(x=>x.innerText)].join(' '));
var near=[];
for(var n=f.el;n&&!near.length;n=n===f.el.form?null:n.parentElement)
  near=all('input[type=checkbox]',n).filter(means);
if(near.length===1&&!near[0].checked&&!near[0].disabled)near[0].click();
return 1;
"""
    )


def _submit(kind, value):
    """Submit this step once; False when its value changed before that.

    Enter in the field first: on Amazon a click on the button can do
    nothing. The button is pressed only when Enter provably did nothing
    -- same page, no submit event, nothing sent -- so a value can never
    go out twice.
    """
    if kind == 'code':
        _trust_this_browser()
    usual = {_address(call) for call in _calls()}
    still = f'if(f.kind!=={json.dumps(kind)}||value!=={json.dumps(value)})'
    if not js(
        _FIND_JS + still + 'return 0;'
        'window.__signinMark=1;window.__signinSubmit=0;'
        'document.addEventListener("submit",function(){'
        'window.__signinSubmit=1;},true);f.el.focus();return 1;'
    ):
        return False
    press_key('Enter')
    out['steps'].append(kind)
    start, sent, clicked, st = time.time(), False, False, {}
    while time.time() < min(start + _MOVE_S, _END):
        time.sleep(0.5)
        new = _state()
        if not new:
            continue
        st = new
        if not st['same'] or st['kind'] != kind:
            _loaded()
            return True
        # All are read, so that none counts as usual later.
        sent = (
            any([_carries_step(c, st, value, usual) for c in _calls()]) or sent
        )
        idle = not sent and not st['submitted']
        if idle and not clicked and time.time() - start >= _NO_OP_S:
            clicked = True
            _click(_FIND_JS + still + 'return null;var e=button();')
    if sent or st.get('submitted'):
        _finish(
            'rejected',
            f'the {kind} was submitted and the page stayed on the same step. '
            f'Do not submit it again. {_WAYS}',
            kind,
        )
    _finish(
        'stuck',
        f'the {kind} is filled, but neither Enter nor the button moved '
        'the page. Read the page text and screenshot: something may '
        'cover the form or still be missing.',
        kind,
    )


def _wait_filled(st, try_passkey):
    """Wait until the browser filled this step, or stop and say so.

    Returns the value; None when the page moved on by itself, False when
    the page's passkey should be used instead of a password.
    """
    kind, start = st['kind'], time.time()
    value, changed, asked, had = st['value'], start, False, False
    while True:
        now = time.time()
        if st['held']:
            # Chrome hands a saved login to the page only after a click.
            _click(_FIND_JS + 'var e=f.el;')
        if _complete(st, now - changed):
            return st['value']
        bare = kind == 'password' and not st['value'] and not st['held']
        if bare and try_passkey and st['passkey']:
            if now - start > _PASSKEY_AFTER_S:
                return False
        had = had or bool(st['value'])
        if kind == 'account' and not st['value'] and not asked:
            asked = _press_own(_USE_ACCOUNT)
        if kind == 'code' and not st['value'] and not asked:
            # Emptied again = the code expired before it was complete.
            if had or now - start > _FILL_S / 2:
                asked = _press_own(_NEW_CODE)
                start = now if asked else start
        idle = now - max(changed, start)
        if idle > _FILL_S or now > _DEADLINE - 5:
            break
        time.sleep(0.3)
        new = _state() or st
        if new['kind'] != kind:
            return None
        if new['value'] != value:
            value, changed = new['value'], time.time()
        st = new
    if kind == 'password' and st['passkey'] and not try_passkey:
        _no_passkey(kind)
    field = kind
    if st['account_empty']:
        field = 'account'
    elif st['extra_code'] and st['value']:
        field = 'code'
    if st['picture'] and not st['account_empty'] and st['value']:
        _finish(
            'picture_code',
            'all is filled in but the characters of a picture. Read them in '
            'the screenshot, type them in and submit once; ask the user when '
            'that is refused or you cannot see images.',
            'picture_code',
        )
    hint = ''
    if field == 'code':
        _see_panel()
        hint = _panel_hint('gets or fills the code')
        next_step = (
            'Only when the page says that it was sent by email: get it the '
            "way the platform's skill says. Otherwise: "
        )
    else:
        next_step = (
            "Type in the account when this store's notes or the conversation "
            'give one. When they name another address of this website, run '
            'this script once with that one. Otherwise: '
        )
    _finish(
        'not_filled',
        f'{hint}the browser has no {field} for this website. {next_step}'
        f'{_WAYS}',
        field,
    )


def _next_code(refused):
    """Wait until the browser filled a complete code other than ``refused``.

    A code can expire on its way. One new code tells that apart from a
    wrong key; the same code is never sent again.
    """
    start, asked, value, since = time.time(), False, refused, 0
    while time.time() - start < _NEXT_CODE_S and time.time() < _DEADLINE - 20:
        st = _state()
        if st and st['kind'] != 'code':
            return None
        if st and st['value'] != value:
            value, since = st['value'], time.time()
        # A full field can still be half old, half new.
        still_s = time.time() - since
        settled = st and value != refused and still_s >= _STABLE_S
        if settled and _complete(st, still_s):
            return value
        if not asked and time.time() - start > 3:
            asked = _press_own(_NEW_CODE)
        time.sleep(0.5)
    return None


def _elsewhere(url):
    """Whether this is another page than the one that was asked for."""
    return url.split('?')[0].rstrip('/') != URL.split('?')[0].rstrip('/')


def _signed_in(st):
    """Report success, and what a saved note should now say."""
    steps = ', '.join(out['steps'])
    said = (
        'no sign-in step is left on the page; check that it is the one needed'
    )
    if st['foreign']:
        said += (
            '. It has a frame of another website: look if that asks to log in'
        )
    if steps:
        said += (
            f'. What worked here: {steps}. Correct a note that says otherwise'
        )
    if _used_named:
        said += (
            f". SIGNIN_BUTTON='{_NAMED}' was needed: note it for this browser, "
            'so that the next run uses it at once'
        )
    elif _NAMED and steps:
        said += (
            '. SIGNIN_BUTTON was not needed: this script signs in here without '
            'it now. Delete it from your notes'
        )
    out['ok'] = True
    _finish(reason=said)


def _sign_in():
    new_tab(URL)
    # A background tab drops clicks, and a covered page is filled slowly.
    activate_tab(current_tab())
    # With the screen locked a website may wait for its page to be seen.
    cdp('Emulation.setFocusEmulationEnabled', enabled=True)
    cdp('Network.enable')
    _loaded()
    done, codes, quiet_since = set(), [], None
    while time.time() < _DEADLINE:
        st = _state()
        if not st or st['ready'] != 'complete':
            time.sleep(0.5)
            continue
        if st['webdriver']:
            _finish(
                'broken_env',
                'the page reports navigator.webdriver=true: the browser '
                'itself shows that it is automated. Stop and report it.',
            )
        kind = st['kind']
        if kind is None:
            quiet_since = quiet_since or time.time()
            if time.time() - quiet_since < (
                _FILL_S if st['login_url'] or st['passwords'] else _SETTLED_S
            ):
                time.sleep(0.5)
                continue
            asks = st['account'] and _elsewhere(st['url']) and not out['steps']
            if st['login_url'] or st['passwords'] or st['framed'] or asks:
                _finish(
                    'unknown',
                    'a sign-in page this script does not know. Look at the '
                    'screenshot and the page structure, also inside frames, '
                    'and go on yourself.',
                )
            _signed_in(st)
        quiet_since = None
        if kind in done:
            new = len(codes) == 1 and kind == 'code' and _next_code(codes[0])
            if new:
                if _submit(kind, new):
                    codes.append(new)
                continue
            tried = (
                'two different codes: the 2FA key saved in the browser is '
                'probably wrong, and so is every further code from it'
                if len(codes) > 1
                else f'the {kind} the browser filled in'
            )
            _finish(
                'rejected',
                f'the website refused {tried}. Stop here, more tries lock the '
                'account. Tell the user what the page says and ask.',
                kind,
            )
        asked = st['login_url'] or st['account'] or _elsewhere(st['url'])
        if not asked and not out['steps']:
            _finish(
                'unknown',
                f'this page has a {kind} field, but nothing else says that it '
                'is a sign-in page; it may be a setting. Nothing was sent. '
                'Look what the page is for before you send anything.',
                kind,
            )
        filled = kind != 'passkey' and _wait_filled(st, 'passkey' not in done)
        if filled is False:
            done.add('passkey')
            if _passkey(kind):
                done.add(kind)
            elif kind == 'passkey':
                _no_passkey(kind)
            else:
                # Without a hosted passkey Chromium's own window came up, which
                # nobody can pass here; leaving the page closes it.
                goto_url(URL)
                _loaded()
            continue
        if filled and _submit(kind, filled):
            done.add(kind)
            if kind == 'code':
                codes.append(filled)
    _finish(
        'unknown',
        'no time left; look at the page and ask the user about its step.',
    )


try:
    _sign_in()
except TimeoutError:
    sent = ', '.join(out['steps']) or 'nothing'
    _finish(
        'stuck',
        f'the browser stopped answering. Already submitted: {sent}. Look at '
        'the page before anything else. When it asks for that again, the '
        'website refused it: do not submit it once more, ask the user.',
    )
