# Hub 侧可选优化（未实施）

适配服务不改 hub 就能用。下面是让界面更贴合嘉立创流程的可选改动，**本次没有改任何 Rust 代码**，行号对应提交 `5dfe7015d`，建议的代码也没有编译过。按收益从高到低排列，彼此独立。

共同要求：

- 向私有 order server 下单的行为不能变。所有新行为都由服务返回的新字段或新设置触发，字段缺失时与现在完全一样。
- hub 决定文字，GPUI 与 iOS、Android 都只画 hub 给的内容，三端要一起核对。
- 新的界面文字要进 `i18n/en.msg`、`es.msg`、`ja.msg`，并按 `docs/i18n/README.md` 运行生成脚本。

## 1. 设置里加 `order.server` 输入框

**问题**：`order.server` 只能靠 RPC 或环境变量改，`ordering()` 只画了两个开关。

**位置**：

- `native/host/src/present/settings.rs:501` `ordering()`：在 Ordering 打开时加一行地址输入。
- 同文件 `:2323` 的 `"hook-url"` 动作：照这个模式加一个 `"order-server"`。
- `native/host/src/state/policy.rs:42`：精简状态保留的设置名单里有 `order.enabled`、`order.estimates`，没有 `order.server`；要确认设置页读得到它，读不到就加进去。

**建议**：输入框和校验都照抄同文件 `webhook()` 的写法。

```rust
row_f("Order server", "Empty uses the default.",
      vec![field("ordsrv", "http://127.0.0.1:8787", url)],
      vec![btn("Save", "order-server", "", false)])
```

保存前用 `settings::fab::server_host(&raw)` 校验，空值直接存。它现在是 `pub(crate)`，够用；但 `present/` 也会被 `src/bin/screen-audit.rs` 单独编译，那里没有 `settings/fab.rs`，需要给它补上，或把这个纯函数移到 `settings/order_view.rs`。

**测试**：合法地址会发 `setting.set`；`http://192.168.1.2` 这类被拒绝并标红；清空后恢复默认。

## 2. 币种符号

**现状**：`pay_label` 以 `Buy now · ` 开头时，总价就是其后的文字，所以 ¥ 已经能正确显示。只有标签换了写法才会退回写死的 `$`（`order_view.rs:189` `total_of`）。

**位置**：`native/host/src/settings/order_view.rs` 的 `total_of` 与 `:201` `sum`。

**建议**：读服务已经在返回的 `quote.currency`，不认识或缺失时仍用 `$`。

```rust
fn symbol(q: &Value) -> &'static str { match sv(&q["quote"], "currency") { "CNY" => "¥", _ => "$" } }
```

`total_of` 加一个符号参数，由 `sum` 传入。`order.quote.<thread>` 存的是格式化后的字符串，客户端不用改。这一项是第 3 项的前提。

**测试**：`Buy now · ¥5.00`、无标签加 `CNY`、无标签无币种（仍是 `$9`）各一条；现有的 `total_of` 断言保持通过。

## 3. “Buy now”改为“去嘉立创下单”

**问题**：现有文案说的是在 Backplane 付款，而这里只是打开核对页。

**建议的契约**：适配服务多返回 `quote.action = "open_fab"` 和 `quote.fab_name`（如 `嘉立创`）；`sum` 把它们存进卡片，下面各处据此换文字。字段缺失时一字不改。

| 位置 | 现在 | `open_fab` 时 |
|---|---|---|
| `order_view.rs:201` `sum` 的 `label`、`:183` `quote_md` | `Buy now · $X` | `Order at 嘉立创 · ¥X` |
| `order_view.rs:220` `card_said` | `Quoted. Buy now to place the order.` | `Estimated. Check the files, then order at the fab's site.` |
| `order_view.rs:109` `customs` | 按 `ddp` 说关税 | 按 `live.covers` 说明总价不含什么，以网站付款页为准 |
| `order.rs:639` `notes_refused` 的 409 | 固定说已付款 | 用服务返回的 `detail`，它能说明是已确认还是已下单 |

`placed` 之后的文案（“Ordered. It's in production.”）仍然适用。适配服务从不返回 `paid`，所以 `Paid` 不会出现。

还要一起看的地方：

- `deploy/skills/backplane-buy/SKILL.md` 告诉 agent 链接会打开 Stripe、没有制造商网站、不要说出制造商名字。这些在这里都不成立，agent 可能因此误导使用者。建议让 `said()`（`order_view.rs:175`）在 `open_fab` 时把正确的说明写进 `note`，技能里加一句“以 note 为准”。
- `native/gpui/src/screens/order.rs:261` 和两个手机端都把 `label` 交给翻译函数，要确认带制造商名字的新标签能翻译或原样显示。
- `ui:Buy now` 是端到端测试用的控件名，不要改。
- 手机上打不开 `127.0.0.1` 链接。可以在链接主机是回环地址时，让手机端不显示按钮，改为提示“在电脑上打开”。

适配服务要改的只有 `live.py` 里拼 `quote` 的几行。先发布 hub，再改 `pay_label` 的前缀；反过来做，旧 hub 会把人民币总价显示成 `$`。

## 4. 随 hub 自动启动适配服务

**目标**：新增设置 `order.local`（`off` / `cn` / `intl`，默认 `off`），打开后由 hub 启动和停止适配服务。

**位置**：

- 新文件 `native/host/src/settings/jlc_adapter.rs`，在 `settings/mod.rs` 登记。
- `native/host/src/main.rs:303` 附近，必须排在 `settings::order::resume` 之前，否则恢复轮询的头几次请求会落空。`poll` 和 `watch` 都能容忍连不上，所以不必等它就绪。
- `native/host/src/settings/fab.rs:182` `server_of`：`order.local` 打开时用托管进程的地址。更简单的做法是打开时把 `order.server` 一并写好，这样 `server_of` 不用改。

**建议**：

- 进程一律经 `proc::tokio_cmd(proc::Kind::Local, …)`（`native/host/crates/bp-plat/src/proc.rs:212`），源码扫描测试会拦下其他写法；设 `kill_on_drop(true)`，只结束自己启动的那个 PID。
- 数据目录用 `--data-dir <hub home>/jlc-adapter`，跟 hub 的 home 走，测试 hub 就不会碰到真实数据。
- 端口固定为一个设置值，不要每次随机：每份报价的记录里存着当时的服务地址，端口一变，旧报价就查不到了。端口被占时先查 `/v1/health` 的 `service` 是否为 `jlc-adapter`，是手动启动的就直接复用，否则报错，不要换端口。
- 异常退出时按 1、5、30 秒退避重启，连续失败 5 次后停下，并在设置页显示原因。
- `copy::on()`（日志副本）、安全模式和带 `BACKPLANE_AGENTS` 的测试 hub 都不启动。
- 找 Python：macOS、Linux 用 `python3`，Windows 用 `py -3`，要求 3.9 以上。macOS 没装命令行工具时，`/usr/bin/python3` 会弹出安装窗口，应先判断再运行。找不到时在设置页提示，不要静默失败。
- 发布包目前不含 `jlc-adapter/`。要么把目录加进安装包，要么用 PyInstaller 打成单文件（要处理 macOS 签名和公证）。建议先只支持源码目录，打包单独评估。

**测试**：用一个假的 Python 脚本代替真实服务，覆盖启动、崩溃重启、hub 退出后无遗留进程、副本模式不启动。

## 建议顺序

先做第 1 项，它改动最小，也解决了眼下配置最不方便的地方。第 2、3 项一起做并一起发布。第 4 项等流程用真实订单跑顺之后再做。
