---
title: "添加马帮 ERP MCP"
description: 添加马帮 ERP：把马帮个人版 MCP 的地址粘贴到 Vibe Seller 的自定义 MCP，登录马帮点「允许」，任务就能查询马帮的订单、商品、库存、销售和广告数据；授权过期怎么办、Open API 接入和常见报错。
---

# 添加马帮 ERP

马帮 ERP 提供官方 MCP。接入后，任务可以直接使用马帮里的数据，例如订单、
商品、库存、销售和广告。

## 第一步：粘贴配置

在安装了 Vibe Seller 的电脑上，打开「设置 → 集成」，在 **自定义 MCP** 卡片点
**添加 MCP**，粘贴下面的配置。不用密钥，原样粘贴就行：

```json
{
  "mcpServers": {
    "mabang": {
      "url": "https://gwapi.mabangerp.com/person_mcp/mcp"
    }
  }
}
```

**名称**填「马帮ERP」，点 **保存**。

![在 Vibe Seller 粘贴马帮配置](images/custom_mcp_mabang_paste_zh.png)

## 第二步：登录马帮授权

1. 点 **去授权**，会打开马帮的页面。
2. 选你平时登录马帮的环境（公有云或私有云），登录马帮 ERP。
3. 核对权限，点 **允许**。

![点「去授权」](images/custom_mcp_mabang_sign_in_zh.png)

回到 Vibe Seller，显示「已连接」就好了。

![马帮 MCP 连接成功](images/custom_mcp_mabang_connected_zh.png)

授权一次就行，之后会自动续期。

## 第三步：在任务里使用

> 用马帮ERP查一下我有哪些店铺，再看看当前各状态的订单数量和最近 7 天的销售走势。
> 只查询，不要修改数据。

## 马帮须知

- 任务能看到的数据，和授权的那个马帮账号一样。团队共用这一个授权，建议用
  权限合适的账号登录。
- 授权里有修改权限时，任务也能修改马帮里的数据。只想查数据，就在任务里写明
  「只查询，不要修改数据」。
- 马帮不提供成本价和采购价，买家的姓名、电话和地址会打码。
- 个人版怎么开通、是否收费，请咨询马帮客服。
- 不想用了，在马帮 ERP 个人中心的「MCP 授权」里取消。

<details markdown="1" id="mabang-open-api">
<summary><b>高级：用 Open API 接入（企业）</b></summary>

已经购买马帮 Open API 的企业，可以改用 AppKey 接入。这种方式不用登录授权，接口更多，
但要设置 IP 白名单，而且密钥能访问整个企业的数据。没买的要联系对接的马帮销售，付费后开通。

**1. 拿到 AppKey 和密钥**

用马帮企业主账号登录[马帮开放平台](https://gwapi.mabangerp.com/web/#/login/login)，打开「控制中台 → 开发者」：

1. 复制 **appKey**。
2. 在 **appToken** 一行点 **查看**，复制完整的密钥。
3. **IP白名单**：在安装了 Vibe Seller 的电脑上打开 [myip.ipip.net](https://myip.ipip.net)，把显示的 IP 填进去，点 **保存**。

!!! warning "IP 变了要重新填"
    电脑或路由器重启后，IP 可能会变。任务里提示「上游限制了来源 IP」时，按第 3 步
    重新填一次。装在有固定 IP 的云服务器上，填一次就行。

![马帮开放平台的开发者页面](images/mabang_developer_key_zh.png)

**2. 粘贴配置**

点 **添加 MCP**，把 AppKey 和密钥换成你自己的，点 **保存**：

```json
{
  "mcpServers": {
    "mabang": {
      "type": "streamable-http",
      "url": "https://gwapi.mabangerp.com/mcp",
      "headers": {
        "x-mabang-app-key": "你的 AppKey",
        "x-mabang-app-secret": "你的 App 密钥",
        "x-mabang-enabled-modules": "order_api,commodity_api,warehouse_api,system_api"
      }
    }
  }
}
```

马帮在保存这一步不检查密钥，密钥填错也会显示连接成功。保存后先跑一个小任务，
能查到数据才算接好。

**3. 选择模块**

`x-mabang-enabled-modules` 决定任务能用哪些模块，用英文逗号隔开；填 `all` 是全部
模块。常用的有：

| 模块 | 填写内容 |
|---|---|
| 订单 | `order_api` |
| 商品 | `commodity_api` |
| 仓库 | `warehouse_api` |
| 采购 | `procurement_api` |
| 物流 | `logistics_api` |
| 财务 | `financial_api` |
| 店铺、员工等基础信息 | `system_api` |
| 亚马逊专业版 | `professional_api` |

其他模块见马帮的 [MCP 服务页面](https://gwapi.mabangerp.com/web/#/mcp/index)。

任务调用没启用的模块时，马帮会拒绝。

**密钥泄露了**：到「控制中台 → 开发者」点 **重置**，并让旧密钥立即失效（默认
30 天后才失效），再按 [怎么换 Token](mcp-custom.md#change-token) 换掉。

</details>

## 常见问题

**提示「请在安装了 Vibe Seller 的电脑上完成授权」**
{: #mabang-local-only }

你是在另一台电脑或手机上打开的。换到安装了 Vibe Seller 的那台电脑，用
`http://localhost:7777` 打开再授权。授权好以后，在哪里都能用。

**提示「授权已过期」**
{: #mabang-expired }

在 **自定义 MCP** 卡片点 **重新授权**，再登录一次马帮。在马帮取消过授权，或者电脑很久
没开，都会这样。

以下是用 Open API 接入时的提示：

**任务里提示「上游限制了来源 IP」**
{: #mabang-ip-whitelist }

你的 IP 变了，电脑或路由器重启后常会这样。在安装了 Vibe Seller 的电脑上重新打开 [myip.ipip.net](https://myip.ipip.net)，把新的 IP 填到
「控制中台 → 开发者」的 **IP白名单**，点 **保存**。

**任务里提示「请核对账号授权和接口订购权限」**
{: #mabang-not-purchased }

这个接口还没有购买。到「控制中台 → 已购买API」查看已开通的接口，缺少的联系
马帮商务开通。

**任务里提示「上游未找到应用」**
{: #mabang-app-key-invalid }

AppKey 填错了。到「控制中台 → 开发者」重新复制，按
[怎么换 Token](mcp-custom.md#change-token) 换掉。

**每次查询都提示「未识别上游具体原因」**
{: #mabang-unknown-error }

先到「控制中台 → 开发者」看 **到期时间**，过期了联系马帮续费；没过期就重新
复制密钥，按 [怎么换 Token](mcp-custom.md#change-token) 换掉。

**任务里提示「当前连接未启用……模块」**
{: #mabang-module-disabled }

把提示里的模块名加进配置的 `x-mabang-enabled-modules`，重新添加一次，提示同名时
选择替换。
