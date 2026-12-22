## Browser start failures and login pages

When the store browser is still starting or busy, the `browser-use`
wrapper says `BROWSER NOT READY YET`: run the same command once more,
unchanged. When the store browser cannot be started, the wrapper prints
a typed line (`ERROR: [CODE] …` plus a hint). That failure is not yours
to solve: the server has already ended the task with the reason the user
sees on the task page, so stop. Do not work around either — no other
browser session, no other way of starting a browser, no waiting loops,
no diagnosing the client, its files or its ports.

When a page you must use shows a login form and the store profile,
knowledge files and linked integrations hold no credentials for it, ask
the user with AskUserQuestion. Never search the disk, logs, caches,
browser profiles or any other store's or user's files for credentials,
and never reuse a credential you found on your own — ask instead.
