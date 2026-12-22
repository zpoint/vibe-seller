<details markdown="1" id="报错无权限通过-webdriver-登录"><summary><b>报错：「无权限通过 webdriver 登录」</b></summary>

原因是主账号（BOSS）还没有给子账号开通 WebDriver 登录权限。从紫鸟首页进开放平台：「紫鸟生态」右侧点「查看全部」，再点「紫鸟开放平台」。

![紫鸟首页：「紫鸟生态」→「查看全部」](images/ziniao_open_platform_entry_home.png)

![「发现」页：「紫鸟开放平台」](images/ziniao_open_platform_entry_discover.png)

进去后按照[紫鸟官方指南](https://open.ziniao.com/docSupport?docId=99#%E7%AC%AC%E4%B8%80%E6%AD%A5%EF%BC%9A%E7%99%BB%E5%BD%95%E5%BC%80%E6%94%BE%E5%B9%B3%E5%8F%B0%E6%8E%A7%E5%88%B6%E5%8F%B00)，在开放平台控制台里勾选 WebDriver 登录选项：

![紫鸟开放平台——勾选 WebDriver 登录](images/ziniao_webdriver_login.png)

只需要主账号操作一次。保存后子账号就能通过 WebDriver 登录，回到 Vibe Seller 点击「刷新」即可绑上店铺。

</details>

<details markdown="1" id="ziniao-two-step-verification"><summary><b>紫鸟账号每次都要二步验证：怎么关闭</b></summary>

报错原话是「当前登录的账号要求进行二步验证」（状态码 -10003）。自动化登录过不了二步验证，自己手动登录、验证一次也没用：Vibe Seller 下次启动紫鸟还会被要求。办法是关掉这个账号的登录二步验证，再回到任务点「重试」。

**员工账号**（Vibe Seller 一般用员工账号登录）：由主账号，或有「成员管理」权限的管理员操作：

1. 紫鸟里点【管理】，进入管理后台；
2. 打开【登录控制】—【成员登录控制】；
3. 找到 Vibe Seller 用的那个成员，点【变更登录限制】；
4. 关闭「登录二步验证」，点【保存】。

详见紫鸟帮助：[成员登录控制](https://www.ziniao.com/help/docs/team/member-login-control)。紫鸟官方也建议专门建一个自动化用的员工账号（如「自动化_Robot」），只给它店铺的查看权限，不开登录验证。

<details markdown="1"><summary>用的是 BOSS 账号？</summary>

1. 用 BOSS 账号登录紫鸟，点左上角头像 →「账号设置」；
2. 在「BOSS账号登录保护」里关闭「二步验证」。

「新终端登录保护」「异地登录保护」开着时，换新电脑或在外省登录仍可能要手机验证；「终端90天未登录」和「周期性认证」关不掉。详见紫鸟帮助：[登录保护](https://www.ziniao.com/help/docs/ziniao_account/ziniao-login-protection)。

</details>

</details>

<details markdown="1" id="报错检测到您在新终端登录"><summary><b>报错：「检测到您在新终端登录」</b></summary>

紫鸟发现这台电脑是新设备，要人工批准一次，AI 和保存的密码都过不了这一步：

1. **完全退出紫鸟**：在任务栏（Mac 是菜单栏 / 程序坞）右键紫鸟图标，选择退出（包括托盘/后台进程）；
2. **自己双击打开紫鸟**：这样打开的是平时手动用的紫鸟，而不是 Vibe Seller 启动的那个；
3. **手动登录同一个账号**：按提示提交新设备审批，让主账号（BOSS）在紫鸟后台批准；
4. **回到 Vibe Seller**：绑定时点「刷新」；任务里点「重试」，或在任务下方回复让 AI 接着做。

为什么要先退出：Vibe Seller 用自动化方式打开的紫鸟一直占着，同一台电脑只能开一个紫鸟，不退出就打不开、也找不到登录入口。

如果报的是「当前登录的账号要求进行二步验证」，手动登录解决不了，见[紫鸟账号每次都要二步验证：怎么关闭](#ziniao-two-step-verification)。

</details>

| 界面提示 | 含义 / 怎么办 |
|---|---|
| 此账号未开通 WebDriver 权限。 | 主账号还没给子账号开通 WebDriver 登录。见上面[「无权限通过 webdriver 登录」](#报错无权限通过-webdriver-登录)。 |
| 当前登录的账号要求进行二步验证 | 这个账号开着登录二步验证，自动化过不去。见上面[「紫鸟账号每次都要二步验证：怎么关闭」](#ziniao-two-step-verification)。 |
| 系统检测到您在新终端登录，请人工打开紫鸟进行登录验证后回到本系统重试。 | 紫鸟的新设备检测，需要人工批准一次。见上面[「检测到您在新终端登录」](#报错检测到您在新终端登录)。 |
| 紫鸟未运行或未处于 WebDriver 模式。 | WSL 上需要运行启动器。见 [WSL：让紫鸟进入开发者模式](ziniao.md#windowswsl让紫鸟进入开发者模式ziniao_webdriverbat)。 |
| 紫鸟未运行，请在 Windows 上下载并运行 ziniao_webdriver.bat，然后重试。 | 同上：双击运行 `ziniao_webdriver.bat` 后重试。 |
| 无法启动紫鸟，请在 Windows 上下载并运行 ziniao_webdriver.bat。 | 同上。 |
| Could not find ziniao.exe. …（Windows） | Vibe Seller 没找到紫鸟的安装位置。从桌面快捷方式手动打开一次紫鸟，再重试；还不行就把紫鸟重装到默认目录。 |
