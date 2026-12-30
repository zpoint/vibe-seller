---
description: 代理与网络：要不要挂代理或 VPN、代理地址是什么、在哪里找、任务提示代理连不上怎么办、用站斧等浏览器需不需要代理、要不要设置环境变量。
---

# 代理与网络

<details markdown="1" id="need-proxy">
<summary><b>必须用代理吗？能不能不用？</b></summary>

不一定。取决于你选的 AI 模型：

- DeepSeek、通义千问、智谱 GLM、Kimi、MiniMax、MiMo 等模型可以直接连接，**不需要代理**；
- Claude、GPT、Gemini 这类从中国大陆无法直接访问的模型，需要代理。

连接 AI 模型时，Vibe Seller 优先直接连接；只有直接连接不通或被地区限制时，才改走这台
电脑上已有的代理。

</details>

<details markdown="1" id="vpn">
<summary><b>是不是不能开 VPN 了？</b></summary>

可以开，照常使用即可。如果代理软件设置了全局接管（全局模式或 TUN 模式），所有网络
连接都会经过它，这由代理软件决定。

- 用国内模型（DeepSeek 等）时，如果开着 VPN 任务连不上模型，把代理软件切到“规则模式”让
  国内网站直连，或关掉系统代理再试；
- 用 Claude、GPT、Gemini 等模型时，在中国大陆需要保持代理开启。

店铺后台看到的网络地址另当别论：Chrome 店铺没有单独设置代理时跟随这台电脑的系统代理，
开关 VPN 可能改变平台看到的登录地区。建议店铺任务运行时保持网络环境稳定。

</details>

<details markdown="1" id="proxy-address">
<summary><b>代理地址是什么？在哪里找？</b></summary>

多数情况下不用填，也不用去找。按顺序看你平时怎么打开店铺后台：

1. **用紫鸟等指纹浏览器（防关联浏览器）**：新建店铺时就选这个浏览器，直接使用它里面已经
   配好的代理，Vibe Seller 里不用填。
2. **用电脑上的普通浏览器，没有专门设过代理**：选 Chrome，代理留空。买了 VPN 也一样，
   Chrome 店铺会跟随这台电脑的网络。
3. **用普通浏览器，并且给这家店单独设了代理**：选 Chrome，填平时用的那个代理地址：
    - **代理服务商给的**：在服务商的后台或购买信息里，包含主机、端口，有的还有账号密码；
    - **电脑上的代理软件**（如 Clash）：地址是 `http://127.0.0.1:端口`，端口在软件的设置里看。

店铺平台不提供代理地址。

</details>

<details markdown="1" id="change-proxy">
<summary><b>在哪里修改代理设置？</b></summary>

先看你要改的是哪一种：

- **连接 AI 模型的代理**：Vibe Seller 里没有这个设置，也不需要改。想换线路，在代理软件
  （如 Clash）里切换节点、改用规则模式，或关掉系统代理。
- **店铺浏览器的代理**：只有 Chrome 店铺有。编辑店铺，勾选「使用代理」，填写「代理
  服务器」。紫鸟、站斧等浏览器的代理在它们自己的软件里设置。

不确定店铺要不要代理，见[店铺该用哪个浏览器？要不要设代理？](faq-platforms.md#which-browser)。

</details>

<details markdown="1" id="env-vars">
<summary><b>需要设置代理环境变量吗？</b></summary>

日常使用不需要。在 Windows 或 macOS 上，在代理软件里开启系统代理即可，Vibe Seller 会自己识别。

只有安装命令本身卡住时才需要临时设置，见[安装](install.md)。

</details>

<details markdown="1" id="proxy-messages">
<summary><b>任务提示代理连不上（Proxy … refuses connections），怎么办？</b></summary>

电脑上设置了代理，但代理软件没有运行。打开代理软件，再运行一次任务；不再使用代理的话，
在系统设置里关掉代理。

</details>

<details markdown="1" id="antidetect-browser-proxy">
<summary><b>用站斧（或紫鸟等）浏览器需要代理吗？</b></summary>

Vibe Seller 控制这些浏览器不需要代理，它们和 Vibe Seller 在同一台电脑上直接通信。

店铺用什么网络地址访问平台，按你在浏览器软件里的设置。连接 AI 模型要不要代理是另一回事，
见[必须用代理吗](#need-proxy)。

</details>
