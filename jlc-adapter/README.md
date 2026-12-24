# jlc-adapter：本地嘉立创 / JLCPCB 下单适配服务

Backplane 的 Buy it 原本把制造文件发给一个私有的 order server。这个目录是它的本地替代：在本机回环地址上实现 hub 期望的同一套 HTTP 契约，把 kicad-cli 导出的文件转成嘉立创能直接收的 Gerber zip、BOM 和 CPL，给出参考估价，并打开一个本地核对页。

**它不会付款，也不会提交订单。** 上传、选工艺、付款都由你自己在嘉立创（jlc.com）或 JLCPCB（jlcpcb.com）上完成。服务本身从不访问外网。

只用 Python 3 标准库，目标版本 3.9 及以上。

## 启动

在仓库根目录：

```sh
# macOS / Linux：国内站（¥）
python3 jlc-adapter/run.py --site cn
# 国际站（$）
python3 jlc-adapter/run.py --site intl
```

```powershell
# Windows
py -3 jlc-adapter\run.py --site cn
```

默认监听 `http://127.0.0.1:8787`，前台运行，Ctrl-C 退出。启动后检查：

```sh
curl http://127.0.0.1:8787/v1/health
```

| 参数 | 环境变量 | 默认 | 说明 |
|---|---|---|---|
| `--host` | `JLC_ADAPTER_HOST` | `127.0.0.1` | 只接受 `127.0.0.1`、`localhost`、`::1` |
| `--port` | `JLC_ADAPTER_PORT` | `8787` | `0` 为自动选空闲端口 |
| `--site` | `JLC_ADAPTER_SITE` | `cn` | `cn` 或 `intl` |
| `--provider` | `JLC_ADAPTER_PROVIDER` | `package` | 下单渠道，目前只有打包并跳转 |
| `--data-dir` | `JLC_ADAPTER_DATA_DIR` | 见「数据存储」 | |
| `--allow-host` | `JLC_ADAPTER_ALLOW_HOSTS` | 空 | 经反向代理访问时额外接受的 Host 名 |
| `--rotations` | `JLC_ADAPTER_ROTATIONS` | 空 | 器件旋转修正表 |
| `--pricing` | `JLC_ADAPTER_PRICING` | 内置 | 自定义参考价规则表 |
| `--max-upload-mb` | `JLC_ADAPTER_MAX_UPLOAD_MB` | `100` | |
| `--quote-ttl-days` | `JLC_ADAPTER_QUOTE_TTL_DAYS` | `7` | 未确认的报价多少天后过期 |

命令行参数优先于环境变量。

## 接到 Backplane

要改的设置是 `order.server`，值为 `http://127.0.0.1:8787`（hub 允许回环地址用 http，其他地址必须 https）。**目前设置界面里没有这一项**：Settings → Ordering 只有 Ordering 和 Price estimates 两个开关。可以用下面任一种方式。

**方式一：写入设置（推荐，重启后仍有效）。** hub 运行时，用仓库自带的脚本发一次 `setting.set`，需要 bun，或自带 WebSocket 的较新 Node：

```sh
# macOS 默认安装的 hub 目录；Linux 是 ~/.backplane/hub，Windows 是 %USERPROFILE%\AppData\Roaming\Backplane\hub
HUB="$HOME/Library/Application Support/Backplane/hub"
cat "$HUB/hub.lock"        # 内容为 "<pid> <端口> flock"，中间那个数是端口
node scripts/hub-rpc.mjs "$HUB/token" ws://127.0.0.1:<端口> setting.set '{"key":"order.server","value":"http://127.0.0.1:8787"}'
```

把 `value` 设为 `""` 就恢复默认服务器。

**方式二：环境变量。** 启动 hub 之前设置 `BACKPLANE_ORDER_SERVER=http://127.0.0.1:8787`。它只替换默认地址，如果 `order.server` 已经有值，以设置为准。

接好之后：

1. 在 Settings → Ordering 打开 Ordering；要看“from ¥X”再打开 Price estimates（关闭遥测时 hub 不会请求估价）。
2. 项目里按 Buy it。发送文件前的确认卡会写着 “127.0.0.1:8787, NOT Backplane's built-in server”，这是 hub 对任何自设地址的固定提示。
3. 报价好了以后，订单卡上的 Buy now · ¥X 会打开本地核对页。

