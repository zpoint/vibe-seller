# ruff: noqa: F821 — browser-harness globals (new_tab, js, wait_for_load, ...)
"""Sign in with what the store's browser fills in, on any platform's page.

An anti-detect browser fills the saved account, password and 2FA code by
itself but never submits, and offers a hosted passkey in a popup of its
own. This tells which step the page shows and does that step once: it
submits a field when the browser has finished filling it, and presses the
popup's own sign-in button. Run through the STORE WRAPPER:

  LOGIN_URL=https://seller.example.com/home browser-use < \
      .claude/skills/browser-harness/scripts/bh_signin.py

Give LOGIN_URL the page you need after signing in; it redirects to the
sign-in page when the session is gone.

Prints exactly one ``RESULT {json}`` line:
  ok          -- true once no sign-in step is left on the page
  steps       -- what was submitted, in order
  panel       -- the texts the store browser itself drew on the page, when
                 no button in it was known (see SIGNIN_BUTTON)
  url         -- where it stopped
  needs       -- when not ok:
                 'not_filled'  the browser left a field empty
                 'picture_code'  only the characters of a picture are missing
                 'rejected'    a submitted value came back
                 'passkey'     the page wants a passkey and the browser
                               offered none, or it did not sign in
                 'unknown'     a step this script does not recognise (a
                               slider, a picture check, a method choice)
                 'stuck'       a submit did not move the page
                 'broken_env'  navigator.webdriver is true
  field       -- the step it stopped at: account, password, code or passkey
  text        -- the start of the page's text, when not ok
  screenshot  -- the page as it stopped; null when the browser draws
                 nothing (a locked screen)
  reason      -- what to do next

It never types a value and never guesses a code. A password or a passkey
is used at most once; a refused code is followed by the next one, once.
"""

import json
import os
import re
import subprocess
import sys
import threading
import time


def _env(name):
    """A required parameter, or one RESULT line saying how to pass it.

    A plain `NAME=value` line before the command never reaches this
    script; an agent did exactly that and got a bare KeyError traceback.
    """
    value = os.environ.get(name, '').strip()
    if not value:
        print(
            'RESULT '
            + json.dumps({
                'ok': False,
                'reason': f'{name} is not set -- put it on the same line '
                'as browser-use (NAME=value browser-use < script) or '
                'export it',
            })
        )
        raise SystemExit(0)
    return value


URL = _env('LOGIN_URL')
# The wrapper kills a call at 120s; leave room for the RESULT line.
_DEADLINE = time.time() + int(os.environ.get('SIGNIN_BUDGET', '95'))

# A value with no known length is complete once it stops changing for
# this long. A covered browser window fills a code about one digit a
# second, so a pause shorter than that says nothing.
_STABLE_S = 1.5
# The same for a code that is not the usual six digits.
_ODD_CODE_STABLE_S = 3.0
# How long the browser gets to start filling a field.
_FILL_S = 20.0
# How long a submit gets to move the page.
_MOVE_S = 15.0
# How long an unfilled password gets before the page's passkey is used.
_PASSKEY_AFTER_S = 6.0
# How long the browser gets to show its passkey popup.
_POPUP_S = 8.0
# How long a refused code gets to be replaced by the next one (they change
# every 30 seconds).
_NEXT_CODE_S = 35.0
# After this long with no reaction and nothing sent, press the button.
_NO_OP_S = 4.0
# An empty page this long after the last change has no sign-in step.
_SETTLED_S = 4.0

# Buttons store browsers draw into the page, by their own words. They are
# the vendor's, so they are Chinese whatever language the page is in.
# Hosted passkey: "使用该Passkey登录" (Ziniao, Zhanfu, Wenmai, Feikua on
# Windows), "使用飞跨 Passkey 登录" (Feikua on macOS).
_USE_PASSKEY = re.compile(r'^使用.{1,8}Passkey\s*登录$', re.I)
# The same popup on a page that asks for the account first (Wenmai).
_USE_ACCOUNT = re.compile(r'^填入账号并继续$')
# A new code after the old one expired (Feikua, Zhanfu, Wenmai).
_NEW_CODE = re.compile(r'^重新获取验证码$')
# Browsers whose popup is a macOS sheet, by process name.
_SHEET_PROCESSES = ['FeikuaBrowser']
# These words are a shortcut, not the limit: a browser that words its button
# differently has it named here, by whoever read it in `panel`.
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
var vis=function(e){var r=e.getBoundingClientRect();
  return r.width>1&&r.height>1&&getComputedStyle(e).visibility!=='hidden'
    &&!e.disabled;};
