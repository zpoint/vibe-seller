## Browser start failures and login pages

When the `browser-use` wrapper reports that the store browser could not
be started, it prints a typed error line like
`ERROR: [CODE] …` followed by a hint. That failure is not yours to
solve: the server has already recorded it and stopped you — report the
error to the user as-is and stop, and do not try to start or repair the
browser client yourself. (`browser-use --doctor` is for a daemon that is
merely unreachable; a typed `ERROR: [CODE]` line is the server's stop.)

When a page you must use shows a login form and the store profile,
knowledge files and linked integrations hold no credentials for it, ask
the user with AskUserQuestion. Never search the disk, logs, caches,
browser profiles or any other store's or user's files for credentials,
and never reuse a credential you found on your own — ask instead.
