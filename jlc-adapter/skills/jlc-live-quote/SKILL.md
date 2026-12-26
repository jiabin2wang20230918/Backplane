---
name: jlc-live-quote
description: 用已安装的 browser-use 技能打开嘉立创官网或 jlc-assistant，读取一份 jlc-adapter 报价的实时价格，停在提交和付款之前，再用 price.py 写回。用于 Backplane Buy it 的报价显示“还没有从嘉立创页面读到实时价”，或使用者要求刷新嘉立创 / JLCPCB 价格时。
---

# 读取嘉立创实时价并写回

适配服务只准备文件、离线核对和保存价格，没有本地价格表，也不会打开浏览器。价格由你（Codex 或 Claude Code）从页面读取。

需要另外两份技能，照原样使用，不要复制或修改：

- 操作浏览器：你自己的 browser-use（Codex 在 `~/.codex/skills/browser-use/SKILL.md`，Claude Code 在 `~/.claude/skills/browser-use/SKILL.md`）。
- 上传和填单：[jlc-pcb-smt](../jlc-pcb-smt/SKILL.md)，包括其中的操作边界。

## 边界

- 停在提交之前。PCB 提交、SMT 提交、付款、加入购物车、生产稿放行、DFM 最终提交、取消、删除、替料，都要使用者当次分别确认。使用者让你“查价”，不等于同意其中任何一项。
- 上传设计文件会把它发给嘉立创。上传前说明站点和文件名，得到使用者同意。
- 登录、验证码和支付验证交给使用者。不保存账号、Cookie 或会话。
- 只写页面上显示的数字。不估算、不换算币种、不沿用旧订单或搜索结果里的价格。没读到就用 `fail` 说明原因。

## 步骤

报价给出的起始命令已经带好 Python、`price.py` 的绝对路径和 `--data-dir`，照抄即可（在 PowerShell 里前面加 `& `）。下面写的 `python3 jlc-adapter/price.py` 是简写：换成起始命令里 `price.py` 及之前的部分，并带上同一个 `--data-dir`。不要改用系统的 `python3`：一体安装时用户可能没装 Python，macOS 上还会弹出安装窗口。

1. **取文件和参数。**

   ```sh
   python3 jlc-adapter/price.py show q_…
   ```

   输出有目标站点、下单页、每块板的数量、贴装数量、工艺参数、要上传的文件（绝对路径和 sha256）、提醒，以及写回用的 `template`。`can_write` 为 `false` 时先按 `blocked` 处理，不要去读价格。参数后面写着“（默认）”的，是订单没有写明的项，先问使用者。

2. **打开页面。** 按 browser-use 技能打开 `pages` 里的官网页面。使用者要用 jlc-assistant 时在那里操作；browser-use 控制的是浏览器页面，连不上这个桌面程序时改用官网，或请使用者读给你。站点要与 `site` 一致：`cn` 是国内站，用人民币；`intl` 是国际站，用美元，页面是别的币种时先切换。

3. **上传并填到能看见价格。** 按 jlc-pcb-smt 核对文件、数量和工艺。页面自己选好的默认项也会影响价格，逐项和 `params` 对一遍。国内站的贴装价格通常要有对应的 PCB 订单才能看到。没有获准提交 PCB 时，只读裸板价格，`covers` 只写 `pcb`。

4. **读账单。** 等价格刷新完再读，截图和页面文字对得上才算数。记下每一行费用、优惠、总价、币种、交期和当时的时间。账单或元件页面上有单价和库存时，照抄进 `components`。

5. **写回。** 把 `template` 填好，存成文件或从标准输入传入：

   ```sh
   python3 jlc-adapter/price.py set q_… --from price.json
   ```

6. **没读到时**，写明原因。之前写回的价格会一起去掉：

   ```sh
   python3 jlc-adapter/price.py fail q_… --reason "需要登录，使用者没有登录"
   ```

7. **告诉使用者**：总价、不含什么、读取时间、来源、页面停在哪一步，以及下一步由谁做。Backplane 的订单卡约一分钟内更新，不要为此重新报价。

## 写回的内容

金额只是示意，不是真实价格：

```json
{
  "source": "web",
  "site": "cn",
  "currency": "CNY",
  "total": 1111.11,
  "items": [{"name": "页面上的费用名称", "amount": 1122.22}, {"name": "优惠", "amount": -11.11}],
  "covers": ["pcb"],
  "read_at": "2026-12-25T15:04:05+08:00",
  "url": "https://www.jlc.com/",
  "lead_days": 3,
  "components": [{"lcsc": "C1525", "unit_price": 0.1111, "stock": 1111, "qty": 10, "amount": 1.111}],
  "note": "未登录，页面没有显示会员价"
}
```

| 字段 | 必填 | 说明 |
|---|---|---|
| `source` | 是 | `web` 官网，`jlc-assistant` 桌面程序 |
| `site` | 是 | `cn` 国内站，`intl` 国际站；要与报价一致 |
| `currency` | 是 | `cn` 用 `CNY`，`intl` 用 `USD` |
| `total` | 是 | 页面总价。有几块板时用合并账单的总价；页面只有各板的总价时，写它们的和，并在 `note` 里说明 |
| `items` | 是 | 页面上的每一行费用，优惠写负数；页面只有总价时写一行 |
| `covers` | 是 | 总价包含哪些：`pcb`、`smt` 贴装、`components` 元件费、`shipping` 运费、`tax` 税费 |
| `read_at` | 是 | 读取页面的时间，带时区；要晚于这份报价 |
| `url` | 官网必填 | 价格所在页面。查询串不会保存 |
| `lead_days` | 否 | 页面写的交期，整数天 |
| `components` | 否 | 每种料的 `lcsc`，加上 `unit_price` 或 `stock`；`qty`、`amount` 可选 |
| `note` | 否 | 其他要让使用者知道的。不要写姓名、地址或账号 |

金额是 JSON 数，照抄页面，不带币种符号和千分位。可选字段没有就删掉或留 `null`。写错时命令退出码为 1，并说明哪一项不对，原来的记录不变。

使用者已经确认、已经标记下单、报价过期或有待解决的问题时，不能写回。
