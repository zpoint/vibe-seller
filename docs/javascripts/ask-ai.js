/*
 * "Ask AI" launcher for the Fetchply docs assistant (script tag in
 * overrides/main.html).
 *
 * Fetchply's own launcher and starter bubbles are hidden (extra.css,
 * "Ask AI"): its bubbles hold one dashboard-wide question list, so a
 * Chinese page showed English questions. This draws a launcher in the
 * site's own style instead, with starter questions in the page's
 * language, and drives the chat through Fetchply's public API
 * (window.FetchplyWidget.open / close; open(text) opens and sends it).
 */
(function () {
  'use strict';

  var COPY = {
    zh: {
      label: '问 AI',
      title: '向 AI 提问文档内容',
      questions: [
        '支持哪些平台？国内店铺能用吗？',
        '如何绑定亚马逊 Ads API？和没绑定有什么区别？',
        '支持多店铺同时操作吗？',
        '和直接用紫鸟 CLI 有什么区别？',
      ],
    },
    en: {
      label: 'Ask AI',
      title: 'Ask AI about these docs',
      questions: [
        'Which seller platforms are supported? ' +
          'Does it support the Amazon Ads API?',
        'Can it operate multiple stores at the same time?',
        'Can I use DeepSeek as the model?',
      ],
    },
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

  function build() {
    var copy = COPY[lang()];
    var root = document.createElement('div');
    root.className = 'vs-ask';

    var list = document.createElement('ul');
    list.className = 'vs-ask__questions';
    copy.questions.forEach(function (q) {
      var li = document.createElement('li');
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'vs-ask__question';
      b.textContent = q;
      b.addEventListener('click', function () {
        var w = api();
        if (w) w.open(q);
      });
      li.appendChild(b);
      list.appendChild(li);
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

    root.appendChild(list);
    root.appendChild(launcher);
    document.body.appendChild(root);

    // Show the launcher once Fetchply has mounted, so it never offers a
    // chat that cannot open (blocked script, display rules).
    var tries = 0;
    (function ready() {
      if (api() && document.getElementById('fp-widget-bubble')) {
        root.classList.add('vs-ask--ready');
      } else if (tries++ < 100) {
        setTimeout(ready, 150);
      }
    })();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', build);
  } else {
    build();
  }
})();