var words=function(e){return [e.name,e.id,e.autocomplete].join(' ')
  .toLowerCase();};
var label=function(e){return (e.placeholder+' '
  +(e.getAttribute('aria-label')||'')).toLowerCase();};
var inputs=[].slice.call(document.querySelectorAll('input')).filter(vis);
var text=inputs.filter(function(e){
  return ['text','tel','email','number','password'].indexOf(e.type)>=0;});
var pw=text.filter(function(e){var apiToken=words(e);
  return e.type==='password'&&!/one-time-code|otp/.test(apiToken);});
var rest=text.filter(function(e){return pw.indexOf(e)<0;});
var boxes=rest.filter(function(e){return e.maxLength===1;});
var code=boxes.length>=4&&boxes.length<=8?boxes:rest.filter(function(e){
  var apiToken=words(e);
  if(/post|zip|promo|coupon|country|area|captcha/.test(apiToken))return false;
  var shown=label(e);
  return /one-time-code|otp|mfa|2fa|totp|verif|passcode/.test(apiToken)
    ||/verification code|one-time|验证码|动态码|رمز التحقق/.test(shown)||(/code/.test(apiToken)&&e.maxLength>=4&&e.maxLength<=8);
}).slice(0,1);
var user=rest.filter(function(e){var apiToken=words(e);
  return code.indexOf(e)<0&&(e.type==='email'
    ||/user|email|account|login|phone|mobile/.test(apiToken));}).slice(0,1);
// A website may draw its sign-in form in a frame of another address.
var at=[location.host+location.pathname+location.hash].concat(
  [].slice.call(document.querySelectorAll('iframe')).filter(function(e){
    return vis(e)&&e.offsetHeight>99;}).map(function(e){
    return e.src.split('?')[0];})).join(' ').toLowerCase();
var loginUrl=new RegExp('(^|[^a-z])(ap|log-?in|sign-?in|logon|sso|passport'
  +'|mfa|2fa|otp|verify|verification|challenge|captcha)([^a-z]|$)').test(at);
var passkey=[].slice.call(document.querySelectorAll(
  'a,button,[role=button],input[type=submit],#auth-signin-via-passkey-btn'))
  .filter(function(e){return vis(e)&&/passkey|通行密钥|密钥登录/i.test(
    e.id+' '+(e.getAttribute('href')||'')+' '+(e.innerText||e.value||''));})
  .slice(0,1);
var f={kind:null,el:null};
if(pw.length===1){f={kind:'password',el:pw[0]};}
else if(!pw.length&&code.length){f={kind:'code',el:code[code.length-1]};}
else if(!pw.length&&user.length&&loginUrl){f={kind:'account',el:user[0]};}
else if(!pw.length&&passkey.length&&loginUrl){
  f={kind:'passkey',el:passkey[0]};}
var button=function(){
  var sel='button,input[type=submit],input[type=button],[role=button]';
  var ok=function(b){return vis(b)&&b.type!=='reset';};
  if(f.el.form){
    var own=[].slice.call(f.el.form.querySelectorAll(
      'button:not([type]),[type=submit]')).filter(ok);
    if(own.length)return own[0];}
  var at=f.el.getBoundingClientRect();
  var below=function(b){return b.getBoundingClientRect().top>=at.bottom-2;};
  // Same row, after the field; without a letter it is an icon, such as
  // the one that shows the password.
  var beside=function(b){var r=b.getBoundingClientRect();
    return r.top<at.bottom&&r.bottom>at.top
      &&/\p{L}/u.test(b.innerText||b.value||'')
      &&!!(f.el.compareDocumentPosition(b)&4);};
  var nearest=function(where){
    for(var n=f.el.parentElement,k=0;n&&k<8;n=n.parentElement,k++){
      var near=[].slice.call(n.querySelectorAll(sel)).filter(function(b){
        return ok(b)&&where(b);});
      if(near.length)return near[0];}
    return null;};
  return nearest(below)||nearest(beside);};
