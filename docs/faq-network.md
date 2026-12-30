---
description: 代理与网络：连接 AI 模型要不要挂代理或 VPN、要不要设置环境变量、任务提示代理连不上怎么办。
---

# 代理与网络

<details markdown="1" id="need-proxy">
<summary><b>连接 AI 模型必须用代理吗？能开 VPN 吗？</b></summary>

看你选的模型：

- **DeepSeek、通义千问、智谱 GLM、Kimi、MiniMax、MiMo 等**：直接连接，不需要代理。开着 VPN
  也能用；连不上时，把代理软件切到“规则模式”，或关掉系统代理再试。
- **Claude、GPT、Gemini 等**：在中国大陆需要开着代理。

Vibe Seller 优先直接连接，不通时才走电脑上已有的代理，所以没有单独的设置，也不用设环境变量。
换线路在代理软件里操作。安装命令卡住时见[安装](install.md)。

店铺浏览器的代理是另一回事，见[店铺该用哪个浏览器？](faq-platforms.md#which-browser)。

</details>

<details markdown="1" id="proxy-messages">
<summary><b>任务提示代理连不上（Proxy … refuses connections），怎么办？</b></summary>

电脑上设置了代理，但代理软件没有运行。打开代理软件，再运行一次任务；不再使用代理的话，
在系统设置里关掉代理。

</details>
