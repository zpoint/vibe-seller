- If this store has a connected mailbox, mail new since the last run:
  `vibe_seller_get_new_emails()` applies
  the store's `email_watermark` cursor and returns only the newer
  emails, with bodies, plus the `next_watermark` to persist — the
  cursor keeps mail an earlier run handled out of this one, which a
  query you write over the email database does not.
