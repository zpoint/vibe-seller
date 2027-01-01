"""A stand-in sign-in site, with the store browser's autofill played in.

The page's own script fills the fields the way an anti-detect browser
does (after a delay, a code digit by digit) and never submits. The site
records every submitted value, so a test can tell one submit from two.
All accounts and codes are placeholders.
"""

from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
from urllib.parse import parse_qs, urlsplit

PASSWORD = 'Demo-Pass-001'
CODE = '246810'

_PASSWORD_FORM = (
    '<form method=post action=/ap/signin><p><input id=ap_email name=email '
    'type=email value=demo@example.com><p><input id=ap_password '
    'name=password type=password><p><input id=signInSubmit type=submit '
    'value=Go></form>'
)
_CODE_FORM = (
    '<form method=post action=/ap/mfa><p><input id=auth-mfa-otpcode '
    'name=otpCode type=tel autocomplete=one-time-code {max}><p><input '
    'id=auth-signin-button type=submit value=Go></form>'
)
# No <form>, and only a click on the button submits: a single-page app.
_APP = (
    '<div><p><input name=account type=text value=demo><p><input name=pwd '
    'type=password><p><button type=button id=go>Go</button></div><script>'
    'go.onclick=async()=>{await fetch("/api",{method:"POST",body:'
    '"password="+document.querySelector("[name=pwd]").value});'
    'setTimeout(()=>{document.body.innerHTML="<h1>Orders</h1>";'
    'history.replaceState(0,"","/orders")},300)}</script>'
)
_BOXES = (
    '<form method=post action=/ap/mfa>'
    + '<input class=box name=otpCode maxlength=1 style="width:20px">' * 6
    + '<p><button>Go</button></form>'
)


@dataclass
class Site:
    """``fill``: JS that plays the browser; ``pages``: path to body."""

    pages: dict
    accepts_code: bool = True
    submits: list = field(default_factory=list)

    def __enter__(self):
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, status, body='', location=None):
                raw = body.encode()
                self.send_response(status)
                if location:
                    self.send_header('Location', location)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                body = site.pages.get(urlsplit(self.path).path)
                if body is None:
                    self._send(404)
                elif body.startswith('/'):
                    self._send(303, location=body)
                else:
                    self._send(200, '<!doctype html><body>' + body)

            def do_POST(self):
                size = int(self.headers.get('Content-Length') or 0)
                form = parse_qs(self.rfile.read(size).decode())
                if self.path == '/ap/slow':
                    site.submits.append(('password', form['password'][0]))
                    self._send(204)
                    return
                if self.path == '/stats':
                    self._send(204)
                    return
                if 'password' in form:
                    site.submits.append(('password', form['password'][0]))
                    self._send(303, location='/ap/mfa')
                    return
                if 'passkey' in form:
                    site.submits.append(('passkey', form['passkey'][0]))
                    self._send(204)
                    return
                code = ''.join(form.get('otpCode', []))
                site.boxes = sorted(k for k in form if k != 'otpCode')
                site.submits.append(('code', code))
                good = site.accepts_code and code == CODE
                self._send(303, location='/orders' if good else '/ap/mfa')

        self._server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=self._server.serve_forever).start()
        self.url = f'http://127.0.0.1:{self._server.server_port}/home'
        return self

    def __exit__(self, *exc):
        self._server.shutdown()
        self._server.server_close()

    def codes(self):
        return [v for kind, v in self.submits if kind == 'code']


def fill(selector, value, delay_ms=300, digit_ms=0):
    """JS playing the browser filling one field, whole or by digit."""
    return (
        '<script>setTimeout(()=>{const e=document.querySelector('
        f'{json.dumps(selector)}),v={json.dumps(value)};let n=0;'
        f'if(!{digit_ms}){{e.value=v;return}}const t=setInterval(()=>{{'
        f'e.value=v.slice(0,++n);if(n>=v.length)clearInterval(t)}},'
        f'{digit_ms})}},{delay_ms})</script>'
    )


# Feikua draws its panel into the page: the code expires, the field is
# emptied, and the panel's own button fetches the next one.
_EXPIRED_PANEL = (
    '<div id=panel></div><script>const c=document.querySelector('
    '"#auth-mfa-otpcode");c.value="135";setTimeout(()=>{c.value=""},1200);'
    'const r=panel.attachShadow({mode:"open"});r.innerHTML='
    '"<span>重新获取验证码</span>";'
    'r.querySelector("span").onclick=e=>{if(e.isTrusted)c.value='
    f'"{CODE}"}}</script>'
)
_FILL_BOXES = (
    '<script>setTimeout(()=>{const b=[...document.querySelectorAll('
    f'".box")];let n=0;setInterval(()=>{{if(n<6)b[n].value="{CODE}"[n++]'
    '},400)},300)</script>'
)

