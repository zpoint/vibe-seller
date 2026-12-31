<!-- Generated from docs/index.md by scripts/gen_readme.py — edit those, not this file. -->

<h1 align="center">Vibe Seller</h1>

<p align="center">
  <b>跨境卖家的 AI 自动化框架，自由接入任意大模型</b><br/>
  覆盖亚马逊、Noon、美客多、千牛等平台<br/>
  适配紫鸟、站斧、比特、稳卖、悦互联、飞跨、AdsPower、HubStudio、Chrome 等浏览器<br/>
  支持 Claude、DeepSeek、GLM、Qwen、Kimi、MiniMax 等主流模型，或通过 OpenRouter 接入数百种模型<br/>
  支持 macOS、Linux、Windows · 全程本地部署，代码和数据都在你自己机器上
</p>

<p align="center">
  <a href="README_en.md">English</a> ·
  <a href="https://docs.vibe-sellers.com/">官方文档</a>
</p>

<p align="center">
  <a href="#加入社区"><img alt="微信群" src="https://img.shields.io/badge/%E5%BE%AE%E4%BF%A1%E7%BE%A4-%E6%89%AB%E7%A0%81%E5%8A%A0%E5%85%A5-07C160?logo=wechat&logoColor=white" /></a>
  <a href="https://join.slack.com/t/vibeseller/shared_invite/zt-4fjzkwkqs-L0pM6VS7~_2WsPCxTeLbew"><img alt="Slack" src="https://img.shields.io/badge/Slack-%E5%8A%A0%E5%85%A5-4A154B?logo=slack&logoColor=white" /></a>
</p>

<img alt="Vibe Seller 演示" src="docs/images/demo_zh.gif" width="100%" />

<img width="3200" height="1800" alt="1_combined" src="docs/images/1_combined_zh.png" />

<img width="2172" height="1380" alt="2_combined" src="docs/images/2_combined.png" />

🔥 *最新动态* 🔥

