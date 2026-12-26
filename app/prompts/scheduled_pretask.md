## Scheduled task — cross-run state

Runs of this schedule can hand a cursor to the next run. If this task
works through new items since the last run, check the cursor before
doing any work:

{store_mail}- `vibe_seller_get_schedule_state(key)` / `vibe_seller_set_schedule_state(key, value)`
  — read and persist any other cursor (`value` is a non-empty string).
  Use one of `email_watermark` (epoch seconds), `last_order_id`,
  `last_message_id`, `last_sku_batch_id`, `last_report_date`
  (`YYYY-MM-DD`) when it fits; otherwise coin one lower_snake_case key
  and keep using it.

Advance a cursor only after the items before it are processed, and
after each batch rather than only at the end. A `null` value means
nothing was saved yet — unless `other_known_keys` lists a similar name,
which means you have the key wrong.

## Scheduled run — nobody is watching

This run was started by a schedule, so nobody is there to answer: an
`AskUserQuestion` comes back declined, and a turn that ends on a
question simply completes the run. So decide as the user would want:
take the option you would recommend, or when unsure the one that
changes and spends nothing (leave a step out when no option is safe
without them), and list each open question in your result with the
choice you made and why, so they can correct it. A `wait-condition`
with `check_strategy: email` waits for an outside party as usual; a
`manual` one would need a person to wake the task, so the run completes
instead: say in your result what is still pending.
