<details markdown="1" id="无权限通过-webdriver-登录-when-binding-a-store"><summary><b>"无权限通过 webdriver 登录" when binding a store</b></summary>

The BOSS (admin) account hasn't enabled WebDriver login for your sub-account yet. Get to the Open Platform from the Ziniao home page: click **查看全部** next to **紫鸟生态**, then **紫鸟开放平台**.

![Ziniao home page: 紫鸟生态 → 查看全部](images/ziniao_open_platform_entry_home.png)

![The 发现 page: 紫鸟开放平台](images/ziniao_open_platform_entry_discover.png)

Once in, follow [Ziniao's official guide](https://open.ziniao.com/docSupport?docId=99#%E7%AC%AC%E4%B8%80%E6%AD%A5%EF%BC%9A%E7%99%BB%E5%BD%95%E5%BC%80%E6%94%BE%E5%B9%B3%E5%8F%B0%E6%8E%A7%E5%88%B6%E5%8F%B00) and tick the WebDriver-login option in the Open Platform console:

![Ziniao Open Platform — enable WebDriver login](images/ziniao_webdriver_login.png)

The admin (BOSS) account has to do this once. After it's saved, your sub-account can log in via WebDriver and Vibe Seller will bind the store on the next refresh.

</details>

<details markdown="1" id="检测到您在新终端登录-when-binding-a-store"><summary><b>"检测到您在新终端登录" when binding a store, or the account asks for verification</b></summary>

The client wants a person to sign in and verify once (a new-device approval, a second-factor
check, a fresh sign-in); neither the AI nor the saved password can pass that step. The task page
shows a card saying the account needs verification or a new sign-in. With Ziniao as the example:

1. **Quit Ziniao completely**: right-click the Ziniao icon in the taskbar (the menu bar / Dock on a Mac) and quit, tray / background process included;
2. **Open Ziniao yourself** by double-clicking it — that starts the Ziniao you use by hand, not the one Vibe Seller launches;
3. **Sign in to the same account by hand and verify**: for a new device, submit the approval request and have the admin (BOSS) account approve it in the Ziniao back office; for a second-factor check, enter the code;
4. **Go back to Vibe Seller**: click **Refresh** when binding; on a task, press **Retry** or reply below it so the AI carries on.

Why quit first: the Ziniao that Vibe Seller opened for automation stays running, and only one Ziniao runs per computer — until it is quit you cannot open Ziniao or find its sign-in. Other clients (BitBrowser, for example) take the same steps.

</details>

| Message | Meaning / what to do |
|---|---|
| WebDriver is not enabled for this account. | The admin hasn't enabled WebDriver login for this sub-account. See ["无权限通过 webdriver 登录"](#无权限通过-webdriver-登录-when-binding-a-store) above. |
| Ziniao detected a login from a new device. Please open Ziniao manually to complete login verification, then come back and retry. | Ziniao's new-device check; approve the device once. See ["检测到您在新终端登录"](#检测到您在新终端登录-when-binding-a-store) above. |
| Ziniao is not running or not in WebDriver mode. | On WSL, run the launcher. See [WSL: getting Ziniao into developer mode](ziniao.en.md#windows-wsl-getting-ziniao-into-developer-mode-ziniao_webdriverbat). |
| Ziniao is not running. Please download and run ziniao_webdriver.bat on Windows, then retry. | Same fix: double-click `ziniao_webdriver.bat`, then retry. |
| Cannot launch Ziniao. Download and run ziniao_webdriver.bat on Windows. | Same fix. |
| Could not find ziniao.exe. … (Windows) | Vibe Seller can't tell where Ziniao is installed. Open Ziniao once from its desktop shortcut and retry; if that doesn't help, reinstall Ziniao to the default folder. |