切换站点要重启适配服务。hub 会缓存估价（10 分钟内直接用，24 小时内先显示旧值再刷新），所以同一端口换站点后，可能短时间还显示原来的币种；两个站点都要用时，开两个端口更清楚。已有的报价保留它原来的站点。

**从手机或其他电脑打开核对页**：链接是 `order.server` 拼出来的，`127.0.0.1` 只在本机有效。需要时保持回环监听，用 `tailscale serve --bg --https=<空闲端口> http://127.0.0.1:8787` 转发，把 `order.server` 设为对应的 `https://` 地址，并用 `--allow-host <机器名>.<tailnet>.ts.net` 启动适配服务。

## 核对页

`GET /q/<id>?t=<token>`，内容有目标站点、工艺参数（注明哪些是默认值）、费用估算、BOM 状态表、BOM / CPL 离线核对结果、下载按钮、下单页链接、制造备注，以及 Gerber 包里放了什么、没放什么。

BOM 每行的状态：

| 状态 | 含义 |
|---|---|
| 已有编号 | 有格式正确的 LCSC 编号，且与其他行不冲突 |
| 缺失 | 没有 LCSC 编号，要在嘉立创页面手工选料 |
| 存疑 | 编号格式不对、一格多个编号、数量与位号数不符、位号重复、同一编号用在不同 Value 或封装上、Value 写着 DNP |
| 不贴 | DNP 列为真，不进 BOM |

“已有编号”只说明格式和一致性，**没有联网核实型号、封装和库存**。

按钮只在本地记状态：“我已核对，确认”会锁定制造备注；“我已在嘉立创完成下单”之后 hub 才显示 Ordered；之后可以标记发货（带运单号）和收货。这些状态不会从嘉立创自动同步。制造备注也不会自动带到嘉立创，下单时请自己粘贴。

### BOM / CPL 离线核对

要贴装的板子生成 BOM 和 CPL 之后，适配服务会用 `skills/jlc-pcb-smt/scripts/check_bom_cpl.py` 核对这两个文件，结果列在该板的 BOM 表下面。提示里的“文件名:行号”对应下载到的文件。

| 页面显示 | 含义 | 怎么办 |
|---|---|---|
| 0 个错误 | 位号一一对应，列、数字和贴装面都读得懂 | 继续核对下面“不检查”的内容 |
| 错误 | 位号重复或写法不支持、坐标或角度不是数字、`仅 BOM`（没有坐标）、`仅 CPL`（不在 BOM 里）等 | 上传前先查清原因 |
| 警告 | 没有 C 编号的行。本服务会把格式不对的编号留空，所以“存疑”的行也可能在这里 | 在嘉立创页面人工选料 |
| 没能核对 | 脚本报 `无法检查: …`、超过 20 秒、缺失或输出异常，页面写明原因 | 自己检查这两个文件 |

`仅 CPL` 常见的来源是基准点，以及标了 DNP 却仍在坐标文件里的器件。它们不会被适配服务自动删掉，请确认确实不贴。

有错误或没能核对时，报价照常完成，“请留意”里多一条提醒，Buy now 和确认按钮不受影响，由你判断。每类最多列 100 条，总数照实显示。

核对是离线、只读的：脚本在单独的进程里读临时目录中的副本，用完即删，下载的文件不会被改动。它**不检查**库存、型号和封装是否正确、坐标的绝对位置、旋转角度，也发现不了 BOM 和 CPL 共同漏掉的器件。脚本支持的 `--side`、`--exclude`、`--expected-count` 需要一份独立的清单才有意义，这里没有传；有清单时请照下面技能里的写法自己跑一遍。

## 嘉立创下单技能

`skills/jlc-pcb-smt/` 是“嘉立创 PCB 打样和 SMT 贴片”技能的原样副本（逐字节一致），包括 `SKILL.md`、两份检查表、核对脚本和 `agents/openai.yaml`。适配服务只用其中的核对脚本，其余是给 agent 和人看的操作说明。

**为什么放在这里，而不是 `deploy/skills/`：**