"""

_STATE_JS = (
    _FIND_JS
    + r"""
var auto=function(e){try{return e.matches(':autofill');}
  catch(x){return false;}};
var value=f.kind==='passkey'?'':f.kind==='code'?code.map(function(e){return e.value;}).join('')
  :(f.el?f.el.value:'');
var max=f.kind!=='code'?0:(code.length>1?code.length:code[0].maxLength);
return JSON.stringify({url:location.href,ready:document.readyState,
  webdriver:navigator.webdriver===true,login_url:loginUrl,kind:f.kind,
  passwords:pw.length,value:value,max:max,
  held:!!(f.el&&!f.el.value&&auto(f.el)),
  account_empty:!!(f.kind==='password'&&user.length&&!user[0].value
    &&!auto(user[0])),
  extra_code:!!(f.kind==='password'&&code.length&&!code[0].value),
  picture:!!(f.kind==='password'&&code.length&&!code[0].value
    &&[].slice.call((code[0].form||document).querySelectorAll(
      'img,canvas,svg')).filter(vis).some(function(e){
      var r=e.getBoundingClientRect();
      return r.width>=40&&r.width<=300&&r.height>=16&&r.height<=120;})),
  passkey:passkey.length>0,in_form:!!(f.el&&f.el.form),
  same:window.__signinMark===1,submitted:window.__signinSubmit===1});
"""
)


def _state():
    try:
        return json.loads(js(_STATE_JS) or '{}')
    except (TypeError, ValueError, RuntimeError):
        return {}  # between two pages


def _screenshot():
    """The page as a PNG path, or None while the browser draws nothing.

    On a locked screen no frame is ever drawn and a screenshot would wait
    a minute, half of this call's budget.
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
            out['screenshot'] = _screenshot()
    except (RuntimeError, TimeoutError):
        pass  # the page is changing; the reason still stands
    if needs:
        out['needs'] = needs
    if field:
        out['field'] = field
    if reason:
        out['reason'] = reason
    print('RESULT ' + json.dumps(out, ensure_ascii=False))
    raise SystemExit(0)


def _complete(st, still_s):
    """Whether the browser has finished filling this step."""
    value = st['value'].strip()
    if not value or st['account_empty'] or st['extra_code']:
        return False
    if st['kind'] == 'code' and 4 <= st['max'] <= 8:
        return len(value) == st['max']
    if st['kind'] == 'code' and not re.fullmatch(r'\d{6}', value):
        return still_s >= _ODD_CODE_STABLE_S
    return still_s >= _STABLE_S


def _own_button(node, words):
    """The node id of a button the store browser drew, else None.

    It can sit in a CLOSED shadow root: page JS cannot see it, the pierced
    DOM tree can.
    """
    if node.get('nodeType') == 3:
        if words.match((node.get('nodeValue') or '').strip()):
            return node.get('parentId')
        return None
    for key in ('shadowRoots', 'children'):
        for child in node.get(key) or []:
            hit = _own_button(child, words)
            if hit:
                return hit
    return None


def _drawn(node, own=False):
    """The texts the store browser drew: in a shadow root, or beside <body>."""
    name = node.get('nodeName')
    if name in ('STYLE', 'SCRIPT', 'HEAD', 'INPUT', 'TEXTAREA'):
        return []
    if node.get('nodeType') == 3:
        text = ' '.join((node.get('nodeValue') or '').split())
        return [text[:60]] if own and text else []
    found = []
    for root in node.get('shadowRoots') or []:
        if root.get('shadowRootType') != 'user-agent':
            found += _drawn(root, True)
    for child in node.get('children') or []:
        beside = name == 'HTML' and child.get('nodeName') != 'BODY'
        found += _drawn(child, own or beside)
    return found


