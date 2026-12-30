---
title: "Chrome 浏览器 AI 自动化：配置指南"
description: Chrome 接入 Vibe Seller 的一页说明：内置浏览器无需安装、什么时候选它、新建店铺与代理设置、第一次登录（验证码和 Passkey 由你完成）、档案在哪里怎么重置，以及常见提示和报错。
---

# Chrome：配置指南

Chrome 是 Vibe Seller 内置的普通浏览器，用的是 Vibe Seller 自带的 Chromium，任务需要时由 Vibe Seller 自己启动。不用安装任何软件，也不用注册账号，它不会动你电脑上平时用的 Chrome。

**Chrome 支持 Windows、macOS、Linux，也支持 WSL**（在 WSL 里显示浏览器窗口需要 WSLg）。

没有用 Chrome 店铺？这一页可以跳过。Vibe Seller 支持的其他浏览器见 [浏览器](browsers.md)。

## 什么时候选 Chrome

- 单店自用，或者只跑公开网页（搜索、物流查询、供应商网站），不想多装一个浏览器时选它。
- 每个 Chrome 店铺有自己的档案，登录状态只在自家店铺里用，任务之间保留；多个 Chrome 店铺可以同时运行，没有「一台机器一个账号」的限制。
- Chrome **不提供按店铺的浏览器指纹隔离和 IP 隔离**：同一台电脑上的 Chrome 店铺，网站看到的是同一个浏览器环境和同一个网络出口，除非你给店铺单独设置代理。在一台电脑上管理多个卖家账号、需要防关联时，选防关联浏览器，见[选哪个浏览器后端](browsers.md#选哪个浏览器后端)。
- Chrome 店铺只有一个浏览器，没有 Chrome 辅助浏览器，见[店铺浏览器与辅助浏览器](browsers.md#店铺浏览器与辅助浏览器)。

## 新建 Chrome 店铺

1. 在首页左侧栏点「+ 新建店铺」，填「店铺名称」；
2. 「浏览器后端」下拉里选「Chrome」（默认就是它）；
3. 需要走代理时勾选「使用代理」，填「代理服务器」和「代理绕过」；不需要就跳过，浏览器跟随这台电脑的系统代理；
4. 点「创建」。

平时用指纹浏览器打开店铺的，新建店铺时直接选那个浏览器，不用在这里填代理。拿不准时见[店铺该用哪个浏览器？](faq-platforms.md#which-browser)。

代理怎么填：

- 「代理服务器」：**平时没有专门设过代理的，留空就行，买了 VPN 也不用去找代理地址**。设过的，填同一个地址，写成 `http://127.0.0.1:7890` 这样；也支持 `socks5://主机:端口`，要账号密码时写成 `http://用户名:密码@主机:端口`；
- 「代理绕过」填不走代理的网址，用逗号隔开，例如 `.amazon.com,.google.com`。

建好后，AI 在这家店铺执行任务时会自动打开浏览器，不需要你手动打开。要改代理：在「设置 → 店铺」里点这家店的「编辑」。「浏览器后端」建好后不能改，要换就新建一个店铺。

## 第一次登录

Chrome 店铺的档案会记住登录状态，但第一次进卖家后台（或其他要登录的网站）通常要登录一次：

1. 任务走到需要登录的页面时，浏览器窗口会打开；如果页面在等你登录，或者弹出滑块、短信验证码，AI 会停下来，在任务里给你一张问题卡片；
2. 你在它打开的那个店铺浏览器窗口里自己完成这一步：输入账号和密码、拖动滑块、填短信或邮箱验证码、完成 Passkey（通行密钥）验证。浏览器里已经有的（登录状态、记住的密码）AI 会直接用；验证码和 Passkey 这类步骤它不替你做，也不会去电脑上找你的密码；
3. 登录好后回到任务里回复（比如「已登录，继续」），AI 从停下的地方接着做。

登录之后，Cookie（包括会话 Cookie）和 localStorage 都留在这份档案里：任务结束、浏览器关掉、Vibe Seller 重启之后，下次任务直接用这份登录，直到网站自己让登录过期或重新要求验证（敏感操作、长期未用之后常见）。网站再次要求验证时，按上面的步骤再完成一次即可。

!!! note "看不到浏览器窗口？"
    浏览器窗口默认会弹出。如果「设置 → 通用」里打开过「后台运行浏览器」，浏览器会在后台运行、没有窗口；需要手动登录时先把它关掉（切换时浏览器会重启，正在运行的任务可能中断）。

## 档案在哪里，怎么重置

每个 Chrome 店铺的浏览器档案存在运行 Vibe Seller 的这台电脑上：

- macOS / Linux：`~/.vibe-seller/browser_profiles/<店铺目录>/`
- Windows：`C:\Users\<用户名>\.vibe-seller\browser_profiles\<店铺目录>\`

想清空这家店的登录（换账号、从头登录一次）：在「设置 → 店铺」里删除这家店铺，再新建一个同名店铺，新店铺从一份干净的档案开始。删除对话框里勾选「同时删除本地文件」会立刻删掉这家店的知识文件和浏览器档案（用 Chrome 的店铺之后需要重新登录）。在「设置 → 店铺」里改店铺名不会丢登录，档案跟着店铺走。

## 常见提示 / 报错

<details markdown="1" id="browser-engine">
<summary><b>「Chrome browser engine … is still being downloaded」或「Executable doesn't exist」</b></summary>

浏览器引擎还没准备好。升级 Vibe Seller 后第一次启动要补下约 250 MB 的引擎，等几分钟再重试；也可以在这台电脑上运行 `vibe-seller install-browser` 立刻装好。每次启动都会自动检查并补装，日志在 `~/.vibe-seller/logs/` 下。

</details>

<details markdown="1" id="no-display">
<summary><b>Linux 服务器上启动失败：没有 XServer</b></summary>

没有桌面的 Linux 服务器没地方显示浏览器窗口，任务会报 Chrome 是在没有 XServer 的情况下以有界面方式启动（headed browser without having a XServer running）。在「设置 → 通用」打开「后台运行浏览器」再重试，或者给服务器装一个虚拟显示器（如 Xvfb）。Windows 和 macOS 上不需要这样处理。

</details>

<details markdown="1" id="window-closed">
<summary><b>任务运行中关掉了浏览器窗口</b></summary>

不用处理：下一次用到浏览器时 Vibe Seller 会自动重新打开，还是同一份档案，登录状态也在。

</details>

<details markdown="1" id="proxy">
<summary><b>勾了「使用代理」后网页打不开</b></summary>

确认「代理服务器」的地址和端口在这台电脑上能连上；需要账号密码时按 `http://用户名:密码@主机:端口` 的格式填写。不走代理就取消勾选「使用代理」，不勾选时浏览器跟随这台电脑的系统代理。改完在「设置 → 店铺」里点「编辑」保存，再重试任务。

</details>

<details markdown="1" id="wsl2-server">
<summary><b>在 WSL2 里把 Vibe Seller 当服务器跑，需要看到 Windows 上的 Chrome 窗口</b></summary>

Chrome 选项运行的是 Vibe Seller 自带的 Chromium，在 WSL2 服务里没有 WSLg 显示器，弹不出窗口。部署手册里有部署时指定的原生 Windows Chrome 后端 `winchrome`（不在新建店铺的下拉里选择）：见 [Windows + WSL2 部署指南](windows-setup.md#7-browser-automation--native-windows-chrome-winchrome-backend)（英文）。

</details>
