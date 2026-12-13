---
description: Login and accounts — the login password, getting back in, and listing products through an ERP.
---

# Login & Accounts

## How do I set up or recover the login password?

**There's no login by default.** A fresh install opens straight into the main UI. To make people
log in first, set it up in **Settings → Account**:

![Settings → Account: the Require Login switch, Change Password, and Edit in the user list](images/settings_account_login_en.png)

1. **Change the password first**: type a new one under **Change Password** and click **Change
   Password**. While login is still off, you don't need the old one;
2. **Then turn on Require Login**: from now on the web app asks for a login; the username is the
   one under **My Profile**;
3. **Accounts for colleagues**: **+ New User** in the **Users** list. If a colleague forgets their
   password, an admin clicks **Edit** on that row, types a new password and saves.

The factory account is `admin` / `admin`, valid only until the password is first changed; after
that the old one stops working and can't be looked up.

Changing a password doesn't kick out people who are already logged in; they're
asked to log in again within 24 hours.

**Locked out and forgot the admin password?** On the computer running Vibe Seller,
open a terminal and run:

```bash
vibe-seller reset-auth password
```

Type the new password when asked; it works right away, and running tasks are
unaffected.

Installed with the Windows installer? Run this line in PowerShell:

```powershell
& "$env:LOCALAPPDATA\Programs\VibeSeller\.venv\Scripts\vibe-seller.exe" reset-auth password
```

## Can I list products through my ERP? { #erp }

Yes. The AI can work in any web-based system, an ERP included. You handle the login:

1. Create a task under the store and say what to do, e.g. "Open https://erp.example.com and list WIDGET-006 on the US site";
2. When the AI opens the ERP it stops and asks you to log in. Type your username, password and any verification code in the browser window it opened;
3. Once you're in, reply "Logged in, go ahead" in the chat and the AI carries on.

The browser usually remembers the login, so you won't need to sign in every time. If it expires, just log in again the same way. The AI never searches the computer for your password.
