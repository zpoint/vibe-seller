---
description: 远程控制：在手机或电脑的聊天软件里远程使用 Vibe Seller——接入企业微信、飞书、钉钉或 Slack 机器人，绑定账号后创建和跟进任务、查看进度、收结果和文件。
---

# 远程控制：在聊天软件里使用 Vibe Seller

远程控制让你在手机或电脑上的聊天软件里使用 Vibe Seller：给机器人发一句话，它就在
运行 Vibe Seller 的电脑上创建任务，随时告诉你进展，完成后把结果和文件发回同一个
对话。运行 Vibe Seller 的电脑保持开机即可，不需要公网地址或域名。

机器人是你在聊天软件里指挥 Vibe Seller 的方式：每个聊天软件里建一个机器人、接入
一次，团队成员绑定自己的聊天账号后，就可以在聊天里远程创建和跟进任务、查看进度、
回答任务的问题、收结果和文件。

这是**远程控制**，可以双向对话。只想把任务结果单向发到群里，用[群机器人](chat-bots.md)
就够了；三种聊天集成（远程控制、群机器人、办公套件）怎么选，见[常见问题](#chat-integrations)。

## 适用场景

远程控制就是**人不在电脑前，也能指挥那台电脑上的 Vibe Seller 干活**：你在外面用手机
或电脑上的企业微信、飞书、钉钉或 Slack，任务在运行 Vibe Seller 的电脑上照常执行。

- **在外面问一句、要个文件**：查店铺今天的营业额、导出广告报表，结果和文件直接
  发回聊天。
- **任务卡在问题上时随手回复**：点卡片上的按钮或回一条消息，任务接着往下跑。
- **不用守着网页看进度**：任务运行中主动汇报，结束、失败或需要你时马上告诉你。
- **在群里一起用**：把机器人拉进群，@ 它提问；只有绑定过的人能让它干活。

## 支持的聊天软件

每个聊天软件里创建机器人的步骤不一样，按你要用的聊天软件打开对应的页面：

| 聊天软件 | 页面 |
|---|---|
| 企业微信 | [企业微信](chat-wecom.md) |
| 飞书 / Lark | [飞书 / Lark](chat-with-bot-feishu.md) |
| 钉钉 | [钉钉](chat-dingtalk.md) |
| Slack | [Slack](chat-channel-slack.md) |

每个页面写了从创建机器人、在「设置 → 远程控制」接入到绑定账号的全部步骤，以及这个
聊天软件自己的限制（语音消息、文件大小、群里发文件等）。

开始前确认：

- 接入机器人需要 Vibe Seller 的**管理员**操作；每个要使用的人都要有自己的 Vibe Seller 账号。
- 运行 Vibe Seller 的电脑要保持开机、能上网。
- 一个机器人只接一套 Vibe Seller；同一个机器人同时接到两套，消息会被随机分走。

### 绑定码和权限 {: #chat-codes-permissions }

- 绑定码 10 分钟内有效；还没绑定的人发消息，机器人只会提示怎么绑定。
- 机器人以绑定人的身份和权限操作；在 Vibe Seller 里被停用的账号，机器人不再回复或推送。
- 换成另一个机器人（换了一套凭据）会解除这个平台上所有人的绑定，需要重新绑定。

## 使用方式

### 私聊直接说要做什么

打开和机器人的私聊，像和同事说话一样提需求，例如「看一下 acme-home 今天的营业额」
「导出今天的广告报表发给我」；也可以先发一个表格文件，再问「这个表里哪个商品收入
最高？」。

![私聊里收到机器人的回复](images/chat_feishu_works_zh.png){ width="560" }

### 任务需要你选的时候，点按钮或直接回复

问题会发到聊天里：单个单选题显示成带按钮的卡片（确认计划是「同意执行」「我要修改」），
多个问题、可多选或文字太长时发编号列表，回复编号或文字即可。

![任务提问：点卡片上的按钮选择](images/chat_dingtalk_demo_ask.png){ width="560" }

### 进展和结果自动发回同一个对话

任务运行中会主动汇报进度，完成后把结果和文件发回来；也可以随时问它「查到哪了？」。

![任务完成：结果和报表文件发回同一个对话](images/chat_dingtalk_demo_results.png){ width="560" }

### 在群里使用

把机器人拉进群，每条消息 @ 它。只有绑定过的人能让它干活；回复和结果群里所有人都能
看到，敏感数据请私聊。

![群里 @ 机器人提问](images/chat_dingtalk_demo_group.png){ width="560" }

## 常见问题

<!-- include chat-integrations.md -->

<details markdown="1"><summary><b>多久汇报一次？</b></summary>

前三次大约每 2 分钟一次，之后每 5 分钟一次（新开任务后重新从 2 分钟起）。你正在
和它聊天时暂缓汇报，安静 2 分钟后补发一条当前进展；结果、失败和需要你回答的问题
立即发送。

</details>

<details markdown="1"><summary><b>能查哪些任务？定时任务呢？</b></summary>

问「我的任务怎么样了」，它会列出这个机器人上你的任务（群里只列本群提的）。任务
结束、失败或需要你时它会主动告诉你，在网页上重新运行的也一样。定时任务可以在
聊天里创建和触发，但**执行结果不会主动推送**，想看时直接问它。

</details>

<details markdown="1"><summary><b>按钮和回答的规则</b></summary>

单个单选题显示为按钮卡片，多个问题、可多选或文字太长时发编号列表。只有任务发起人
能点按钮，点过一次或问题已回答后卡片失效；直接打字回复始终可以。

</details>

<details markdown="1"><summary><b>机器人回复「这次没有处理成功，请再发一次」或「任务失败了」</b></summary>

- **「这次没有处理成功，请再发一次。」**：聊天助手这一轮没处理成功（比如模型暂时
  不可用），不是任务执行失败。再发一次即可；如果反复出现，检查「设置 → AI」里的
  模型配置（见[配置 AI 模型](llm-keys.md)）。
- **「任务失败了。……」**：任务本身执行失败，下面会带上失败原因；这条消息不是接入
  问题。详情和重试在 Vibe Seller 的任务页面里。

</details>

<details markdown="1" id="chat-credentials-rejected"><summary><b>提示「聊天平台没有接受这组凭据」</b></summary>

1. 回到该聊天软件的开发者后台，按平台页面重新复制凭据，确认没有多复制空格：[企业微信](chat-wecom.md) · [飞书](chat-with-bot-feishu.md) · [钉钉](chat-dingtalk.md) · [Slack](chat-channel-slack.md)。
2. 在「设置 → 远程控制」对应一行点「修改」，粘贴新复制的凭据，点「保存并连接」。
3. 还是不行，确认应用还在、没有被删除（删除后只能重新创建应用并接入），应用已经发布，凭据属于当前启用的那个机器人（Slack 还要确认两个 Token 没有填反）。

</details>

<details markdown="1" id="chat-connection-limit"><summary><b>提示「这个机器人可用的连接数已达平台上限」</b></summary>

同一个机器人在平台上同时能建立的连接数有限。停掉其他正在使用这个机器人的程序
（比如另一台电脑上的 Vibe Seller，或别的接入了同一个机器人的工具），回到
「设置 → 远程控制」点「重新连接」。

</details>

<details markdown="1" id="chat-bot-not-enabled"><summary><b>提示「这个应用还没有开启机器人能力」</b></summary>

在聊天软件的开发者后台给这个应用开启机器人能力并发布新版本，然后回到
「设置 → 远程控制」点「重新连接」。飞书的步骤见[飞书](chat-with-bot-feishu.md)。

</details>

<details markdown="1" id="chat-replaced"><summary><b>状态是「已停止」，提示另一个程序建立了连接</b></summary>

一个机器人同时只能连一个程序。另一个程序（另一台电脑上的 Vibe Seller，或别的工具）
也用这个机器人连上了，所以这里被断开了。停掉另一个程序，回到「设置 → 远程控制」
点「重新连接」；以后只让一个程序用这个机器人。

</details>

<details markdown="1" id="chat-socket-mode-off"><summary><b>提示「这个 Slack 应用还没有打开 Socket Mode」</b></summary>

在 Slack 应用的设置里找到 **Socket Mode** 并打开，然后回到「设置 → 远程控制」
点「重新连接」。按[Slack 页面](chat-channel-slack.md)粘贴的清单已经打开了 Socket
Mode；如果手动改过设置，重新粘贴一次清单或手动打开即可。

</details>

<details markdown="1" id="chat-send-permission-denied"><summary><b>提示「聊天平台拒绝了机器人发送消息（缺少发消息权限）」</b></summary>

机器人已经收到你的消息、也在执行，但聊天平台不允许它发回复，所以聊天里看不到回复；
「设置 → 远程控制」这一行仍显示「已连接」，同时在下面显示这条提示和「查看解决办法」：

![「已连接」这一行显示：聊天平台拒绝了机器人发送消息（缺少发消息权限），旁边是「查看解决办法」](images/chat_channels_send_permission_denied_zh.png)

按平台补上发消息权限，改好后给机器人发一句
话，下一条回复发出去后，这一行的提示会自动消失：

- **飞书**：开放平台「权限管理」添加「以应用身份发消息」（`im:message:send_as_bot`），
  需要发布时发布新版本。
- **钉钉**：开放平台「权限管理」确认开通「企业内机器人发消息权限」
  （`qyapi_robot_sendmsg`）。
- **企业微信**：确认智能机器人已启用并可以发消息；检查机器人配置后让机器人重连一次。
- **Slack**：在 Slack 应用的 **OAuth & Permissions** 里确认有 `chat:write`，改过权限后
  重新 **Install to Workspace**，再把新的 Bot Token 填到「设置 → 远程控制」保存。

各平台的步骤见[企业微信](chat-wecom.md) · [飞书](chat-with-bot-feishu.md) · [钉钉](chat-dingtalk.md) · [Slack](chat-channel-slack.md)。

</details>

<details markdown="1" id="chat-network-unreachable"><summary><b>状态显示「重连中」，提示连接中断</b></summary>

Vibe Seller 连不上聊天平台，正在自动重试。按下面的顺序检查：

![状态显示「重连中」，并提示检查网络和代理](images/chat_channels_retrying_zh.png)

1. 确认运行 Vibe Seller 的这台电脑能上网（随便打开一个网页试试）。
2. 用了代理或 VPN（Clash、V2Ray 等）的，确认代理正在运行、节点可用，并且 Vibe Seller 走的是
   这个代理；代理停掉或节点失效时，聊天平台会连不上。
3. 公司网络或平台本身限制了外网访问时，换个网络或之后再看；网络恢复后 Vibe Seller 会
   自动重新连上，不需要重新接入。
4. 一直停在「重连中」：重启 Vibe Seller。如果重启后这一行变成「已停止」并给出提示，按那条
   提示处理。

</details>

<details markdown="1" id="chat-action-failed"><summary><b>保存、绑定或解除绑定没有成功</b></summary>

1. 确认 Vibe Seller 正在运行、网络正常，刷新页面后重试。
2. 保存凭据时，确认每个输入框都填了值，而且是从平台后台原样复制的（没有多余空格）。
3. 解除绑定时如果提示找不到这条绑定，刷新页面再看一次——对方可能已经被解除，或在别处修改过。
4. 还是不行，看对应聊天软件页面上的平台限制和说明，或者稍后再试。

</details>

<details markdown="1" id="chat-limit-reached"><summary><b>提示「同时聊天的人数已达上限」</b></summary>

最多同时处理 10 个聊天，稍后再发一次即可。任务的结果和进展推送不受影响。

</details>

<details markdown="1" id="chat-code-not-working"><summary><b>机器人回复「你还没有绑定账号……」</b></summary>

发消息的这个聊天账号还没有绑定 Vibe Seller。每个要使用的人都要自己绑定一次：

![机器人提示还没有绑定账号（飞书私聊示例）](images/chat_feishu_not_linked_zh.png)

1. 在「设置 → 远程控制」对应聊天软件一行点「绑定我的账号」，得到绑定码。
2. 在聊天软件里**私聊**机器人，把绑定码发给它（10 分钟内有效；发在群里不会绑定，Slack 里发到频道的绑定码会立即作废）。
3. 收到「绑定成功」后，这一行会显示已绑定的账号，再发消息就可以使用了。

确认发的是当前这一行机器人的私聊：同一个聊天软件里有两个机器人时，绑定码只对这个机器人有效。

</details>

<details markdown="1" id="chat-ai-profile-unusable"><summary><b>机器人回复「API 认证失败，请在「设置 → AI」检查或更换 API 密钥」或其他 AI 服务错误</b></summary>

这是 AI 模型用不了，不是机器人接入或任务本身的问题。机器人会直接把原因和处理办法发出来：

![AI 密钥不可用时机器人给出的提示（飞书私聊示例）](images/chat_feishu_ai_key_invalid_zh.png)

- **API 认证失败 / 余额不足 / 服务地址连不上**：打开「设置 → AI」，检查默认 AI 配置里的密钥、余额和服务地址；改好后在同一段对话里再发一次，不用重新绑定。配置方法见[配置 AI 模型](llm-keys.md)。
- **还没有配置 AI**：在「设置 → AI」添加一家 AI 服务商（例如 DeepSeek）并设为默认。
- 如果页面上的任务也报错，任务页会给出同样的原因和「查看解决办法」链接。

</details>

<details markdown="1" id="chat-no-reply"><summary><b>发了消息，机器人没有回复</b></summary>

按下面的顺序检查：

1. 先看「设置 → 远程控制」这一行的状态：
    - 显示「已连接」以外的状态，按这一行的提示处理（上面各条）。
    - 在群里提问时，每条消息都要 **@ 机器人**。
    - 已经绑定过账号（这一行显示你的聊天账号）；没绑定会收到上面那条「你还没有绑定账号」的提示。
2. 在聊天软件的开发者后台检查应用（以飞书手工创建的应用为例）：
    - 应用已经**发布新版本**，可用范围包含使用它的人；
    - 已订阅「接收消息」事件，长连接方式已开启；
    - 有发消息所需的权限，并且改过权限或事件后发布过新版本；
    - 应用没有被删除或停用。
    - 各平台的具体位置和平台特有的情况见各自的页面：[企业微信](chat-wecom.md) · [飞书](chat-with-bot-feishu.md) · [钉钉](chat-dingtalk.md) · [Slack](chat-channel-slack.md)。
3. 同一个应用/机器人不要同时接到两套程序（另一台电脑上的 Vibe Seller 也一样）：平台会把消息随机分给其中一个，表现就是有时回、有时不回。
4. 还不行就重启 Vibe Seller，再发一次。</details>

<details markdown="1"><summary><b>不想用了</b></summary>

「解除绑定」只解除一个人的聊天账号；「移除」会删除这个机器人的凭据并解除所有人的
绑定。移除机器人不会删除 Vibe Seller 里已经创建的任务。

</details>
