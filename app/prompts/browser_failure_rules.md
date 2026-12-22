## Browser start failures and login pages

When the store browser cannot be started, the `browser-use`
wrapper prints a typed line (`ERROR: [CODE] …` plus a hint). That
failure is not yours to solve: the server has already ended the task
with the reason the user sees on the task page, so stop. Do not work around it —
no other browser session, no other way of starting a browser, no
diagnosing the client, its files or its ports.

When a page you must use shows a login form and the store profile,
knowledge files and linked integrations hold no credentials for it, ask
the user with AskUserQuestion. Never search the disk, logs, caches,
browser profiles or any other store's or user's files for credentials,
and never reuse a credential you found on your own — ask instead.
