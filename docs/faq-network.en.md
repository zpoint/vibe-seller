---
description: Proxy and network — whether you need a proxy or VPN, what the proxy address is and where to find it, what to do when a task says the proxy refuses connections, whether Zhanfu and other browsers need a proxy, and whether to set environment variables.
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

<details markdown="1" id="proxy-address">
<summary><b>What is the proxy address, and where do I find it?</b></summary>

Most of the time you do not need one, so there is nothing to look for. Go by how you
normally open the store's seller center, in this order:

1. **In Ziniao or another fingerprint (anti-detect) browser**: choose that browser when you
   create the store. It uses the proxy already set up there; there is nothing to fill in here.
2. **In the ordinary browser on your computer, with no proxy set up for it**: choose Chrome
   and leave the proxy empty. The same goes if you bought a VPN: a Chrome store follows this
   computer's network.
3. **In an ordinary browser with a proxy set up for this store**: choose Chrome and enter the
   proxy address you normally use:
    - **From a proxy provider**: in the provider's console or your purchase details; it has a
      host and port, sometimes a username and password too;
    - **From proxy software on this computer** (Clash, for example): the address is
      `http://127.0.0.1:port`, with the port shown in the software's settings.

The store's platform does not provide a proxy address.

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

Not sure whether a store needs a proxy? See
[Which browser should a store use?](faq-platforms.md#which-browser).

</details>

<details markdown="1" id="env-vars">
<summary><b>Do I need to set proxy environment variables?</b></summary>

Not for normal use. On Windows or macOS, turn on the system proxy in your proxy
software; Vibe Seller picks it up.

Only when the install command itself hangs do you need to set one for that run,
see [Installation](install.md).

</details>

<details markdown="1" id="proxy-messages">
<summary><b>A task says “Proxy … refuses connections”. What now?</b></summary>

A proxy is set on this computer but its software is not running. Start the proxy
software and run the task again; if you no longer use a proxy, turn it off in the
system settings.

</details>

<details markdown="1" id="antidetect-browser-proxy">
<summary><b>Do Zhanfu (or Ziniao and other) browsers need a proxy?</b></summary>

Vibe Seller needs no proxy to control them; they talk to each other on the same
computer.

The address a store uses to reach the platform follows your settings in the browser
software. Whether the AI model needs a proxy is a separate matter, see
[Do I have to use a proxy?](#need-proxy)

</details>
