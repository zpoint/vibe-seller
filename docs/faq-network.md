---
description: 代理与网络：要不要挂代理或 VPN、任务里的代理提示是什么意思、用站斧等浏览器需不需要代理、要不要设置环境变量。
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

<details markdown="1" id="change-proxy">
<summary><b>在哪里修改代理设置？</b></summary>

先看你要改的是哪一种：

- **连接 AI 模型的代理**：Vibe Seller 里没有这个设置，也不需要改。想换线路，在代理软件
  （如 Clash）里切换节点、改用规则模式，或关掉系统代理。
- **店铺浏览器的代理**：只有 Chrome 店铺有。编辑店铺，勾选「使用代理」，填写「代理
  服务器」。紫鸟、站斧等浏览器的代理在它们自己的软件里设置。

</details>

<details markdown="1" id="env-vars">
<summary><b>需要设置代理环境变量吗？</b></summary>

日常使用不需要。在 Windows 或 macOS 上，在代理软件里开启系统代理即可，Vibe Seller 会自己识别。

只有安装命令本身卡住时才需要临时设置，见[安装](install.md)。

</details>

<details markdown="1" id="proxy-messages">
<summary><b>任务里出现代理相关的英文提示，是什么意思？</b></summary>

| 提示 | 意思 | 要做什么 |
|---|---|---|
| `Proxy … is not used for the model connection` | AI 模型改为直接连接 | 不用处理，任务照常运行（v0.4.5 及更早版本会显示） |
| `Model calls go through proxy …` | AI 模型经你的代理连接 | 不用处理，任务照常运行（v0.4.5 及更早版本会显示） |
| `Proxy … refuses connections, so the agent connects directly instead` | 电脑上设置了代理，但代理软件没在运行 | 打开代理软件；不再使用代理的话，在系统里关掉代理设置 |

**看不懂也没关系**：这些提示说的只是“连接 AI 模型时网络走哪条路”，不是报错。任务能正常
运行就什么都不用做。任务跑不起来、用的又是国内模型时，把代理软件的系统代理关掉再运行
一次。

提示里说的代理是**连接 AI 模型**用的，和 Chrome 店铺编辑表单里的浏览器代理是两回事。

</details>

<details markdown="1" id="antidetect-browser-proxy">
<summary><b>用站斧（或紫鸟等）浏览器需要代理吗？</b></summary>

Vibe Seller 控制这些浏览器不需要代理，它们和 Vibe Seller 在同一台电脑上直接通信。

任务里看到代理提示，说的是**连接 AI 模型**的网络，和用哪个浏览器无关。店铺本身用什么
网络地址访问平台，仍然按你在浏览器软件里的设置。

</details>