- `deploy/skills/` 里的技能会编译进 hub 发给所有用户，每个文件都要在 Rust 的清单（`native/host/crates/bp-bundled/src/lib.rs`）里登记。只放文件不登记，看起来像内置技能，实际不会安装。
- 这个技能只适用于自己在嘉立创下单的人，与内置 `backplane-buy` 的“不联系制造商、不说出制造商名字”相反，不适合默认发给所有人。因此 `backplane-buy` 也没有改动。
- 适配服务按自身位置找脚本，两者放在一起，单独拷走 `jlc-adapter/` 也能用。

**怎么用**：让 agent 直接读 `jlc-adapter/skills/jlc-pcb-smt/SKILL.md`；或在 Backplane 里让 agent 用 `skill_add` 登记，`local_path` 填这个目录的绝对路径（含脚本，会请你确认一次）。

**确认边界不变**：PCB 提交、SMT 提交、付款、生产稿放行、DFM 最终提交、取消、删除、替料，每一项都要由你分别确认；登录、验证码和支付验证由你自己完成，不保存登录凭据。核对页上的“我已核对，确认”只是本地记录，**不代表**对以上任何一项的授权。

**更新**：把新版整个目录原样覆盖过来，不要在这里单独修改，然后跑一遍测试。脚本的输出格式变了时，核对会显示“没能核对”，需要同步改 `jlc_adapter/preflight.py`。

## 文件转换

**Gerber。** 按 X2 的 `TF.FileFunction`、KiCad 文件名、Protel 扩展名的顺序判层，文件内容逐字节不变，只改名：

| 层 | 包内文件名 | 层 | 包内文件名 |
|---|---|---|---|
| 顶层 / 底层线路 | `.GTL` / `.GBL` | 顶层 / 底层钢网 | `.GTP` / `.GBP` |
| 内层 1、2… | `.G1`、`.G2`… | 板框（Edge.Cuts） | `.GKO` |
| 顶层 / 底层阻焊 | `.GTS` / `.GBS` | 金属化 / 非金属化孔 | `-PTH.DRL` / `-NPTH.DRL` |
| 顶层 / 底层丝印 | `.GTO` / `.GBO` | | |

装配层、注释层、钻孔图和 `.gbrjob` 不放进包，页面会列出来。认不出的文件原样放入并提醒。没有线路层或板框、内层编号不连续、同一层有两个文件、层数与订单不符时，报价带 `problems`，hub 不给 Buy now。

**BOM。** 输入列是 `Designator, Quantity, Value, Footprint, MPN, Manufacturer, LCSC`，也认 kicad-cli 的原始列名和 `R1-R4` 这种位号区间。输出 `Comment,Designator,Footprint,LCSC Part #`：Comment 取 Value，封装去掉库名；不合格的编号留空，避免错配。

**CPL。** 输入列是 `Designator, Mid X, Mid Y, Rotation, Layer`，也认 `Ref, PosX, PosY, Rot, Side`。输出 `Designator,Mid X,Mid Y,Layer,Rotation`，坐标带 `mm`，层为 `Top` / `Bottom`。

**旋转修正。** KiCad 与嘉立创对部分封装的零度方向定义不同。默认不修正任何器件，请在嘉立创的贴片预览里核对。需要修正时参照 `rotations.example.json` 写一份，用 `--rotations` 指定。LCSC 编号规则优先，其次是第一条匹配的封装正则；`rotate` 直接加到 KiCad 的角度上，顶底两面方向不同的可用 `side` 分开写。

## 参考估价

规则全在 `jlc_adapter/pricing.json`，公式写在文件开头。**这些数字是人工设定的近似值，不是嘉立创或 JLCPCB 的报价**，只用来给出量级，以下单页面最终核价为准。不含元件费、运费和税费；规则没覆盖的加价会写进 `warnings`。3D 打印、CNC 和钣金件不计价：和电路板一起下单时给出提醒，单独下单时报 `problems`。

## 契约对照

以源码为准，核对时的提交是 `5dfe7015d`。`tests/test_contract.py` 会直接读 Rust 源码核对选项键、文件类型和关键常量。

