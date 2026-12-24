---
description: Cost and model choice — what Vibe Seller costs to run, and which AI model to pick.
---

# Cost & Model Choice

## How much does it cost?

Vibe Seller itself is free and open source. The only cost is the AI model, paid
directly to the AI provider you pick (DeepSeek or Qwen, for example).

### What one run of a common task costs

The table below is real usage from two computers running store tasks in October 2026, averaged per task type. Prices are for Qwen, converted to USD at ≈6.7 CNY/USD — providers bill in their own currency.

| Task | Tokens per run | Token Plan | Pay-as-you-go API |
|---|---|---|---|
| Check today's orders and revenue | ~1.2M | ~$0.004 | ~$0.04 |
| Check 4 stores' email, push exceptions to WeCom | ~6.3M | ~$0.03 | ~$0.24 |
| Download one store's report for last month | ~5.8M | ~$0.03 | ~$0.15 |
| Collect reviews and ratings for all of one store's products (~80 products) | ~11M | ~$0.04 | ~$0.42 |
| Rewrite one product's full listing copy (4 marketplaces, verifying each) | ~23M | ~$0.07 | ~$1.6 |
| Export one store's quarterly tax report and work out the figures | ~7.2M | ~$0.03 | ~$0.6 |
| Review one store's ads and suggest changes (2 marketplaces, ~70 campaigns) | ~60–80M | ~$0.3 | ~$1.6–2 |

**For reference only.** Real cost changes with each provider's pricing and with
the store: more ads cost more — with only 10 campaigns, a run is roughly a tenth
of the figure above.

The biggest saving is authorizing the Amazon Ads API for a store: ad tasks no
longer have the AI click through Seller Central page by page, so a run can cost
about a cent and is much faster — see [Amazon Ads API setup](ads-api.en.md).

<details markdown="1" id="amazon-costs">
<summary><b>Can it work out my Amazon fees and costs?</b></summary>

"Cost" can mean two things:

- **What an Amazon task costs to run**: only the AI model's fee, see the table above.
- **What selling costs you (referral, fulfilment, storage, ad fees and so on)**:
  there is no separate cost calculator, but the AI can download the transaction
  reports from Seller Central and total each fee by month and as a share of sales.
  Figures Amazon does not have, such as purchase price or inbound freight, are for
  you to provide.

A task can simply say: "Download the monthly transaction reports for the last 3
months and total sales, referral fees, FBA fulfilment, storage, advertising and
refunds by month, with each as a share of sales."

</details>

## Which AI model should I pick?

In the model dropdown under **Settings → AI**, pick one marked **Vision**. The AI
looks at screenshots to see what's on a page, and a model marked **Text only**
does much worse in the browser.

Then pick by how hard the task is:

| Task | Pick |
|---|---|
| Hard: ad optimization, inventory strategy, long flows across many pages, a platform it hasn't done before | The provider's best model |
| Simple: sorting email, collecting data in fixed steps, filling forms field by field | A cheap one is enough |

On hard tasks a cheap model tends to skip steps or get things wrong, and one
failed run costs more than doing it right once with a better model. For simple
tasks the choice barely matters, so save the money.

How to get each provider's key and which one to pick: [Configure AI Models](llm-keys.md).

<details markdown="1" id="openrouter-or-custom">
<summary><b>Can I use OpenRouter, or a provider that has no preset?</b></summary>

Yes. OpenRouter has a preset: one international account and key, and you can
call hundreds of models (Claude, GPT, Gemini, DeepSeek, Kimi, MiniMax, GLM,
Qwen, MiMo) at their per-token prices — pick from the live searchable list in
the create dialog, or type any model id. See
[Configure AI Models · OpenRouter](llm-keys.md#openrouter). Any other
Anthropic-protocol provider works too, via a Custom profile — see
[Configure AI Models · A provider with no preset](llm-keys.md#a-provider-with-no-preset).

</details>
