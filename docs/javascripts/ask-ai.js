/*
 * "Ask AI" launcher for the Fetchply docs assistant (script tag in
 * overrides/main.html).
 *
 * Fetchply's own launcher and starter bubbles are hidden (extra.css,
 * "Ask AI"): its bubbles hold one dashboard-wide question list, so a
 * Chinese page showed English questions. This draws a launcher in the
 * site's own style instead, with starter questions PER PAGE in the
 * page's language, and drives the chat through Fetchply's public API
 * (window.FetchplyWidget.open / close; open(text) opens and sends it).
 *
 * The questions live in /ask-ai/questions.json (docs/ask-ai/, copied
 * into the built site verbatim by mkdocs) — a page maps to a question
 * set there. Editing that file on main changes every page on the next
 * deploy; no release needed. That file is the ONE source of questions:
 * when it cannot be fetched or parsed, no starter questions are shown
 * and the launcher alone opens the chat (its own input box).
 */
(function () {
  'use strict';

  var QUESTIONS_URL = '/ask-ai/questions.json';

  // Launcher copy only — never questions: questions.json is their one
  // source, and a load failure shows none rather than stale ones.
  var COPY = {
    zh: { label: '问 AI', title: '向 AI 提问文档内容' },
    en: { label: 'Ask AI', title: 'Ask AI about these docs' },
  };

  var ICON =
    '<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" ' +
    'fill="none" stroke="currentColor" stroke-width="2" ' +
    'stroke-linecap="round" stroke-linejoin="round">' +
    '<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/>' +
    '<path d="M19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z"/>' +
    '</svg>';

  function lang() {
    var l = (document.documentElement.lang || '').toLowerCase();
    return l.indexOf('zh') === 0 ? 'zh' : 'en';
  }

  function api() {
    return window.FetchplyWidget && window.FetchplyWidget.open
      ? window.FetchplyWidget
      : null;
  }

  // Fetchply keeps the open state on its (hidden) launcher.
  function chatOpen() {
    var b = document.getElementById('fp-widget-bubble');
    return !!b && b.getAttribute('aria-expanded') === 'true';
  }

  // ── Question data ──────────────────────────────────────────────

  // The page's key in questions.json's "pages" map: the first path
  // segment, with the /en/ prefix dropped; '' and '/' are the index.
  function pageKey() {
    var path = location.pathname.replace(/^\/en(\/|$)/, '/');
    var seg = path.split('/').filter(Boolean)[0] || 'index';
    return seg.replace(/\.html$/, '');
  }

  function fromData(data, l) {
    if (!data || !data.sets || !data.pages) return null;
    var setName = data.pages[pageKey()] || 'beginner';
    var list = data.sets[setName];
    if (!list || !list.length) return null;
    var seen = {};
    var questions = [];
    list.forEach(function (item) {
      var text = item && item.q && item.q[l];
      if (text && !seen[text]) {
        seen[text] = true;
        questions.push(text);
      }
    });
    return questions.length ? questions : null;
  }

  function fetchQuestions(l, cb) {
    if (!window.fetch) return cb(null);
    fetch(QUESTIONS_URL, { credentials: 'omit' })
      .then(function (r) {
        return r.ok ? r.json() : null;
      })
      .then(function (data) {
        cb(fromData(data, l));
      })
      .catch(function () {
        cb(null);
      });
  }

  // ── Send: never drop an early click ────────────────────────────

  // open(text) that arrives before the chat iframe's app finished
  // booting is swallowed by the widget (verified: a click ~1.5s after
  // page load loses the message; the same click at 6s goes through).
  // Until the iframe fires its load event, the text is queued and sent
  // the moment it does.
  var chatBooted = false;
  var queued = null;

  function armChatBoot() {
    var timer = 0;
    var tries = 0;
    (function check() {
      var iframe = document.getElementById('fp-widget-iframe');
      if (iframe) {
        iframe.addEventListener(
          'load',
          function () {
            chatBooted = true;
            if (queued) {
              var text = queued;
              queued = null;
              var w = api();
              if (w) w.open(text);
            }
          },
          { once: true },
        );
        return;
      }
      if (tries++ < 100) timer = setTimeout(check, 300);
    })();
  }

  function ask(text) {
    var w = api();
    if (!w) return;
    if (chatBooted) {
      w.open(text);
    } else {
      queued = text;
      w.open();
    }
  }

  // ── Placement: over the right TOC column ──────────────────────
  //
  // On wide screens the launcher and its questions sit at the bottom
  // of the right TOC column (.md-sidebar--secondary): the block starts
  // at the TOC TEXT's left edge (the first link's — the column box
  // sits ~18px left of the text) and spans to the column's right
  // edge, LEFT-aligned like the TOC's own entries, so it reads as
  // part of the page instead of jammed into the viewport corner.
  // Material lays that column out inside its centered grid, so its
  // box is measured from JS (after build, on load, and on resize);
  // where the column is absent or hidden — narrow viewports, a page
  // without a TOC — the corner placement in extra.css stands.
  //
  // The expanded questions must not cover the TOC, so the list is
  // capped to the free space between the TOC list's bottom and the
  // launcher and scrolls inside. With no room for even a row the cap
  // is dropped — the list may then overlap, as it did before — but it
  // is never hidden.
  function place(root) {
    var toc = document.querySelector('.md-sidebar--secondary');
    var box =
      toc && getComputedStyle(toc).display !== 'none'
        ? toc.getBoundingClientRect()
        : null;
    var list = root.querySelector('.vs-ask__questions');
    var launcher = root.querySelector('.vs-ask__launcher');
    if (box && box.width > 1) {
      root.classList.add('vs-ask--intoc');
      var link = toc.querySelector('.md-nav__list .md-nav__link');
      var left = link ? link.getBoundingClientRect().left : box.left;
      root.style.left = left + 'px';
      root.style.right = 'auto';
      root.style.width = box.right - left + 'px';
      var nav = toc.querySelector('.md-nav');
      if (list && launcher && nav) {
        var free =
          launcher.getBoundingClientRect().top -
          nav.getBoundingClientRect().bottom -
          8;
        if (free >= 44) {
          list.style.maxHeight = Math.floor(free) + 'px';
          list.style.overflowY = 'auto';
        } else {
          list.style.maxHeight = '';
          list.style.overflowY = '';
        }
      }
    } else {
      root.classList.remove('vs-ask--intoc');
      root.style.left = '';
      root.style.right = '';
      root.style.width = '';
      if (list) {
        list.style.maxHeight = '';
        list.style.overflowY = '';
      }
    }
  }

  // ── Launcher ───────────────────────────────────────────────────

  function build(questions) {
    var copy = COPY[lang()];
    var root = document.createElement('div');
    root.className = 'vs-ask';

    var ul = document.createElement('ul');
    ul.className = 'vs-ask__questions';
    (questions || []).forEach(function (q) {
      var li = document.createElement('li');
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'vs-ask__question';
      b.textContent = q;
      b.addEventListener('click', function () {
        ask(q);
      });
      li.appendChild(b);
      ul.appendChild(li);
    });

    var launcher = document.createElement('button');
    launcher.type = 'button';
    launcher.className = 'vs-ask__launcher';
    launcher.title = copy.title;
    launcher.innerHTML = ICON + '<span></span>';
    launcher.lastChild.textContent = copy.label;
    launcher.addEventListener('click', function () {
      var w = api();
      if (!w) return;
      if (chatOpen()) w.close();
      else w.open();
    });

    if (ul.firstChild) root.appendChild(ul);
    root.appendChild(launcher);
    document.body.appendChild(root);

    // Follow the TOC column: measured now, again once the layout has
    // settled (fonts), and on every resize. Full page loads between
    // docs pages rebuild this, so the listeners live one page.
    place(root);
    window.addEventListener('load', function () {
      place(root);
    });
    window.addEventListener('resize', function () {
      place(root);
    });

    // Show the launcher once Fetchply has mounted, so it never offers a
    // chat that cannot open (blocked script, display rules). The block
    // is display:none until then, so the free-space cap (which reads
    // the launcher's box) is measured again at this moment.
    var tries = 0;
    (function ready() {
      if (api() && document.getElementById('fp-widget-bubble')) {
        root.classList.add('vs-ask--ready');
        place(root);
        armChatBoot();
      } else if (tries++ < 100) {
        setTimeout(ready, 150);
      }
    })();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () {
      fetchQuestions(lang(), function (questions) {
        build(questions);
      });
    });
  } else {
    fetchQuestions(lang(), function (questions) {
      build(questions);
    });
  }
})();
