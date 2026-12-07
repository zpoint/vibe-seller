## Scheduled task — cross-run state

Runs of this schedule can hand a cursor to the next run. If this task
works through new items since the last run, check the cursor before
doing any work:

- `vibe_seller_get_new_emails()` — for a "new emails since last run"
  sweep: returns only emails newer than the `email_watermark` cursor,
  with bodies, plus the `next_watermark` to persist. Use it instead of
  querying the email database yourself.
- `vibe_seller_get_schedule_state(key)` / `vibe_seller_set_schedule_state(key, value)`
  — read and persist any other cursor (`value` is a non-empty string).
  Use one of `email_watermark` (epoch seconds), `last_order_id`,
  `last_message_id`, `last_sku_batch_id`, `last_report_date`
  (`YYYY-MM-DD`) when it fits; otherwise coin one lower_snake_case key
  and keep using it.

Advance a cursor only after the items before it are processed, and
after each batch rather than only at the end. A `null` value means
nothing was saved yet — unless `other_known_keys` lists a similar name,
which means you have the key wrong.