- [2026 年 12 月] **远程控制：在聊天软件里指挥 Vibe Seller**：人不在电脑前，在企业微信 / 飞书 / 钉钉 / Slack 里发消息下任务、看进度，结果和文件发回对话：[**详情**](https://docs.vibe-sellers.com/chat-channels/)
- [2026 年 11 月] **让 AI 使用企业微信 / 飞书 / 钉钉**：点<kbd>开通</kbd>扫码或授权，AI 就能写文档和表格、发消息、排日程：[**详情**](https://docs.vibe-sellers.com/workplace-cli/)
- [2026 年 11 月] **MCP 接入**：在 Claude、Codex、WorkBuddy、DSH、Qoder 这些 AI 工具里，一句话让 Vibe Seller 干活：[**详情**](https://docs.vibe-sellers.com/mcp/)
- [2026 年 11 月] **亚马逊广告直连 Ads API**：同一个广告优化任务从 147 分钟缩短到 11 分钟，人工介入更少：[**详情**](https://docs.vibe-sellers.com/ads-api/)

---

## 这是什么

Vibe Seller 是面向电商卖家的**浏览器自动化框架**，部署在你自己的电脑上。AI 通过 CDP（Chrome 底层远程控制协议）驱动店铺在用的浏览器，在页面上的操作和你本人一样：广告调优、上架、Listing 巡检、库存检查、税票下载、建仓入库、物流跟踪……凡是浏览器里能完成的事，都可以交给 AI 执行。

每个店铺相互独立，**就像你请了几位各自负责的运营**：店铺 A 的 AI 只使用店铺 A 的浏览器环境，有自己的记忆和工作区，与店铺 B、店铺 C 互不干扰，数据相互隔离。

```mermaid
flowchart LR
    U1[你] -.内网.-> S
    U2[同事] -.内网.-> S
    subgraph OfficeHost["办公电脑（Mac、Linux 或 Windows，常开）"]
        S[Vibe Seller 服务<br/>网页后台 :7777]
        S --> A1[店铺A 的 Agent]
        S --> A2[店铺B 的 Agent]
        S --> A3[店铺C 的 Agent]
        A1 -->|CDP| Z1[紫鸟店铺A]
        A2 -->|CDP| Z2[紫鸟店铺B]
        A3 -->|CDP| C1[普通 Chrome]
    end
```

部署方式二选一：

- 一台**常开的办公电脑**运行 Vibe Seller 服务；
- 或者直接在自己的电脑上使用。

部署完成后，你和同事在内网用任意设备打开网页后台即可。

## 为什么用 Vibe Seller

相比常见的自动化工具，Vibe Seller 更贴近卖家的实际工作方式，也更贴近当前 AI 真正能做好的水平：从设计上就由 AI 驱动，内置 Skill，多店铺隔离，全程本地部署。浏览器操作基于 [browser-harness](https://github.com/browser-use/browser-harness)，而不是靠截图猜坐标——比让 AI 从零摸索页面快得多，也省 token 得多。

- **开箱即用，无需引导**——亚马逊（全站点）、Noon 等平台内置 Skill，覆盖卖家真正需要的操作：报表与对账单导出、Listing 上架与更新、广告调优。创建任务后，系统自动打开这家店的浏览器，AI 直接上手操作，通常一次就能完成，不需要逐步引导。
- **不挑浏览器**——**紫鸟、站斧、比特、稳卖、悦互联、飞跨、AdsPower、HubStudio**等防关联浏览器和**普通 Chrome** 都是一等公民，可以按店铺分别选择。AI 通过 CDP 直接控制浏览器里已登录的店铺环境，不是用 Playwright 驱动裸 Chrome，也不是按界面坐标点击，因此风控风险低、运行稳定。各自的下载、配置与选型见 [浏览器](https://docs.vibe-sellers.com/browsers/)。
- **模型可自由切换**——底层使用 Claude Code CLI，凡是兼容 Anthropic 协议的供应商都能接入：**Claude、DeepSeek、Kimi、MiniMax、智谱 GLM、通义千问**，也可以用 **OpenRouter**，一个 API Key 调用几百个模型。在设置里切换即可，不需要改代码；API Key 由你自己充值。
- **没有 SaaS 绑定**——代码在你机器上，数据在你硬盘里，不需要注册账号。
- **可审计**——每一步操作、每条 Prompt、每张截图都有日志，可以回放，出了问题能追溯原因。
- **天然多店隔离**——每个店铺有自己的平台、数据、SOP 和经验积累。店铺 A 运营 Amazon US，店铺 B 运营 Noon EG，店铺 C 运营 Shopify 独立站，三者可以同时执行，数据互不连通。
- **每家店有自己的记忆**——AI 自带记忆系统：每个店铺有独立的记忆和知识沉淀，走通的操作路径、店铺规则、你教过的做法都会记下来，下次照着做，越用越顺手；跨店通用的规则放在共享知识里，所有店铺都能用。记忆都是你电脑上的 markdown 文件，能看能改，见 [知识库与 Skill](https://docs.vibe-sellers.com/knowledge/)。

## 安装

**🪟 Windows**：下载 [VibeSeller-Setup.exe](https://dl.vibe-sellers.com/VibeSeller-Setup.exe)，双击安装，装完会自动用默认浏览器打开 <http://localhost:7777>。以后点开始菜单里的 Vibe Seller，或者自己在浏览器访问这个网址都可以。

**🍎 macOS / 🐧 Linux**：打开终端，执行下面两行，然后在浏览器打开 <http://localhost:7777>：

```bash
curl -sSL https://dl.vibe-sellers.com/install.sh | bash
vibe-seller start
```

图文步骤、升级和卸载、WSL2 与源码安装，见 [安装](https://docs.vibe-sellers.com/install/)。

## 快速开始

装好之后三步跑通第一个任务，图文步骤见 [快速开始](https://docs.vibe-sellers.com/quickstart/)：

1. **配置 AI**：进入<kbd>设置 › AI</kbd>，点<kbd>添加模型</kbd>，选服务商、粘贴 API 密钥，点<kbd>创建</kbd>。还没有 Key？第一次用推荐 DeepSeek，各家怎么申请见 [配置 AI 模型](https://docs.vibe-sellers.com/llm-keys/)；
2. **新建店铺**：点<kbd>+ 新建店铺</kbd>，店铺用的是紫鸟、站斧、比特、稳卖、悦互联、飞跨、AdsPower 或 HubStudio，就选对应的浏览器；都没有就选 Chrome。用紫鸟的话，先让主账号开通权限，见 [紫鸟：开通前提](https://docs.vibe-sellers.com/ziniao/#开通前提开发者模式与-webdriver-登录)；
3. **创建任务**：选中店铺，点<kbd>+ 新建任务</kbd>，用一句话写清要做的事，比如“导出过去 7 天的销售报表”，点<kbd>创建并运行</kbd>。

## 能干什么

Vibe Seller 是一个 **AI 自动化框架**，浏览器只是它的工具之一。AI 能浏览页面、读你的邮件、发企业微信、写滴答清单、改 Google 文档——只要一件事符合 **看了 → 判断 → 操作**，能用浏览器就走浏览器，有接口就直接调用接口。

卖家常用的几类任务：

| 任务 | AI 负责的操作 | 示例 |
|---|---|---|
| **广告调优** | 在 Campaign Manager 中找出花费过高或不足的活动，给出调价、调预算建议，审批后一键应用。| [分析广告 ACOS 并执行优化](https://docs.vibe-sellers.com/example-ads-acos/) |
| **Listing 巡检** | 遍历所有店铺，标出下架、断货、异常的 SKU。| [每周巡检 Listing](https://docs.vibe-sellers.com/example-listing-check/) |
| **税票 & 报表** | 下载税票库、Business Reports 和广告报表，完成后自动归档到 Google Drive。| [每月导出销售报表](https://docs.vibe-sellers.com/example-daily-report/) |
| **邮件处理** | 从店铺邮箱里挑出购物车折叠、入库差异、Case 回复等要处理的事，发到企业微信，并起草回复。| [每天把重要邮件发到企业微信](https://docs.vibe-sellers.com/example-email-wecom/) |
| **在其他 AI 工具里调用** | 在 Codex、Claude 等工具里说一句，Vibe Seller 进后台取数据，那边的 AI 接着分析。| [用 Codex 导出紫鸟店铺财务数据进行分析](https://docs.vibe-sellers.com/example-mcp/) |
| **上架 Listing** | 按模板创建新 Listing：标题、卖点、图片、A+、变体一次完成。| |
| **库存检查** | 读取实时库存，低库存 SKU 自动推送到企业微信提醒。| |
| **建仓 / 入库** | 创建入库单，分配 FBA / FBN，打印箱唛。| |
| **物流数据查询** | 跟踪在途、查询头程到货和清关进度，异常单自动写入滴答清单待办。| |
| **你想到的** | 写一个 Skill（markdown 步骤说明），或带着 AI 完整做一遍——它会自己记笔记，下次按你的习惯来。| |

一次广告调优通常 3–5 分钟完成，模型费用约 1 元人民币（DeepSeek，10 组广告以内；广告组数越多费用越高）。每个示例都有可直接复制的描述、配置截图和跑完的结果，见[全部示例](https://docs.vibe-sellers.com/examples/)。

## 文档导航

| | |
|---|---|
| **入门** | [安装](https://docs.vibe-sellers.com/install/) · [快速开始](https://docs.vibe-sellers.com/quickstart/) · [配置 AI 模型](https://docs.vibe-sellers.com/llm-keys/) · [核心概念](https://docs.vibe-sellers.com/concepts/) |
| **浏览器** | [浏览器总览](https://docs.vibe-sellers.com/browsers/) · [Chrome：配置指南](https://docs.vibe-sellers.com/chrome/) · [紫鸟：配置指南](https://docs.vibe-sellers.com/ziniao/) · [站斧：配置指南](https://docs.vibe-sellers.com/zhanfu/) · [比特浏览器：配置指南](https://docs.vibe-sellers.com/bitbrowser/) · [稳卖：配置指南](https://docs.vibe-sellers.com/wenmai/) · [悦互联：配置指南](https://docs.vibe-sellers.com/yuehulian/) · [飞跨浏览器：配置指南](https://docs.vibe-sellers.com/feikua/) · [AdsPower：配置指南](https://docs.vibe-sellers.com/adspower/) · [HubStudio：配置指南](https://docs.vibe-sellers.com/hubstudio/) |
| **集成** | [集成总览](https://docs.vibe-sellers.com/integrations/) · [MCP 接入](https://docs.vibe-sellers.com/mcp/) · [广告 API 绑定](https://docs.vibe-sellers.com/ads-api/) · [邮件](https://docs.vibe-sellers.com/email/) · [群机器人](https://docs.vibe-sellers.com/chat-bots/) · [远程控制](https://docs.vibe-sellers.com/chat-channels/) · [企业微信 / 飞书 / 钉钉](https://docs.vibe-sellers.com/workplace-cli/) · [滴答清单 / TickTick](https://docs.vibe-sellers.com/ticktick/) · [Google Workspace](https://docs.vibe-sellers.com/google-workspace/) |
| **使用示例** | [全部示例](https://docs.vibe-sellers.com/examples/) · [每天把重要邮件发到企业微信](https://docs.vibe-sellers.com/example-email-wecom/) · [分析广告 ACOS 并执行优化](https://docs.vibe-sellers.com/example-ads-acos/) · [每周巡检 Listing](https://docs.vibe-sellers.com/example-listing-check/) · [每月导出销售报表](https://docs.vibe-sellers.com/example-daily-report/) · [用 Codex 导出紫鸟店铺财务数据进行分析](https://docs.vibe-sellers.com/example-mcp/) |
| **使用指南** | [店铺与浏览器](https://docs.vibe-sellers.com/stores/) · [任务](https://docs.vibe-sellers.com/using-tasks/) · [定时任务](https://docs.vibe-sellers.com/schedules/) · [知识库与 Skill](https://docs.vibe-sellers.com/knowledge/) |
| **常见问题** | [费用与模型选择](https://docs.vibe-sellers.com/faq-cost/) · [登录与账号](https://docs.vibe-sellers.com/faq-login/) · [平台与店铺](https://docs.vibe-sellers.com/faq-platforms/) · [代理与网络](https://docs.vibe-sellers.com/faq-network/) · [部署与数据](https://docs.vibe-sellers.com/faq-data/) · [紫鸟浏览器报错](https://docs.vibe-sellers.com/faq-ziniao/) |
| **加入社区** | [加入社区与问题反馈](https://docs.vibe-sellers.com/community/)：微信群、Slack，以及怎么反馈问题、提建议 |
| **开发者文档（英文）** | [开发者指南](https://docs.vibe-sellers.com/dev-guide/) · [任务内核](https://docs.vibe-sellers.com/tasks/) · [浏览器内核](https://docs.vibe-sellers.com/browser/) · [子系统](https://docs.vibe-sellers.com/subsystems/) · [外部 Agent（MCP API）](https://docs.vibe-sellers.com/agents/) · [Windows + WSL2 部署](https://docs.vibe-sellers.com/windows-setup/) · [macOS 常驻服务](https://docs.vibe-sellers.com/macos-setup/) |

架构设计见 [`DESIGN.md`](https://github.com/zpoint/vibe-seller/blob/main/DESIGN.md)，各子系统的深入说明都在 [`docs/`](https://github.com/zpoint/vibe-seller/tree/main/docs) 里。

## 集成

除了浏览器，AI 还能直接调用这些外部服务，全部在<kbd>设置 › 集成</kbd>里配置，不需要写代码：

- **MCP 接入**——在 Claude、Codex、WorkBuddy、DSH、Qoder、Hermes Agent、Pi 等 AI 工具里直接指挥 Vibe Seller，[接入步骤](https://docs.vibe-sellers.com/mcp/)
    - 反过来也行：把西柚洞察这类外部 MCP 服务接进 Vibe Seller，任务里的 AI 直接用它的工具，[添加自定义 MCP](https://docs.vibe-sellers.com/mcp-custom/)
- **Amazon Ads API**——广告任务默认直连接口，不再逐页操作卖家后台；实测同一个任务从 147 分钟缩短到 11 分钟，[绑定步骤和实测对比](https://docs.vibe-sellers.com/ads-api/)
- **邮件**（IMAP/SMTP）——读取绑定的店铺邮箱，分类、整理、起草并发送回复，支持 163、QQ、Gmail 等，[接入步骤](https://docs.vibe-sellers.com/email/)
- **群机器人**（企业微信、钉钉、飞书、Slack）——让 AI 把结果、报表、提醒直接发到群里，企业微信还支持发送文件，[接入步骤](https://docs.vibe-sellers.com/chat-bots/)
- **远程控制**（企业微信、飞书、钉钉、Slack）——用聊天软件远程控制 Vibe Seller：在私聊或群里发一句话，AI 创建任务、汇报进展，把结果和文件发回同一个对话，[接入步骤](https://docs.vibe-sellers.com/chat-channels/)
- **企业微信 / 飞书 / 钉钉**——用三家的官方程序，AI 直接写文档和表格、发消息、排日程、建待办，扫码或授权就能开通，[开通步骤](https://docs.vibe-sellers.com/workplace-cli/)
- **滴答清单 / TickTick**——自动创建待办（追单、跟进、定期检查），[接入步骤](https://docs.vibe-sellers.com/ticktick/)
- **Google Workspace**——用 Google 官方程序，AI 收发 Gmail、读写表格和文档、上传到云端硬盘、安排日历，点<kbd>开通</kbd>按步骤登录 Google 即可，[开通步骤](https://docs.vibe-sellers.com/google-workspace/)

一个任务可以同时使用浏览器和这些服务。例如“找出所有店铺滞销的 SKU”可以这样安排：浏览器读取库存 → 生成 Google Sheet 报表 → 把摘要发到企业微信 → 在滴答清单里创建<kbd>下周降价</kbd>待办。全部集成见 [集成总览](https://docs.vibe-sellers.com/integrations/)。

## 支持的平台

国内外的电商平台——亚马逊、Noon、美客多、千牛（淘宝 / 天猫）、速卖通、Shopee、TikTok Shop……
**只要能在浏览器里操作，Vibe Seller 就能用。** 它本质上是 **AI + 店铺浏览器（紫鸟、站斧、比特、稳卖、悦互联、飞跨、AdsPower、HubStudio 等防关联
浏览器，或普通 Chrome）+ 内置工具**：AI 像你一样打开店铺的后台和前台，点击、查看、填写、下载。

亚马逊和 Noon 的内置工具最多：

- **亚马逊**（全部站点）：内置 Skill 覆盖广告、报表、上架、FBA 入库、发票、主图等常见操作，
  还可以绑定[亚马逊广告 API](https://docs.vibe-sellers.com/ads-api/)，广告操作走接口，更快也更稳；
- **Noon**：内置 Skill 覆盖广告、报表导出、上架和 FBN；
- **千牛**：内置广告和上架的 Skill。

其他平台没有专门的 Skill，AI 照样通过店铺绑定的浏览器完成后台和前台的操作。第一次可能要多试
几步；走通的路径它会记进这家店的知识库，下次直接照着做，几轮之后就稳定了。你也可以把自己的操作
步骤写成 Skill 装进来（见[导入已有的 Skill](https://docs.vibe-sellers.com/knowledge/#导入已有的-skill)），或者整理好提交给
项目（见下文 [贡献代码](#贡献代码)）。

## 贡献代码

欢迎提交 PR——自己写代码，或用 Claude Code / Cursor 等你常用的编程 AI 工具来写都可以。Python 侧遵循 Google 风格（ruff 强制），前端 TypeScript 严格模式 + ESLint。[`CLAUDE.md`](https://github.com/zpoint/vibe-seller/blob/main/CLAUDE.md) 是项目规范文档——主要写给 AI 看，人读起来也清楚。

## License

[GNU Affero General Public License v3.0（AGPL-3.0）](https://github.com/zpoint/vibe-seller/blob/main/LICENSE)。

## 加入社区

用微信扫码加入用户交流群：

<img alt="Vibe Seller 微信用户群" src="docs/images/wecom_group_qr.png" width="200" />

海外用户也可以加入 [Slack](https://join.slack.com/t/vibeseller/shared_invite/zt-4fjzkwkqs-L0pM6VS7~_2WsPCxTeLbew)。遇到问题或有建议，见 [加入社区与问题反馈](https://docs.vibe-sellers.com/community/)。
