# Ziniao Browser Behavior

## Auto-fill: Passwords, 2FA codes and passkeys

This holds on every website, not only Amazon. Sign in with the browser
skill's sign-in script when it has one; it already knows all of this.

- Ziniao fills in the account and password saved for the website and never
  submits them. A filled field can look empty when you inspect the page:
  read the field's value to know (passwords are redacted).
- On a 2FA page it draws its 「紫鸟验证码服务」 panel and fills the code,
  sometimes digit by digit: the code is ready when ALL digits are in.
- For a hosted passkey it draws a 「已托管账号Passkey」 popup after the
  page's own passkey button was pressed; its 「使用该Passkey登录」 button
  signs in.
- Without the script, submit a filled field once: press Enter inside it,
  or click the Sign-in / Submit button if the page did not move. On Amazon
  Seller Central a click on the Sign-in button can silently no-op,
  so Enter comes first there.
- A field that is still empty after 10 seconds has nothing saved for this
  website: ask the user. Never guess a code, and never submit a refused
  one again.

## Bookmarks

Ziniao encrypts its Bookmarks file on disk — bookmarks are not readable from the filesystem. If you need the seller center URL, check the store profile context or ask the user.
