---
description: HubStudio 接入 Vibe Seller 的一页说明：下载安装、开通带 API 权限的套餐、绑定时要填的 APP ID / APP Secret / 团队ID、一台机器只支持一个账号，以及常见提示和报错怎么处理。
---

# HubStudio：配置指南

HubStudio 是一款防关联浏览器（[官网](https://www.hubstudio.cn/)）。绑定后，Vibe Seller 会通过它的本地接口打开环境，再用 CDP 控制店铺页面执行任务。

**HubStudio 后端支持 Windows、macOS，也支持 WSL**。

不用 HubStudio 的话，这一页可以跳过。Vibe Seller 还支持其他浏览器，见 [浏览器](browsers.md)。

## 下载与安装

1. 打开官网 [下载页](https://www.hubstudio.cn/download)，下载对应系统的客户端（Windows / Mac）并安装。
2. 安装后至少手动启动并登录一次，确认账号正常、能看到你的环境列表。

## 套餐与 API 权限

HubStudio 的本地接口（API）只对付费团队开放：免费版每天能打开 20 次环境、但**没有 API 权限**；VIP 及以上套餐包含 API（每天 500 次以上打开）和 1 个 API 坐席。

升级方法：客户端左下角「升级」，或顶部菜单 **「费用」→「团队账户」→「升级套餐」**，支持支付宝 / 微信 / 余额支付。

## 绑定时要填什么

新建店铺时浏览器后端选「HubStudio」，和紫鸟在同一个表单里绑定：

![新建店铺选择 HubStudio](images/hubstudio_form_zh.png)

1. 点账号栏右侧的「+」，填写三项并保存：

![HubStudio 凭证表单](images/hubstudio_credentials_zh.png)

| 字段 | 是什么 | 在哪里取 |
|---|---|---|
| APP ID | 团队的 API 应用标识 | 客户端顶部导航 **「开发者中心」→「浏览器&云手机API」**，Local API 区域 |
| APP Secret | 对应的应用密钥 | 同上，点复制图标获取 |
| 团队ID | 要操作的团队编码 | 点客户端 **右上角头像 →「用户中心」→「团队信息」** |

2. 保存后，Vibe Seller 会自动加载这个团队能看到的环境列表。客户端登录过期时，会用这里保存的三项**自动重新登录**，任务不会因为「没登录」而中断——所以填的是 API 凭证，不需要也不应该填账号密码。
3. 在「选择店铺...」里挑出这家店对应的环境，点「创建」。

!!! warning "店铺要用 Chrome 内核"

    环境的浏览器内核要选 **ChroBrowser**（Chrome 内核）：FireBrowser（火狐内核）的环境任务打不开。创建或编辑环境时在「浏览器」一栏设置，见 [店铺要用 Chrome 内核](browsers.md#店铺要用-chrome-内核)。

## 一台机器只支持一个账号

和悦互联一样，Vibe Seller 一台机器只保存一个 HubStudio 团队的凭证，所以账号栏**只有一个「+」**，没有编辑 / 删除——再点「+」填一份新凭证，就会**覆盖**原来那份。

如果这台机器上已经绑了 HubStudio 店铺，直接加新凭证会被拦下。要换团队：先在「设置 → 店铺」里删掉所有 HubStudio 店铺，再点「+」添加新凭证、重新绑定店铺。

## 常见提示 / 报错

<details id="free-plan">
<summary>提示本地 API 需要付费套餐</summary>

团队的套餐不含 API 权限（免费版就没有）。在客户端「费用」→「团队账户」升级到 VIP 或以上后重试。
</details>

<details id="not-logged-in">
<summary>提示未登录，或自动登录没有成功</summary>

核对「+」里保存的 APP ID / APP Secret / 团队ID 三项是否和客户端里的一致（取法见上面「绑定时要填什么」的表），改完点「刷新」。也可以打开 HubStudio 客户端手动登录一次再试。
</details>

<details id="cannot-start">
<summary>提示无法启动 HubStudio 客户端</summary>

先手动打开 HubStudio；如果装在非常规位置，在设置里保存客户端路径，再点「刷新」。
</details>

<details id="closed-mid-task">
<summary>任务进行中关掉了 HubStudio</summary>

不用处理：下次用到浏览器时会自动重开客户端、打开环境并恢复连接。
</details>

<details id="hand-opened">
<summary>手动在客户端里打开过环境</summary>

任务会直接接管这个已经打开的窗口，不用重新打开，也不会把它关掉重开。
</details>

<details id="daily-opens">
<summary>环境突然打不开了，客户端提示打开次数不足</summary>

套餐的每日打开次数用完了（VIP 是每天 500 次）。第二天自动恢复；经常不够用的话，在客户端「费用」→「团队账户」→「更改套餐」增加次数。
</details>

<details id="firefox-kernel">
<summary>提示环境用的不是 Chrome 内核</summary>

这个环境在 HubStudio 里用的是 FireBrowser（火狐内核）。在客户端里编辑该环境，把「浏览器」切换为 ChroBrowser，再重试。
</details>

<details id="one-account">
<summary>想换一个 HubStudio 团队</summary>

见上面「一台机器只支持一个账号」：先删除所有 HubStudio 店铺，再添加新凭证。
</details>

<details id="where-credentials">
<summary>凭据存在哪里</summary>

APP ID、APP Secret 和团队ID 保存在你本地的 `~/.vibe-seller/data/vibe_seller.db`（SQLite）。APP Secret 加密存储，只在自动登录那一刻才在内存里解密；接口不会把它返回给前端。因为一台机器只保存一份 HubStudio 凭证，这套凭证由所有 HubStudio 店铺共用。
</details>

| 界面提示 | 含义 / 怎么办 |
|---|---|
| 客户端未登录，自动登录也没成功。请在设置里核对 HubStudio 的 APP ID / APP Secret / 团队ID（客户端「开发者中心」→「浏览器&云手机API」取前两项，「用户中心」→「团队信息」取团队ID），或打开 HubStudio 客户端登录后再点「刷新」。 | 登录过期且自动登录失败。核对三项凭证，或手动登录一次。 |
| 客户端未登录，自动登录也没成功。请核对 HubStudio 的 APP ID / APP Secret / 团队ID（客户端「开发者中心」→「浏览器&云手机API」取前两项，「用户中心」→「团队信息」取团队ID），或打开 HubStudio 客户端登录后再点「重试」。 | 同上（任务里的提示）。 |
| HubStudio 的本地 API 需要付费套餐：在客户端「费用」→「团队账户」升级 VIP 或以上（含 API 权限与 API 坐席）后重试。 | 团队套餐不含 API。升级后重试。 |
| 没能自动打开HubStudio客户端——请先手动打开（或确认已安装），再点「刷新」。 | 手动打开客户端，或保存正确的客户端路径。 |
| HubStudio客户端没有在运行。请在本机启动HubStudio客户端，然后点「重试」。 | 同上（任务里的提示）。 |
| HubStudio客户端的本地接口需要付费套餐。请给HubStudio账号开通带接口权限的套餐，然后点「重试」。 | 同上（任务里的提示）。 |
| HubStudio客户端里找不到这个店铺。请确认这个店铺还在HubStudio客户端里、当前登录的账号能看到它，然后点「重试」。 | 确认环境还在、当前团队能看到它。 |
| HubStudio客户端打开了这个店铺，但提示现在用不了。请到HubStudio客户端里查看这个店铺的状态，处理好后点「重试」。 | 查看环境状态（比如打开次数用完），处理好后重试。 |
| 这个店铺在HubStudio客户端里用的不是 Chrome 内核，没法自动化。请在HubStudio客户端里把该店铺的内核切换为 Chrome，然后点「重试」。 | 把环境的浏览器切成 ChroBrowser。 |
| 这个浏览器不支持当前系统。 | HubStudio 后端支持 Windows、macOS，也支持 WSL。 |
