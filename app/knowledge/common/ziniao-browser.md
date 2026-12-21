# Ziniao Browser Behavior

## Auto-fill: Passwords & 2FA

Ziniao browser has a built-in password manager and 2FA handler. When you encounter a login page (e.g. Amazon Seller Central, Noon, etc.):

1. **Do NOT ask the user for passwords.** Ziniao auto-fills saved credentials automatically.
2. **Inspecting the page does NOT show auto-filled values** — input fields appear empty even when filled.
3. **Read a field's value via browser-use** to check if it has been filled (passwords are redacted automatically).
4. If the value is non-empty, **submit with Enter inside the field** (or the button's enclosing form `requestSubmit()`) — do NOT re-type credentials. A click on Amazon's Sign-in / Submit button can silently no-op: the page stays put, the field keeps its value, and nothing says the click failed. Re-read `location.href` after each step instead of trusting the click.
5. For **2FA/OTP prompts**, wait 5 seconds for Ziniao to fetch and fill the code, then read the field's value to confirm, then submit (press Enter in the OTP field; click Submit only as a fallback and verify the URL moved).
6. Only ask the user for credentials if reading the value confirms fields are still empty after 10+ seconds.

See the browser skill for the exact commands to inspect the page,
read a field's value, and click elements.

## Example: Amazon Seller Central Login

Neutral workflow (see the browser skill for exact commands):

1. Navigate to `https://sellercentral.amazon.com/home` (redirects to
   sign-in).
2. Wait ~3s for Ziniao auto-fill.
3. Inspect the page to find the password input.
4. Read its value — non-empty means the password is filled.
5. Press Enter inside the password field (click Submit only as a
   fallback, and re-read the URL to confirm the page moved).
6. On the OTP page, wait ~5s for Ziniao to fetch the OTP.
7. Inspect the page to find the OTP input, read its value to confirm the
   code arrived.
8. Press Enter inside the OTP field and confirm `location.href` left `/ap/`.

## Bookmarks

Ziniao encrypts its Bookmarks file on disk — bookmarks are not readable from the filesystem. If you need the seller center URL, check the store profile context or ask the user.
