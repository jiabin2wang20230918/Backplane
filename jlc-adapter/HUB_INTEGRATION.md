# Hub 侧的改动与可选优化

## 已实施：一体安装

安装后用户不用配置任何东西：hub 自动启停适配服务，默认下单地址就是它，Python 随包携带。用户能看到的行为见 `README.md`「一体安装」，这里只记改了哪里、为什么，方便跟进上游。

**还没有编译，也没有打过包。** 开发机没有 Rust。合并前至少要跑 `native/host` 的测试，并在三个平台上各走一次发布流程的试运行。

### 改动位置

| 文件 | 改动 |
|---|---|
| `native/host/src/settings/jlc_adapter.rs`（新） | 全部的启停、端口判断和失败说明 |
| `native/host/src/settings/fab.rs` | 默认地址 `DEFAULT_SERVER`；已设置的地址始终优先于环境变量；访问本机地址时不走代理；适配服务没起来时不发请求，直接给出原因 |
| `native/host/src/settings/order.rs` | 上传前同样先确认适配服务在；备注失败时说明原因 |
| `native/host/src/main.rs`、`restarting.rs`、`settings/mod.rs` | 各一行：启动、停止、登记模块 |
| `native/host/src/guard.rs` | `incident_over`：问题解决后撤掉应用里的提示 |
| `scripts/jlc-adapter.py`、`deploy/jlc-adapter-python.lock.json`（新） | 组装 `jlc-adapter/` 和随包 Python；`pin` 填写 sha256 |
| `.github/workflows/release.yml` | 两个打包步骤各调用一次脚本，并把文件列入必检项；macOS 公证时一并提交 |
| `scripts/dev-build.sh`、`scripts/dev-cut.sh` | 开发构建也带上；取不到 Python 时只警告 |
| `scripts/licenses.sh`、`deploy/licenses/` | Python 的许可证 |
| `test/update/rc-smoke.sh` | 用装好的包实际启动一次适配服务 |

### 几个要留意的决定

- **不用 `guard::degraded` 报告失败。** 更新后的试用期里，guard 看到新出现的 degraded 项会回滚整个更新，而端口被占不是新版本的错。这里用 `guard::incident`，只提示，不影响更新。
- **端口固定。** 每份报价的记录里存着当时的服务地址，端口一变，旧报价就查不到了。
- **靠标准输入判断 hub 是否还在。** hub 有多处直接 `process::exit`，也可能被强制结束，那时 `kill_on_drop` 不会执行。管道断开在三个系统上都可靠。正常退出时另外会发 SIGTERM；Windows 上还有随 hub 结束的 Job Object。
- **端口上不是适配服务时一个字节也不发**，包括制造文件和报价 token。用 `curl` 探测：退出码 7（拒绝连接）才算空闲，只有 `/v1/health` 答出 `"service":"jlc-adapter"` 才算自己人。
- **数据目录沿用适配服务的默认位置**，不放进 hub 目录。这样手动启动的和 hub 拉起的看到同一批报价，`price.py` 和 `fill.py` 也不用多带参数。测试用的 hub（设了 `BACKPLANE_AGENTS` 或 `BACKPLANE_ORDER_SERVER`）不会拉起适配服务，所以碰不到这里。
- **命令里写随包 Python 的绝对路径。** 适配服务给 agent 和用户的 `price.py`、`fill.py` 命令也不能依赖系统 Python。

### 私有 order server

这个分支不再默认指向私有服务器 `https://2.29.106.88`。已经显式设过 `order.server` 的继续用原来的地址；以前没设过、靠默认值下单的，更新后会改用本机的适配服务。更新前做的报价仍按记录里的旧地址跟踪。

## 可选优化（未实施）

下面是让界面更贴合嘉立创流程的可选改动，行号对应提交 `5dfe7015d`，建议的代码没有编译过。

共同要求：

- 向其他 order server 下单的行为不能变。所有新行为都由服务返回的新字段触发，字段缺失时与现在完全一样。
- hub 决定文字，GPUI 与 iOS、Android 都只画 hub 给的内容，三端要一起核对。
- 新的界面文字要进 `i18n/en.msg`、`es.msg`、`ja.msg`，并按 `docs/i18n/README.md` 运行生成脚本。

### 1. 币种符号

**现状**：`pay_label` 以 `Buy now · ` 开头时，总价就是其后的文字，所以 ¥ 已经能正确显示。只有标签换了写法才会退回写死的 `$`（`order_view.rs:189` `total_of`）。

**位置**：`native/host/src/settings/order_view.rs` 的 `total_of` 与 `:201` `sum`。

**建议**：读服务已经在返回的 `quote.currency`，不认识或缺失时仍用 `$`。

```rust
fn symbol(q: &Value) -> &'static str { match sv(&q["quote"], "currency") { "CNY" => "¥", _ => "$" } }
```

`total_of` 加一个符号参数，由 `sum` 传入。`order.quote.<thread>` 存的是格式化后的字符串，客户端不用改。这一项是第 2 项的前提。

**测试**：`Buy now · ¥5.00`、无标签加 `CNY`、无标签无币种（仍是 `$9`）各一条；现有的 `total_of` 断言保持通过。

### 2. “Buy now”改为“去嘉立创下单”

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

### 3. 设置里加 `order.server` 输入框

一体安装后普通用户用不到，只对要换服务器的人有用。

- `native/host/src/present/settings.rs:501` `ordering()`：在 Ordering 打开时加一行地址输入，写法照抄同文件的 `webhook()`；`:2323` 的 `"hook-url"` 动作旁加一个 `"order-server"`。
- `native/host/src/state/policy.rs:42`：精简状态保留的设置名单里没有 `order.server`，要确认设置页读得到它。
- 保存前用 `settings::fab::server_host(&raw)` 校验，空值直接存。`present/` 也会被 `src/bin/screen-audit.rs` 单独编译，那里没有 `settings/fab.rs`，要把这个纯函数移到 `settings/order_view.rs`。
- 测试：合法地址会发 `setting.set`；`http://192.168.1.2` 这类被拒绝并标红；清空后恢复默认。