def _see_panel():
    """Keep what the browser drew for the RESULT line."""
    root = cdp('DOM.getDocument', depth=-1, pierce=True)['root']
    texts = list(dict.fromkeys(_drawn(root)))[:20]
    if texts:
        out['panel'] = texts


def _panel_hint(does):
    return _READ_PANEL.format(does=does) if out.get('panel') else ''


def _move_and_click(x, y):
    """A click with the mouse move before it, also on a page nobody sees.

    With the screen locked, or the window covered, Chromium draws no frames
    and answers a move only with the next one. The press right behind it
    takes the move along, so the move's own answer is not waited for.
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
    """Press a button the store browser drew into the page, if it is there."""
    root = cdp('DOM.getDocument', depth=-1, pierce=True)['root']
    node = _own_button(root, words)
    if not node and _NAMED and words is not _USE_ACCOUNT:
        node = _own_button(root, re.compile(f'^{re.escape(_NAMED)}$'))
        named = bool(node)
    else:
        named = False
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
    pressed. Of several accounts only the one named on the page is ours.
    """
    return _click(
        'var rows=[].slice.call(document.querySelectorAll('
        '"#kpxc-passkey-chooser button")).filter(function(b){'
        'return b.querySelectorAll("span span").length>=2;});'
        'var page=document.body.innerText.toLowerCase()+" "+[].map.call('
        'document.querySelectorAll("input[type=email],input[type=text]"),'
        'function(i){return i.value.toLowerCase();}).join(" ");'
        'var e=rows.length===1?rows[0]:rows.filter(function(b){'
        'return page.indexOf(b.querySelector("span span").textContent.trim()'
        '.toLowerCase())>=0;})[0];'
    )


