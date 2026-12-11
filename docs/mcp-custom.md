---
description: 添加自定义 MCP：把外部 MCP 服务（例如西柚洞察、领星 ERP）接进 Vibe Seller，任务里的 AI 就能直接用它的工具。以西柚洞察为例：复制配置、粘贴保存、在任务里使用；怎么接入领星 ERP 的 MCP；以及和「MCP 接入」的区别。
---

# 添加自定义 MCP

很多数据服务都提供 MCP（一种让 AI 调用外部工具的通用接口）：关键词和竞品
数据、类目分析、ERP 数据、翻译、内部系统……把这样的服务添加为**自定义 MCP** 之后，
Vibe Seller 里的每个任务都能直接调用它的工具。例如接入西柚洞察后，你只要说
“用西柚洞察查一下美国站 yoga mat 最近一周的搜索量”，AI 就会自己调用西柚的
关键词工具把数据取回来。

## 先分清两个方向

Vibe Seller 和 MCP 打交道有两个方向，配置的地方也不一样：

| | 添加自定义 MCP（本页） | [MCP 接入](mcp.md) |
|---|---|---|
| 谁调用谁 | Vibe Seller 的任务**调用外部服务** | 外部 AI 工具**调用 Vibe Seller** |
| 例子 | 任务用西柚洞察查关键词数据 | 在 Codex 里让 Vibe Seller 建任务 |
| 在哪里配置 | 「设置 → 集成 → 自定义 MCP」 | 「设置 → 集成 → API Key」，再到外部工具里填 |
| 你要准备 | 服务商给的 MCP 配置（含它的 Token） | Vibe Seller 的 API Key（`vst_` 开头） |

一句话：**想让 Vibe Seller 多一样本事，就添加自定义 MCP；想在别的 AI 工具里
指挥 Vibe Seller，就看 MCP 接入。**

## 以西柚洞察为例

### 第一步：在服务商那里复制 MCP 配置

