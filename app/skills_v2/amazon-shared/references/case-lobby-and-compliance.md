# Seller support cases and account health

Page mechanics from Seller Central sessions on tested accounts; the
per-marketplace URLs are in `knowledge/project/common/amazon-sites.md`.

## Seller support cases (Case Lobby)

- **List**: `https://sellercentral.amazon.<tld>/cu/case-lobby?ref=ngs`
  (the old `/hz/case-dashboard/...` shows only "Error"). The NGS help
  page's manage-support-cases link points here.
- **`/cu/contact-us` redirects to Seller Assistant** (`/assistant`, NGS
  conversational support); the old `/cu/case-log` 404s. The Assistant's
  UI sits in a same-origin iframe `#mons-body-container`, which itself
  contains an iframe (`spl-meld-workflow` shadow root →
  `/help/center/inline/workflow`). Buttons inside the nested iframe are
  `.meld-text-or-html` DIVs — add the outer and inner iframe rects
  together for a coordinate click.
- The Assistant's listing-issue flow (troubleshoot a listing issue →
  determine why a listing is not displaying → ASIN / FNSKU → search
  issues → create a case) creates the case itself, with the site's own
  mailbox as the primary e-mail; the case returns as Work in progress.
- **Paging works only through the URL parameter `&page=N`**:
  `kat-pagination`'s shadow root refuses clicks on `li[data-page="2"]`
  (and its inner `.page__inner`) — `aria-current` stays 1 and the table
  does not change.
- **The table** is a plain `<table>` inside `kat-data-table` (no shadow
  root): each `tbody tr`'s `td`s are case number | status | subject |
  created date | Amazon's latest reply. 10 rows per page.
- **One case**:
  `https://sellercentral.amazon.<tld>/cu/case-dashboard/view-case?ref=sc_cd_lobby_vc_v3&ie=UTF&caseID=<number>`
  — the body is the issue summary plus the message thread, and Amazon's
  replies are readable in full. The seller's own original message often
  survives only as an "added to chat" placeholder; the original wording
  is only in the email thread.
- **Reply**: `kat-button[label=Reply]` (JS-click the button inside its
  shadow root) → Email / Phone / Chat tabs. Chat has a time window
  (outside it, it answers that chat support is unavailable) — use the
  **Email** tab: the body is a textarea in the shadow root that a real
  click + `type_text` writes into, and Send is a `kat-button` below the
  fold.
- **The list is account-level**: switching marketplace shows the same
  list, not per-site lists.
- **A case is scoped to the marketplace it was opened in.** A repair
  Amazon applies account-wide (image re-upload, catalogue fix) reaches
  the other marketplace, but the case itself does not — open a separate
  case for the other site rather than assuming one covers it.

## Account health / regulatory compliance

- **Direct URL**:
  `https://sellercentral.amazon.<tld>/performance/detail/product-policies?t=regulatory-compliance`
  (renders as `/performance/account/health/product-policies`).
- Each list row is three `.ahd-product-policy-table-row-wrapper`
  elements (one visible + two hidden responsive variants), and the
  **deadline** ("product at risk of removal — resolve by …") appears
  only in a hidden variant's innerText — the visible desktop row does
  not show it.
- `kat-pagination#ahd-pp-pagination-katal-control` has a **closed**
  shadow root: `querySelector` and JS clicks fail; only a coordinate
  click works. The next-page arrow sits a few pixels inside the
  control's right edge (`r.x + r.width - 12`), vertically centred. The
  page-size dropdown (25 / 50 / 100) renders inside the same closed
  shadow and cannot be reached.
- Each row's submit button is `kat-button#ahd-action-button-<ASIN>`;
  clicking it opens a `.flyoutPanelContent` side panel whose content
  renders asynchronously (wait 2–3 s for innerText). The panel's × sits
  outside the viewport — re-navigating is the reliable way to close it.
- The page repeatedly raises an exit-survey iframe at the bottom right
  that swallows clicks; remove the iframe element via JS.
- Performance notifications (`/performance/notifications`) and the
  compliance list are **independent**: a compliance-class request can
  appear only in the compliance list, never in notifications.
