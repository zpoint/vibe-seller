---
description: Proxy and network — whether reaching the AI model needs a proxy or VPN, whether to set environment variables, and what to do when a task says the proxy refuses connections.
---

# Proxy & Network

<details markdown="1" id="need-proxy">
<summary><b>Do I need a proxy to reach the AI model? Can I keep my VPN on?</b></summary>

It depends on the model you chose:

- **DeepSeek, Qwen, GLM, Kimi, MiniMax, MiMo and similar**: connected directly, no proxy
  needed. They work with a VPN on too; if the model cannot be reached, use rule mode in your
  proxy software or turn the system proxy off and try again.
- **Claude, GPT, Gemini and similar**: from mainland China, keep a proxy on.

Vibe Seller connects directly first and uses the proxy already on this computer only when that
fails, so there is no separate setting and no environment variable to set. To take another
route, change it in your proxy software. If the install command hangs, see
[Install](install.md).

A store browser's proxy is a separate matter, see
[Which browser should a store use?](faq-platforms.md#which-browser).

</details>

<details markdown="1" id="proxy-messages">
<summary><b>A task says “Proxy … refuses connections”. What now?</b></summary>

A proxy is set on this computer but its software is not running. Start the proxy
software and run the task again; if you no longer use a proxy, turn it off in the
system settings.

</details>