def _press_sheet():
    """Press the same button in a macOS sheet, which is not in the page.

    Needs the Accessibility permission for the program that runs Vibe
    Seller; without it osascript fails and the user is asked instead.
    """
    if sys.platform != 'darwin':
        return False
    names = ' or '.join(f'name is "{n}"' for n in _SHEET_PROCESSES)
    listing = (
        'tell application "System Events"\n'
        f'repeat with p in (processes whose {names})\n'
        'repeat with w in windows of p\nrepeat with s in sheets of w\n'
        'repeat with b in buttons of s\n'
        'if (name of b) starts with "使用" and (name of b) contains '
        '"Passkey" then\nclick b\nreturn "pressed"\nend if\n'
        'end repeat\nend repeat\nend repeat\nend repeat\nend tell'
    )
    try:
        done = subprocess.run(
            ['osascript', '-e', listing],
            capture_output=True,
            encoding='utf-8',
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.stdout.strip() == 'pressed'


def _passkey(kind):
    """Sign in with the passkey the browser hosts, once.

    Opens the popup from the page's own passkey link when it is not up
    yet, presses its button and waits for the page to move on. False when
    the browser hosts none for this page.
    """
    pressed = _press_own(_USE_PASSKEY)
    if not pressed:
        _click(_FIND_JS + 'var e=passkey[0];')
        end = time.time() + _POPUP_S
        while not pressed and time.time() < end:
            time.sleep(0.5)
            st = _state()
            if st and st['kind'] not in (kind, 'passkey'):
                # The browser answered without asking.
                out['steps'].append('passkey')
                wait_for_load()
                return True
            pressed = (
                _press_own(_USE_PASSKEY)
                or _press_account_row()
                or _press_sheet()
            )
    if not pressed:
        _see_panel()
        return False
    out['steps'].append('passkey')
    end = time.time() + _MOVE_S
    while time.time() < end:
        time.sleep(0.5)
        st = _state()
        if st and st['kind'] not in (kind, 'passkey'):
            wait_for_load()
            return True
    _finish(
        'passkey',
        'the website did not accept the passkey. It works only on the address '
        'it was made for: when another address of this website is known, run '
        f'this script once with that one. {_WAYS}',
        'passkey',
    )


def _start_over():
    """Open the page again, in the same tab.

    Without a hosted passkey the click brings up Chromium's own window
    (scan with a phone, touch a security key). Nobody can pass that one
    here; leaving the page closes it.
    """
    goto_url(URL)
    wait_for_load()


def _click(expression):
    """A trusted click on the element ``expression`` returns, if any."""
    box = js(
        expression + 'if(!e)return null;var r=e.getBoundingClientRect();'
        'return JSON.stringify([r.x+r.width/2,r.y+r.height/2]);'
    )
    if box:
        click_at_xy(*json.loads(box))
    return bool(box)


def _sent_something(in_form):
    """Whether the page sent this step since the last look.

    A form that is sent fires ``submit`` or loads a document. Without a
    form only a call can carry the step; pings are the page's statistics.
    """
    sent = False
    for event in drain_events():
        if event.get('method') != 'Network.requestWillBeSent':
            continue
        kind = event['params'].get('type')
        method = event['params']['request'].get('method')
        if kind == 'Document' or (
            not in_form and kind in ('XHR', 'Fetch') and method != 'GET'
        ):
            sent = True
    return sent


# "Don't require code on this browser", "Trust this device", 不再要求验证码:
# by the box's own name or its label, in the languages seen on such pages.
_TRUST_BOX = (
    r'remember|trust|(don.?t|do not|skip).*(ask|require|code)'
    r'|不再|记住|信任|免验证'
)


def _trust_this_browser():
    """Tick the box that spares this browser the next code, if there is one.

    The website keeps it in a cookie and honours it only together with a
    right code. Any other box on the page is the user's to decide.
    """
    js(
        _FIND_JS + 'if(!f.el)return 0;'
        'var near=f.el.form||document;'
        '[].slice.call(near.querySelectorAll("input[type=checkbox]"))'
        '.forEach(function(e){var l=[].map.call(e.labels||[],function(x){'
        'return x.innerText;}).join(" ");'
        f'if(!e.checked&&!e.disabled&&new RegExp({json.dumps(_TRUST_BOX)},"i")'
        '.test([e.name,e.id,e.getAttribute("aria-label")||"",l].join(" ")))'
        'e.click();});return 1;'
    )


def _submit(kind):
    """Submit this step once; return the state it led to.

    Enter in the field first: on Amazon a click on the button can do
    nothing. The button is pressed only when Enter provably did nothing
    -- same page, no submit event, nothing sent -- so a value can never
    go out twice.
    """
    if kind == 'code':
        _trust_this_browser()
    drain_events()
    js(
        _FIND_JS + 'window.__signinMark=1;window.__signinSubmit=0;'
        'document.addEventListener("submit",function(){'
        'window.__signinSubmit=1;},true);if(f.el)f.el.focus();return 1;'
    )
    press_key('Enter')
    out['steps'].append(kind)
    start, sent, clicked = time.time(), False, False
    while time.time() - start < _MOVE_S:
        time.sleep(0.5)
        st = _state()
        if not st:
            continue
        sent = _sent_something(st['in_form']) or sent
        if not st['same'] or st['kind'] != kind:
            wait_for_load()
            return _state()
        idle = not sent and not st['submitted']
        if idle and not clicked and time.time() - start >= _NO_OP_S:
            clicked = True
            _click(_FIND_JS + 'var e=f.el&&button();')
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

    False when the page's passkey should be used instead of a password.
    """
    kind, start = st['kind'], time.time()
    value, changed, asked, had = st['value'], start, False, False
    while True:
        now = time.time()
        if st['held']:
            # Chrome shows a saved login but hands it to the page only
            # after a real click.
            _click(_FIND_JS + 'var e=f.el;')
        if _complete(st, now - changed):
            return True
        if (
            try_passkey
            and kind == 'password'
            and st['passkey']
            and not st['value']
            and not st['held']
            and now - start > _PASSKEY_AFTER_S
        ):
            return False
        had = had or bool(st['value'])
        if kind == 'account' and not st['value'] and not asked:
            asked = _press_own(_USE_ACCOUNT)
        if kind == 'code' and not st['value'] and not asked:
            # Emptied again = the code expired before it was complete.
            if had or now - start > _FILL_S / 2:
                asked = _press_own(_NEW_CODE)
                start = now if asked else start
        if now - changed > _FILL_S and now - start > _FILL_S:
            break
        if now > _DEADLINE - 5:
            break
        time.sleep(0.3)
        new = _state() or st
        if new['kind'] != kind:
            return True
        if new['value'] != value:
            value, changed = new['value'], time.time()
        st = new
    if kind == 'password' and st['passkey'] and not try_passkey:
        _finish(
            'passkey',
            _panel_hint('signs in with the saved passkey')
            + f'no hosted passkey was offered here. {_WAYS}',
            kind,
        )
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
            'Only when the page says it was sent by email: get it as the '
            "platform's skill says. Otherwise: "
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
    start, asked = time.time(), False
    while time.time() - start < _NEXT_CODE_S and time.time() < _DEADLINE - 20:
        st = _state()
        if st and st['kind'] != 'code':
            return False
        if st and st['value'] != refused and _complete(st, _STABLE_S):
            return True
        if not asked and time.time() - start > 3:
            asked = _press_own(_NEW_CODE)
        time.sleep(0.5)
    return False


def _sign_in():
    new_tab(URL)
    # A background tab drops clicks, and a covered page is filled slowly.
    activate_tab(current_tab())
    # With the screen locked the page is hidden all the same; a website may wait
    # for it to be seen.
    cdp('Emulation.setFocusEmulationEnabled', enabled=True)
    cdp('Network.enable')
    wait_for_load()
    done, codes, quiet_since = set(), [], None
    while time.time() < _DEADLINE:
        st = _state()
        if not st or st['ready'] != 'complete':
            time.sleep(0.5)
            continue
        if st['webdriver']:
            _finish(
                'broken_env',
                'the page reports navigator.webdriver=true (an anti-detect '
                'browser normally reports false): the browser itself is '
                'reporting automated control. Stop and report what you saw.',
            )
        kind = st['kind']
        if kind is None:
            quiet_since = quiet_since or time.time()
            if time.time() - quiet_since < (
                _FILL_S if st['login_url'] or st['passwords'] else _SETTLED_S
            ):
                time.sleep(0.5)
                continue
            if st['login_url'] or st['passwords']:
                _finish(
                    'unknown',
                    'a sign-in page this script does not know. Look at the '
                    'screenshot and the page structure, also inside frames, '
                    'and go on yourself.',
                )
            out['ok'] = True
            out['reason'] = (
                'no sign-in step is left on the page; check that it is the '
                'page you need'
            )
            if out['steps']:
                out['reason'] += (
                    '. What worked here: '
                    + ', '.join(out['steps'])
                    + '. Correct a saved note that says otherwise'
                )
            if _used_named:
                out['reason'] += (
                    f". SIGNIN_BUTTON='{_NAMED}' was needed: note it for this "
                    'browser, so that the next run uses it at once'
                )
            elif _NAMED and out['steps']:
                out['reason'] += (
                    '. SIGNIN_BUTTON was not needed: this script signs in here '
                    'without it now. Delete it from your notes'
                )
            _finish()
        quiet_since = None
        if kind in done:
            if kind == 'code' and len(codes) == 1 and _next_code(codes[0]):
                codes.append(_state()['value'])
                _submit(kind)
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
        if kind == 'passkey' or not _wait_filled(st, 'passkey' not in done):
            done.add('passkey')
            if _passkey(kind):
                done.add(kind)
            elif kind == 'passkey':
                _finish(
                    'passkey',
                    _panel_hint('signs in with the saved passkey')
                    + f'no hosted passkey was offered here. {_WAYS}',
                    kind,
                )
            else:
                _start_over()
            continue
        if (_state() or {}).get('kind') != kind:
            continue  # moved on by itself
        done.add(kind)
        if kind == 'code':
            codes.append(_state()['value'])
        _submit(kind)
    _finish(
        'unknown',
        'sign-in did not finish within the time budget; read the page '
        'text and screenshot and ask the user about the step shown.',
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
