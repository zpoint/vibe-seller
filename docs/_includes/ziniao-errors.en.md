<details markdown="1" id="无权限通过-webdriver-登录-when-binding-a-store"><summary><b>"无权限通过 webdriver 登录" when binding a store</b></summary>

The BOSS (admin) account hasn't enabled WebDriver login for your sub-account yet. Get to the Open Platform from the Ziniao home page: click **查看全部** next to **紫鸟生态**, then **紫鸟开放平台**.

![Ziniao home page: 紫鸟生态 → 查看全部](images/ziniao_open_platform_entry_home.png)

![The 发现 page: 紫鸟开放平台](images/ziniao_open_platform_entry_discover.png)

Once in, follow [Ziniao's official guide](https://open.ziniao.com/docSupport?docId=99#%E7%AC%AC%E4%B8%80%E6%AD%A5%EF%BC%9A%E7%99%BB%E5%BD%95%E5%BC%80%E6%94%BE%E5%B9%B3%E5%8F%B0%E6%8E%A7%E5%88%B6%E5%8F%B00) and tick the WebDriver-login option in the Open Platform console:

![Ziniao Open Platform — enable WebDriver login](images/ziniao_webdriver_login.png)

The admin (BOSS) account has to do this once. After it's saved, your sub-account can log in via WebDriver and Vibe Seller will bind the store on the next refresh.

</details>

<details markdown="1" id="ziniao-two-step-verification"><summary><b>The Ziniao account asks for two-step verification every time: how to turn it off</b></summary>

Ziniao's message is "当前登录的账号要求进行二步验证" (statusCode -10003). Automated sign-in cannot pass two-step verification, and signing in and verifying by hand once does not help: the next time Vibe Seller starts Ziniao it is asked again. Turn off this account's login two-step verification, then press **Retry** on the task.

**Employee (member) account** (what Vibe Seller usually signs in with): the main account, or an admin with member-management rights, does this:

1. In Ziniao, click 【管理】 to open the admin console;
2. Open 【登录控制】 — 【成员登录控制】;
3. Find the member Vibe Seller uses and click 【变更登录限制】;
4. Turn off 登录二步验证 and click 【保存】.

See Ziniao's help: [member login control](https://www.ziniao.com/help/docs/team/member-login-control). Ziniao also recommends a dedicated automation member account (for example 自动化_Robot) with view rights on the stores and no login verification.

<details markdown="1"><summary>Using the BOSS account?</summary>

1. Sign in to Ziniao as BOSS, click the avatar at the top left → 账号设置;
2. In 「BOSS账号登录保护」, turn off 「二步验证」.

With 新终端登录保护 / 异地登录保护 on, a new computer or a sign-in from another province can still ask for a phone code; 终端90天未登录 and 周期性认证 cannot be turned off. See Ziniao's help: [login protection](https://www.ziniao.com/help/docs/ziniao_account/ziniao-login-protection).

</details>

</details>

<details markdown="1" id="检测到您在新终端登录-when-binding-a-store"><summary><b>"检测到您在新终端登录" when binding a store</b></summary>

Ziniao sees this computer as a new device and wants a person to approve it once; neither the AI nor the saved password can pass that step:

1. **Quit Ziniao completely**: right-click the Ziniao icon in the taskbar (the menu bar / Dock on a Mac) and quit, tray / background process included;
2. **Open Ziniao yourself** by double-clicking it — that starts the Ziniao you use by hand, not the one Vibe Seller launches;
3. **Sign in to the same account by hand**: submit the new-device approval request and have the admin (BOSS) account approve it in the Ziniao back office;
4. **Go back to Vibe Seller**: click **Refresh** when binding; on a task, press **Retry** or reply below it so the AI carries on.

Why quit first: the Ziniao that Vibe Seller opened for automation stays running, and only one Ziniao runs per computer — until it is quit you cannot open Ziniao or find its sign-in.

If the message is "当前登录的账号要求进行二步验证" instead, signing in by hand does not fix it; see [the Ziniao account asks for two-step verification every time](#ziniao-two-step-verification).

</details>

| Message | Meaning / what to do |
|---|---|
| WebDriver is not enabled for this account. | The admin hasn't enabled WebDriver login for this sub-account. See ["无权限通过 webdriver 登录"](#无权限通过-webdriver-登录-when-binding-a-store) above. |
| 当前登录的账号要求进行二步验证 | The account's login two-step verification is on, which automation cannot pass. See ["The Ziniao account asks for two-step verification every time"](#ziniao-two-step-verification) above. |
| Ziniao detected a login from a new device. Please open Ziniao manually to complete login verification, then come back and retry. | Ziniao's new-device check; approve the device once. See ["检测到您在新终端登录"](#检测到您在新终端登录-when-binding-a-store) above. |
| Ziniao is not running or not in WebDriver mode. | On WSL, run the launcher. See [WSL: getting Ziniao into developer mode](ziniao.en.md#windows-wsl-getting-ziniao-into-developer-mode-ziniao_webdriverbat). |
| Ziniao is not running. Please download and run ziniao_webdriver.bat on Windows, then retry. | Same fix: double-click `ziniao_webdriver.bat`, then retry. |
| Cannot launch Ziniao. Download and run ziniao_webdriver.bat on Windows. | Same fix. |
| Could not find ziniao.exe. … (Windows) | Vibe Seller can't tell where Ziniao is installed. Open Ziniao once from its desktop shortcut and retry; if that doesn't help, reinstall Ziniao to the default folder. |
