<details markdown="1" id="报错无权限通过-webdriver-登录"><summary><b>报错：「无权限通过 webdriver 登录」</b></summary>

原因是主账号（BOSS）还没有给子账号开通 WebDriver 登录权限。从紫鸟首页进开放平台：「紫鸟生态」右侧点「查看全部」，再点「紫鸟开放平台」。

![紫鸟首页：「紫鸟生态」→「查看全部」](images/ziniao_open_platform_entry_home.png)

![「发现」页：「紫鸟开放平台」](images/ziniao_open_platform_entry_discover.png)

进去后按照[紫鸟官方指南](https://open.ziniao.com/docSupport?docId=99#%E7%AC%AC%E4%B8%80%E6%AD%A5%EF%BC%9A%E7%99%BB%E5%BD%95%E5%BC%80%E6%94%BE%E5%B9%B3%E5%8F%B0%E6%8E%A7%E5%88%B6%E5%8F%B00)，在开放平台控制台里勾选 WebDriver 登录选项：

![紫鸟开放平台——勾选 WebDriver 登录](images/ziniao_webdriver_login.png)

只需要主账号操作一次。保存后子账号就能通过 WebDriver 登录，回到 Vibe Seller 点击「刷新」即可绑上店铺。

</details>

<details markdown="1" id="报错检测到您在新终端登录"><summary><b>报错：「检测到您在新终端登录」，或账号要求二次验证</b></summary>

客户端要求有人亲手登录、验证一次（新设备批准、二次验证、重新登录），AI 和保存的密码都过不了这一步。任务页会显示「账号需要二次验证或重新登录」的卡片。以紫鸟为例：

1. **完全退出紫鸟**：在任务栏（Mac 是菜单栏 / 程序坞）右键紫鸟图标，选择退出（包括托盘/后台进程）；
2. **自己双击打开紫鸟**：这样打开的是平时手动用的紫鸟，而不是 Vibe Seller 启动的那个；
3. **手动登录同一个账号，完成验证**：新设备按提示提交审批并让主账号（BOSS）在紫鸟后台批准；二次验证按提示输入验证码；
4. **回到 Vibe Seller**：绑定时点「刷新」；任务里点「重试」，或在任务下方回复让 AI 接着做。

为什么要先退出：Vibe Seller 用自动化方式打开的紫鸟一直占着，同一台电脑只能开一个紫鸟，不退出就打不开、也找不到登录入口。其他客户端（比如比特浏览器）也是同样的步骤。

</details>

| 界面提示 | 含义 / 怎么办 |
|---|---|
| 此账号未开通 WebDriver 权限。 | 主账号还没给子账号开通 WebDriver 登录。见上面[「无权限通过 webdriver 登录」](#报错无权限通过-webdriver-登录)。 |
| 系统检测到您在新终端登录，请人工打开紫鸟进行登录验证后回到本系统重试。 | 紫鸟的新设备检测，需要人工批准一次。见上面[「检测到您在新终端登录」](#报错检测到您在新终端登录)。 |
| 紫鸟未运行或未处于 WebDriver 模式。 | WSL 上需要运行启动器。见 [WSL：让紫鸟进入开发者模式](ziniao.md#windowswsl让紫鸟进入开发者模式ziniao_webdriverbat)。 |
| 紫鸟未运行，请在 Windows 上下载并运行 ziniao_webdriver.bat，然后重试。 | 同上：双击运行 `ziniao_webdriver.bat` 后重试。 |
| 无法启动紫鸟，请在 Windows 上下载并运行 ziniao_webdriver.bat。 | 同上。 |
| Could not find ziniao.exe. …（Windows） | Vibe Seller 没找到紫鸟的安装位置。从桌面快捷方式手动打开一次紫鸟，再重试；还不行就把紫鸟重装到默认目录。 |
