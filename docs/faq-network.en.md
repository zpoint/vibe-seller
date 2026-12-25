---
description: Proxy and network — whether you need a proxy or VPN, what the proxy messages in a task mean, whether Zhanfu and other browsers need a proxy, and whether to set environment variables.
---

# Proxy & Network

<details markdown="1" id="need-proxy">
<summary><b>Do I have to use a proxy?</b></summary>

Not necessarily. It depends on the AI model you pick:

- DeepSeek, Qwen, GLM, Kimi, MiniMax, MiMo and the like connect directly, **no
  proxy needed**;
- Claude, GPT and Gemini cannot be reached directly from mainland China and need
  a proxy.

For the AI model, Vibe Seller connects directly first, and uses a proxy already on
this computer only when the direct connection fails or is region-blocked.

</details>

<details markdown="1" id="vpn">
<summary><b>Do I have to turn my VPN off?</b></summary>

No, keep using it. If your proxy software captures everything (global or TUN
mode), every connection goes through it; that is the proxy software's doing.

- With a model from a Chinese provider (DeepSeek and others), if tasks cannot
  connect while the VPN is on, switch the proxy software to rule mode so that
  Chinese sites go direct, or turn the system proxy off;
- With Claude, GPT or Gemini in mainland China, keep the proxy on.

The address a store platform sees is a separate matter: a Chrome store without its
own proxy follows this computer's system proxy, so switching a VPN on or off can
change where the platform sees you signing in from. Keep the network stable while
store tasks run.

</details>

<details markdown="1" id="change-proxy">
<summary><b>Where do I change the proxy settings?</b></summary>

It depends on which proxy you mean:

- **The proxy used to reach the AI model**: Vibe Seller has no setting for it, and
  nothing needs changing. To take another route, switch node or use rule mode in
  your proxy software (Clash, for example), or turn the system proxy off.
- **A store browser's proxy**: Chrome stores only. Edit the store, tick **Use
  proxy** and fill in **Proxy Server**. Ziniao, Zhanfu and similar browsers have
  their proxy set in their own software.

</details>

<details markdown="1" id="env-vars">
<summary><b>Do I need to set proxy environment variables?</b></summary>

Not for normal use. On Windows or macOS, turn on the system proxy in your proxy
software; Vibe Seller picks it up.

Only when the install command itself hangs do you need to set one for that run,
see [Installation](install.md).

</details>

<details markdown="1" id="proxy-messages">
<summary><b>A task shows a message about a proxy. What does it mean?</b></summary>

| Message | Meaning | What to do |
|---|---|---|
| `Proxy … is not used for the model connection` | The AI model is connected directly | Nothing; the task runs as usual (shown by v0.4.5 and earlier) |
| `Model calls go through proxy …` | The AI model is connected through your proxy | Nothing; the task runs as usual (shown by v0.4.5 and earlier) |
| `Proxy … refuses connections, so the agent connects directly instead` | A proxy is set on this computer but its software is not running | Start the proxy software, or switch the proxy setting off if you no longer use it |

**Not sure what it means? That is fine.** These messages only say which way the
connection to the AI model goes; they are not errors. If tasks run, do nothing.
If they don't and you use a model from a Chinese provider, switch off the system
proxy in your proxy software and run again.

The proxy in these messages is for **connecting to the AI model**. It is not the
browser proxy in a Chrome store's edit form.

</details>

<details markdown="1" id="antidetect-browser-proxy">
<summary><b>Do Zhanfu (or Ziniao and other) browsers need a proxy?</b></summary>

Vibe Seller needs no proxy to control them; they talk to each other on the same
computer.

A proxy message in a task is about the network used to **reach the AI model**,
whatever the browser. The address the store itself uses to reach the platform
still follows your settings in the browser software.

</details>
