---
description: 在 DSH（DeepSeek Harness）里接入 Vibe Seller：打开「连接器」，添加 MCP 服务器，填入地址和 API Key，再测试连接、确认接好、修改和移除。
---

# 在 DSH 里接入 Vibe Seller

接好之后，在 DSH（DeepSeek Harness）的对话里就能让 Vibe Seller 建任务、跟进进度、回答提问。

需要准备两样东西：

1. 一个 API Key：见[第一步：创建 API Key](mcp.md#第一步创建-api-key)。创建
   成功后弹出的窗口里有你的服务器地址和 DSH 要填的现成
   值；

    ![弹窗里的 DSH 一栏](images/mcp_dsh_00_dialog_zh.png)

2. 已经安装并登录 DSH 桌面版：从
   [deepseek.com/download](https://www.deepseek.com/download/) 下载。

## 接入

=== "界面操作"

    1. 打开左栏的「插件」，拉到「实验性插件」，打开「连接器」开关。

        ![打开「连接器」开关](images/mcp_dsh_01_enable_connectors_zh.png)

    2. 「插件」页顶部会多出「连接器」标签。切过去，点「添加 MCP 服务器」。

        ![「添加 MCP 服务器」按钮](images/mcp_dsh_02_add_server_zh.png)

    3. 照下表填写表单，然后点「保存」。要复制的值都在弹窗「界面操作」标签里，
       点旁边的「复制」再粘贴，不用手打。

        | DSH 表单里的字段 | 填什么 | 示例（假的） |
        |---|---|---|
        | 名称 | 弹窗里的「名称」 | `vibe-seller` |
        | 连接方式 | 选「URL」 | — |
        | URL | 弹窗里的「URL」 | `http://192.168.1.10:7777/api/mcp` |
        | 认证 | 选「Bearer 令牌」 | — |
        | 令牌 | 弹窗里的「令牌」，不用加 `Bearer` | `vst_AbC123xYz` |

        ![填好的表单](images/mcp_dsh_03_form_zh.png)

    4. 保存后，「自定义 MCP 服务器」下出现 `vibe-seller`，开关已经打开。

        ![保存后列表里的 vibe-seller](images/mcp_dsh_06_row_zh.png)

    5. 想先检查连接，点那一行的齿轮，再点「测试连接」。看到「连接成功」和
       工具数量就可以了。

        ![测试连接成功](images/mcp_dsh_04_test_ok_zh.png)

## 确认接好了

新建一个会话，问“现在 vibe-seller 里有几个店铺？”。它把你的店铺列出来，
就接好了。

![对话里答出店铺数](images/mcp_dsh_05_verify_answer_zh.png)

## 修改或移除

临时停用只要在列表里关掉开关。要改地址或换 Key，点 `vibe-seller` 那一行的
齿轮，改完点「保存」；点「删除」，确认后即移除。

![确认删除](images/mcp_dsh_07_delete_confirm_zh.png)

## 接下来

接入之后怎么用，见[可以这样用](mcp.md#可以这样用)；一步步的完整示例见
[使用示例](examples.md)。