# Enter does nothing here (seen live), while the page keeps reporting
# statistics: only the button sends the form.
ENTER_IGNORED = (
    _PASSWORD_FORM
    + fill('#ap_password', PASSWORD)
    + '<script>addEventListener("keydown",e=>{if(e.key=="Enter")'
    'e.preventDefault()},true);setInterval(()=>{navigator.sendBeacon('
    '"/stats","x");fetch("/stats",{method:"POST",body:"x"})},300)</script>'
)
PASSWORD_PAGE = _PASSWORD_FORM + fill('#ap_password', PASSWORD)


def code_page(extra, maxlength=6):
    size = f'maxlength={maxlength}' if maxlength else ''
    return _CODE_FORM.format(max=size) + extra


def pages(code=None, password=PASSWORD_PAGE):
    """``/home`` redirects to sign-in, like a lapsed session."""
    return {
        '/home': '/ap/signin',
        '/ap/signin': password,
        '/ap/mfa': code or code_page(fill('#auth-mfa-otpcode', CODE)),
        '/orders': '<h1>Orders</h1>',
    }


SLOW_CODE = code_page(fill('#auth-mfa-otpcode', CODE, digit_ms=500))
SLOW_CODE_NO_MAX = code_page(
    fill('#auth-mfa-otpcode', CODE, digit_ms=900), maxlength=0
)
EXPIRED_CODE = code_page(_EXPIRED_PANEL)
EMPTY_CODE = code_page('')
# Two boxes: one spares this browser the next code, one is not ours to tick.
CODE_WITH_BOXES = code_page(fill('#auth-mfa-otpcode', CODE)).replace(
    '<p><input id=auth-signin-button',
    '<p><label><input type=checkbox name=opt1> 此浏览器不再要求验证码</label>'
    '<p><label><input type=checkbox name=news> Send me offers</label>'
    '<p><input id=auth-signin-button',
)
# The first code has expired; after the refusal the browser fills the next.
OLD_CODE = '135791'


def next_code(second):
    return code_page(
        '<script>const c=document.querySelector("#auth-mfa-otpcode");'
        f'c.value="{OLD_CODE}";'
        'if(localStorage.sent)setTimeout(()=>{c.value='
        f'"{second}"}},1500);localStorage.sent=1</script>'
    )


HALF_CODE = code_page(fill('#auth-mfa-otpcode', CODE[:3]))
BOXES = _BOXES + _FILL_BOXES
APP = _APP + fill('[name=pwd]', PASSWORD)


def laid_out(css, before=''):
    """The button-only page drawn elsewhere on the screen."""
    return f'<style>{css}</style>{before}{APP}'


_ROW = 'p{display:inline-block;margin:4px}'
LAYOUTS = {
    'left': laid_out('body>div{width:260px;margin-left:0}'),
    'centre': laid_out('body>div{width:320px;margin:120px auto}'),
    'right': laid_out('body>div{width:260px;margin-left:auto}'),
    'large': laid_out('input,button{font-size:48px;width:90%}'),
    'small': laid_out('body{zoom:.4}'),
    'one-row': laid_out(_ROW),
    'one-row-with-an-eye': laid_out(_ROW).replace(
        'type=password>',
        'type=password><button type=button><i>&#8203;</i></button>',
    ),
    'below-the-fold': laid_out('body>div{margin-top:2500px}'),
    'beside-a-search-box': laid_out(
        'header{float:left}body>div{float:right}',
        '<header><input name=q type=search><button type=button>Find</button>'
        '<button type=button>Register</button></header>',
    ),
}
# The browser's popup: a CLOSED shadow root, opened by the page's passkey
# link, whose button ignores a press the mouse did not move to first.
_POPUP = (
    '<div id=popup></div><script>const r=popup.attachShadow({mode:"closed"'
    '});let moved=0;document.querySelector("#passkey-sign-in").onclick=e=>{'
    'e.preventDefault();setTimeout(()=>{r.innerHTML="<p>已托管账号</p>'
    '<button>使用该Passkey登录</button>";const b=r.querySelector("button");'
    'b.onmousemove=()=>{moved=1};b.onclick=e=>{if(!e.isTrusted||!moved)'
    'return;fetch("/ap/passkey",{method:"POST",body:"passkey=1"}).then('
    '()=>location.href="/orders")}},400)}</script>'
)
PASSKEY = _PASSWORD_FORM + '<a id=passkey-sign-in href=#>Passkey</a>'
HOSTED_PASSKEY = PASSKEY + _POPUP
# The passkey link leads nowhere; the browser fills on the second visit.
PASSWORD_AFTER_PASSKEY = PASSKEY + fill('#ap_password', PASSWORD).replace(
    'setTimeout(()=>{', 'if(localStorage.seen)setTimeout(()=>{'
).replace('</script>', ';localStorage.seen=1</script>')