| 接口 | hub 发什么 | 适配服务答什么 | hub 源码（`native/host/src/settings/`） |
|---|---|---|---|
| `GET /v1/health` | `Accept`、`X-Backplane-Version` | `{"ok":true,"pricing":true,…}`；`pricing:false` 会被当成不可用 | `fab.rs` `fetch_estimate`、`health_got` |
| `POST /v1/estimate` | `X-Backplane-Install`、`X-Backplane-Version`；`{"parts":[{name,kind,qty,options,features}]}` | `{"label":"from ¥30.20","parts":[{name,kind,from,problems,warnings,lead_days}]}` | `fab.rs` `look_in`、`row`、`label`、`estimate_extras` |
| `POST /v1/quotes` | 同上两个头加 `Accept`；multipart：`manifest`（普通字段）和多个 `file`（文件名是相对路径） | `202 {"id":"q_…","token":"…","status":"received"}` | `order.rs` `upload`、`go`、`id_ok` |
| `GET /v1/quotes/<id>` | `Authorization: Bearer <token>`、Install、Version | `{"id","status","pilot":false,"quote":{…},"order":null 或 {"status","tracking"}}`；失败时有 `error` | `order.rs` `get`、`poll`、`watch`；`order_view.rs` |
| `POST /v1/quotes/<id>/notes` | 同上加 `Content-Type`；`{"notes":"…"}` | `200 {"ok":true}`；`409` 已确认或已下单 | `order.rs` `notes`、`notes_refused` |
| `GET /q/<id>?t=<token>` | 浏览器打开，链接由 hub 拼 | 核对页 | `order.rs` `pay_of` |

`quote` 的字段：`total`（数字）、`lead_days`（整数）、`pay_label`、`markdown`、`problems`、`unavailable`、`warnings`、`shipping.ddp`。`problems` 或 `unavailable` 非空时 hub 不给 Buy now。

错误都是 `{"error","detail"}`：`400` 内容不合格（含 sha256 不匹配）、`401` token 不对、`403` 跨站或陌生 Host、`404` 没有这份报价、`409` 状态冲突、`411`/`413` 长度问题。轮询时 hub 只把 `429`、`5xx` 和连不上当作暂时的，其他 `4xx` 会结束等待。

### 只有读源码才知道的几点

- 零件的 `name` 只比较前 64 个字符，所以回答里要同样截断；`from` 必须是数字，`lead_days` 必须是整数。
- 估价标签必须以 `from ` 开头。
- 卡片上的总价取自 `pay_label` 里 `Buy now · ` 之后的文字，所以显示 ¥ 不用改 hub；换成别的前缀，hub 会退回 `$` 加 `total`。
- 订单的 `status` 只要非空（`cancelled` 除外）就会替换报价状态。因此“已确认”只放在附加字段 `confirmed` 里，否则 Buy now 会消失。

### 与任务描述或文档不同的地方

- `docs/order.md` 提到的 `GET /v1/catalog` 在 hub 里没有调用方，私有实现的返回格式也不在仓库里；这里的格式是自定的。
- 描述说在 Backplane 设置里配置 `order.server`，实际界面没有入口，见上文。
- 状态除了 received、analysing、ready、failed，hub 还认 `expired`，这里也实现了。
- `409` 时 hub 固定显示“this quote is already paid”，不用服务返回的说明。实际原因可能只是你已在核对页确认，撤销确认就能再改。
- hub 对 `ddp:false` 的说明是“快递会联系你交关税”，这对国内寄国内不成立，所以国内站且收货地为 CN 时返回 `true`，其余都是 `false`。
- 比 hub 多拒绝一类文件名：含冒号的，因为 Windows 解压会出问题。

## 数据存储

| 系统 | 默认目录 |
|---|---|
| macOS | `~/Library/Application Support/jlc-adapter` |
| Linux | `$XDG_DATA_HOME/jlc-adapter`，默认 `~/.local/share/jlc-adapter` |
| Windows | `%LOCALAPPDATA%\jlc-adapter` |

每份报价在 `quotes/<id>/` 下：`record.json`（状态、报价、备注）、`source.zip`（收到的原始文件）、`out/`（转换结果）。**数据不会自动删除**，停掉服务后删掉对应目录即可。服务重启后会接着做没做完的报价。

## 安全