登录[西柚洞察开放平台](https://platform.xydc.com/docs/mcp-access)，进入
「控制台 → MCP 凭证管理」。没有 Token 就先点「创建 MCP Token」，然后在
Token 那一行点 **复制配置**：

![西柚洞察控制台：MCP 凭证管理页，「复制配置」按钮](images/custom_mcp_xydc_console_zh.png)

复制出来的是一段 JSON，形如：

```json
{
  "mcpServers": {
    "xydc-mcp": {
      "url": "https://mcp.xydc.com/mcp",
      "headers": { "Authorization": "Bearer 你的 MCP Token" }
    }
  }
}
```

其他服务商也大同小异：找「MCP 接入 / MCP 配置 / Claude Code 配置」之类的
页面，复制那段 `{"mcpServers": …}`。

### 第二步：粘贴到 Vibe Seller

打开 Vibe Seller 的「设置 → 集成」，滚到最下面的 **自定义 MCP** 卡片，点击
**添加 MCP**：

![「设置 → 集成」里的自定义 MCP 卡片](images/custom_mcp_card_empty_zh.png)

把刚才复制的内容粘贴进去，点 **保存**：

![粘贴西柚洞察的 MCP 配置](images/custom_mcp_paste_zh.png)

- 西柚「复制接入」给的整段文字（「帮我安装西柚洞察 MCP……」）直接贴就行，
  多出来的文字会被忽略。
- **名称**填一个好认的名字，例如「西柚MCP」。以后在任务里说“用西柚MCP……”，
  AI 就知道该用它。
- 只粘贴西柚「复制链接」给的网址也行。

### 第三步：保存时自动检查连接

点 **保存** 后会先连接这个服务：连得上才保存，并显示「已连接 xiyou-insight，
共 62 个工具」；连不上会提示原因，不会保存。点 **查看工具** 可以看到全部工具：

![连接成功，列出西柚洞察的工具](images/custom_mcp_connected_zh.png)

### 第四步：在任务里使用

新建任务时直接说要用它：

> 用西柚洞察查一下美国站关键词 yoga mat 最近一周的搜索量、ABA 排名和建议
> 竞价（CPC），整理成一个小表格，并注明数据来自西柚洞察的哪个工具。

任务执行时，对话里会出现「使用 Xydc」这一步，展开能看到调用了它的哪个
工具（这里是 Get keyword info）：

![任务调用西柚洞察的关键词工具并整理成表格](images/custom_mcp_task_result_zh.png)

## 接入领星 ERP

领星 ERP 提供官方 MCP。接入后，任务可以直接查询领星里的数据，例如库存、
Listing、销售和利润。

!!! warning "需要领星付费账号"
    领星的 MCP 只对付费账号开放。先由领星的超级管理员在「设置 → 业务配置 →
    开放接口 → MCP」中启用 MCP。

### 第一步：在领星复制 MCP 配置

在领星 ERP 里打开 **AI 助手**，点 **MCP**，再点 **复制 JSON**。复制出来的
配置形如：

```json
{
  "mcpServers": {
    "LingXing-MCP": {
      "type": "streamableHttp",
      "url": "https://openmcp.lingxing.com/mcp-servers/lingxing-mcp",
      "headers": { "X-Mcp-Key": "你的领星 MCP 密钥" }
    }
  }
}
```

如果点的是 **复制密钥**，就把上面这段里的「你的领星 MCP 密钥」换成复制到的
密钥，再整段使用。

### 第二步：粘贴到 Vibe Seller

和西柚洞察一样：在「设置 → 集成」的 **自定义 MCP** 卡片点 **添加 MCP**，
粘贴配置，**名称**填「领星」，点 **保存**。

保存后列出的工具只有 help、search、action 等几个。这是正常的：领星把上千个
业务工具放在这几个入口后面，任务会先查到要用的工具再调用。

!!! warning "保存成功不代表密钥正确"
    领星在保存这一步不检查密钥，密钥填错也会显示连接成功。保存后先跑一个
    小任务试一下，能查到数据才算接好。

### 第三步：在任务里使用

> 用领星查一下美国站最近 7 天销量最高的 5 个 ASIN，列出销量、销售额和
> FBA 可售库存。

### 领星须知

- 任务能查到的数据，和复制密钥的那个领星账号在 ERP 里能看到的一致。只想让
  任务看部分店铺，就用一个只有这些店铺权限的领星账号复制密钥。
- 领星限制查询频率（每秒 1 次），一次查很多数据时会慢一些。
- 密钥泄露了，到领星「AI 助手 → 管理 MCP」重新生成，再按下面
  [怎么换 Token](#change-token) 换掉。

## 使用须知

- 只有管理员能添加、停用和删除。
- 添加后所有人的任务都能用，包括定时任务；改动从任务下次运行开始生效。
- 暂时不用可以点 **停用**，不必删除。
- 只添加你信任的服务：任务调用它的工具时，会把相关内容（例如关键词）发给它，
  并按服务商的规则计费。

## 常见问题

**保存时提示「Token 不对或已失效」**
{: #token-invalid }

Token 填错、已删除或已停用。到服务商控制台检查 Token，重新复制配置再粘贴。

**任务里提示领星「MCP Key无效或已失效」**
{: #lingxing-key-invalid }

领星密钥填错，或已在领星重新生成。到领星「AI 助手 → 管理 MCP」重新复制
密钥，按 [怎么换 Token](#change-token) 换掉。

**提示「请求头里还是示例文字」**
{: #sample-header }

粘贴的是文档里的示例，「请改成您的 MCP Token」还没换。到服务商控制台复制
带真实 Token 的配置。

**提示需要 OAuth 登录**
{: #oauth-sign-in }

任务在后台运行，没人能点授权。改用服务商提供的 Token / API Key 接入方式。

**提示配置里有 `${…}` 变量**
{: #config-variable }

把 `${…}` 换成真实的 Token 再保存。

**怎么换 Token**
{: #change-token }

从服务商重新复制配置，点 **添加 MCP** 粘贴；提示同名时选择替换。

**任务没有用它**

在任务描述里用你起的名称点名，例如“用西柚MCP……”。
