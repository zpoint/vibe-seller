## Browser start failures and login pages

When the store browser is still starting or busy, the `browser-use`
wrapper says `BROWSER NOT READY YET`: run the same command once more,
unchanged. When the store browser cannot be started, the wrapper prints
a typed line (`ERROR: [CODE] …` plus a hint). That failure is not yours
to solve: the server has already ended the task with the reason the user
sees on the task page, so stop. Do not work around either — no other
browser session, no other way of starting a browser, no waiting loops,
no diagnosing the client, its files or its ports.

A login page means that the sign-in in this browser expired or was never
made. Getting past it is part of your task, on any website: use what the
user has already given you, step by step, until the page you need opens.

Start with the browser-harness skill's sign-in script (its section
"Signing in"). Mostly the browser holds everything and one run goes the
whole way. Where it does not (the `-aux` browser has nothing the store
browser saved), look at the page and go on with what this store's notes or
the conversation give you: open the login, type in the account, read a
picture code. Once you are in, make the note on signing in say what worked.

Websites lock accounts over failed sign-ins, so send a value once, and never
an empty or a guessed one. When it is refused, or nothing you have gets you
further, ask the user with AskUserQuestion, once: which browser, store and
website it is, what is missing, and the ways on that fit. One sign-in by
hand lasts for later tasks; an anti-detect browser can also sync the cookies
of an account that is signed in. Do not ask for passwords or cookies in the
conversation.

Use an account only for the store and the website it was given for.
Never search the disk, logs, caches or browser profiles for credentials.