- 只监听回环地址。请求的 Host 必须是本机名，防 DNS 重绑定；带 `Origin` 的请求必须同源，别的网页不能借浏览器往这里提交。
- 每份报价有自己的随机 token，磁盘上只存 sha256，访问日志去掉查询串。知道完整链接的人就能打开核对页。
- 收到的文件先对 sha256，全部通过才落盘；原始文件只存在 zip 里，不按外来路径写磁盘。离线核对时，转换后的 BOM 和 CPL 会短暂写进系统临时目录，核对完删除。zip 有个数和解压大小上限。
- 页面转义所有外来文字，没有脚本，CSP 只放行自身样式和同源表单。
- macOS / Linux 上目录为 0700、文件为 0600；Windows 沿用用户目录的权限。
- 不保存 `X-Backplane-Install`，不需要也不读取任何嘉立创账号信息。

## 扩展

### 下单渠道（`jlc_adapter/providers.py`）

`OrderProvider` 有两个方法：`estimate(part)` 和 `quote(manifest, parts)`。默认的 `PackageAndJumpProvider` 不联网。`JlcOpenApiProvider` 是预留的空实现，选它会在启动时报错。

接开放平台时要先确认：

- 权限要申请。[JLCPCB API 平台](https://api.jlcpcb.com/docs/api-request-signature)的接口文档需要登录，具体的核价、上传接口和参数请以登录后的文档为准，这里没有核实。国内站是否开放同等接口也需要另行确认。
- 密钥只从环境变量或系统钥匙串读，不进仓库、日志和 `record.json`。
- 只接核价和上传。创建订单要另加一步使用者的明确确认，付款仍留在网站上。
- 联网失败应放进 `unavailable`（hub 会提示稍后再问），不要放进 `problems`。

### 第二套 EDA（`jlc_adapter/eda.py`）

`EdaSource.collect(manifest, files)` 把一次上传变成与 EDA 无关的 `PartFiles`，后面的转换、估价和页面都不用改。默认是 `KicadManifestSource`；`LcedaProCliSource` 是预留的空实现。

嘉立创EDA 专业版客户端从 V4.1.70 起自带 `lceda-pro` 命令行（[官方说明](https://prodocs.lceda.cn/cn/api/guide/cli.html)）。它没有现成的导出命令，而是用 `invoke` 在编辑器里执行脚本。按官方文档，接入的路径是：

1. `lceda-pro doctor` 检查环境；`lceda-pro open --path <工程> --headless true` 得到会话 ID。
2. 用 `invoke --session <id> --code-file <脚本>` 打开目标 PCB，再调用 [`PCB_ManufactureData`](https://prodocs.lceda.cn/cn/api/reference/pro-api.pcb_manufacturedata.html) 的 `getGerberFile`、`getBomFile`、`getPickAndPlaceFile`。这些方法目前标为 BETA。
3. 每次调用除了看外层 `ok`，还要检查 `value` 里的业务结果；用完 `session close --destroy`，不要关用户自己打开的窗口。
4. 按同样的目录结构写出 `manifest.json`，加一个字段 `"eda": "lceda-pro"`，再把新的 `EdaSource` 登记到 `SOURCES`。

同一个类里还有 `placePcbOrder`、`placeSmtComponentsOrder` 等下单方法，接入时**不要调用**。以上只读过文档，没有实测。

## 测试

```sh
python3 -m unittest discover -s jlc-adapter -v
```

不联网，数据都在测试里构造，服务用随机端口和临时目录，结束后关闭。其中一项会启动真的 `run.py` 进程，用 curl 按 hub 的配置写法走完上传、轮询和备注（没有 curl 时跳过）。

## 已知限制

- 还没有用真实的 hub 和真实的 kicad-cli 导出走过一遍，也没有把转换结果上传到嘉立创验证；样例是按 KiCad 的格式手工构造的。
- 测试只在 macOS（Apple Silicon）加 Python 3.14 上跑过。3.9 只做了语法检查，Linux 和 Windows 没有实测。
- `hub-rpc.mjs` 写入设置的命令来自阅读源码，没有对真实 hub 执行过。
- 嘉立创没有公开完整的 Gerber 文件名识别规则，这里用的是通行的 Protel 扩展名，上传后请看网站的预览。
- hub 界面的 Buy now、Paid 等文案是为原服务写的，见 `HUB_INTEGRATION.md`。