def chooser(*accounts):
    """Yuehulian's popup: one row per account, then Chromium's own way."""
    rows = ''.join(
        f'<button data-who={a}><img><span><span>{a}</span><span>通行密钥'
        '</span></span><span>›</span></button>'
        for a in accounts
    )
    return (
        '<p>Signing in as <b>demo@example.com</b></p>'
        '<a id=passkey-sign-in href=#>Passkey</a><script>document'
        '.querySelector("#passkey-sign-in").onclick=e=>{e.preventDefault();'
        'const d=document.createElement("div");d.id="kpxc-passkey-chooser";'
        f'd.innerHTML={json.dumps(rows)}+"<button data-who=device><img>'
        '<span>Windows Hello</span><span>›</span></button><button>取消'
        '</button>";document.documentElement.append(d);d.onclick=e=>{const '
        'who=e.target.closest("button").dataset.who;fetch("/ap/passkey",{'
        'method:"POST",body:"passkey="+who}).then(()=>location.href='
        '"/orders")}}</script>'
    )


# A browser that answers the passkey request without asking.
SILENT_PASSKEY = PASSKEY + (
    '<script>document.querySelector("#passkey-sign-in").onclick=e=>{'
    'e.preventDefault();fetch("/ap/passkey",{method:"POST",body:'
    '"passkey=1"}).then(()=>location.href="/orders")}</script>'
)
PASSKEY_ONLY = '<a id=passkey-sign-in href=#>Passkey</a>' + _POPUP
# The browser was updated and words its button in a way nobody foresaw.
RENAMED_BUTTON = '用通行密钥进入'
RENAMED_PASSKEY = PASSKEY_ONLY.replace('使用该Passkey登录', RENAMED_BUTTON)
# All in one form, with the characters of a picture.
PICTURE_CODE = (
    '<form method=post action=/ap/signin><input name=userName><input '
    'id=ap_password name=password type=password><input name=checkCode '
    'placeholder=验证码 maxlength=4><canvas width=120 height=40></canvas>'
    '<button type=submit>登 录</button></form>'
)
SLIDER = _PASSWORD_FORM.replace('type=password', 'type=hidden').replace(
    'type=email', 'type=hidden'
)

# --- pages a careful sign-in leaves alone, or sends exactly once ---
# An open page with a password field: nothing says it is a sign-in.
SETTING = (
    '<h1>Close account</h1><form method=post action=/ap/signin><input '
    'id=ap_password name=password type=password><button>Close</button></form>'
) + fill('#ap_password', PASSWORD)
# The field allows eight characters, the code has six.
WIDE_CODE = code_page(
    fill('#auth-mfa-otpcode', CODE, digit_ms=300), maxlength=8
)
# Enter is taken by the page's own script, which answers after 7 seconds.
SLOW_CALL = (
    '<form id=f><input name=email type=email value=demo@example.com><input '
    'id=ap_password name=password type=password><button type=button id=go>Go'
    '</button></form><script>const send=async()=>{await fetch("/ap/slow",{'
    'method:"POST",body:"password="+encodeURIComponent(ap_password.value)});'
    'setTimeout(()=>location.href="/orders",7000)};go.onclick=send;'
    'ap_password.onkeydown=e=>{if(e.key=="Enter"){e.preventDefault();send()}}'
    '</script>'
) + fill('#ap_password', PASSWORD)
# The code is replaced while the field is being focused.
REPLACED_CODE = code_page(
    '<script>const c=document.querySelector("#auth-mfa-otpcode");'
    f'c.value="{OLD_CODE}";document.querySelector("[name=opt1]").onclick='
    f'()=>{{c.value="{CODE[:2]}";setTimeout(()=>{{c.value="{CODE}"}},1500)}}'
    '</script>'
).replace(
    '<p><input id=auth-signin-button',
    '<p><label><input type=checkbox name=opt1> 此浏览器不再要求验证码</label>'
    '<p><input id=auth-signin-button',
)
# Two boxes that could both be meant.
TWO_TRUST_BOXES = CODE_WITH_BOXES.replace('Send me offers', 'Remember my view')
# After a refusal the next code comes into the same field digit by digit.
NEXT_CODE_BY_DIGIT = code_page(
    '<script>const c=document.querySelector("#auth-mfa-otpcode");'
    f'c.value="{OLD_CODE}";if(localStorage.sent){{let n=0;const v="{CODE}";'
    'setTimeout(()=>setInterval(()=>{if(n<6){n++;'
    'c.value=v.slice(0,n)+c.value.slice(n)}},700),1500)}'
    'localStorage.sent=1</script>'
)
# An account-first page whose address has no usual word for a login.
ACCOUNT_FIRST = '<input name=email type=email><button>Next</button>'
# The website's own button, worded like the one the agent named.
OWN_BUTTON = PASSKEY_ONLY.replace('使用该Passkey登录', '取消') + (
    f'<button onclick=\'fetch("/ap/passkey",{{method:"POST",body:'
    f'"passkey=site"}})\'>{RENAMED_BUTTON}</button>'
)
