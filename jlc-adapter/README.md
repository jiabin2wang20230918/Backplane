# jlc-adapter：本地嘉立创 / JLCPCB 下单适配服务

Backplane 的 Buy it 把制造文件发给一个 order server。这个目录就是这个分支默认的 order server：在本机回环地址上实现 hub 期望的 HTTP 契约，把 kicad-cli 导出的文件转成嘉立创能直接收的 Gerber zip、BOM 和 CPL，保存从嘉立创页面读到的实时价，并打开一个本地核对页。

**分工：我们上传文件、填写表单，你核对、提交和付款。** 上传和填单由单独的命令 `fill.py` 完成，要你在终端里亲自运行并确认，见「上传和填单」。它停在提交订单之前，从不付款。适配服务本身从不访问外网。

**价格：由 Codex 或 Claude Code 用 browser-use 从嘉立创页面读取后写回。** 没有本地价格表；没有写回就不显示金额，见「实时报价」。

只用 Python 3 标准库，目标版本 3.9 及以上；安装包自带 Python，用户不用另装。自动上传填单另外需要本机装有 Chrome、Chromium 或 Edge；没有时服务照常运行，也能生成计划。

## 一体安装

**装好 Backplane 就能用。** 不用另外启动适配服务，不用装 Python，不用设 `order.server` 或 `BACKPLANE_ORDER_SERVER`，也不用选站点。默认是国内站，地址是 `http://127.0.0.1:8787`。更新 Backplane 时，适配服务和它的 Python 一起更新。

### 启动和退出

1. hub 启动，先看 8787 端口上有什么。
2. 端口空着，就用随包的 Python 拉起适配服务，等它答应 `/v1/health`，然后才继续跟踪以前的订单。
3. 适配服务中途退出时，hub 按 1、5、30、60 秒的间隔重新拉起。
4. hub 退出时停掉自己拉起的那个进程。hub 崩溃或被强制结束时，它和适配服务之间的管道会断开，适配服务也随之退出。

| 8787 上是什么 | hub 怎么做 |
|---|---|
| 没有程序 | 拉起自己的一份 |
| 已经是适配服务（手动启动的，或另一个 hub 拉起的） | 直接用，不再起一份，退出时也不停它。它消失后，hub 拉起自己的 |
| 别的程序 | 不动对方，也不换端口，不向它发送任何内容。每 30 秒再看一次，端口空出来就自动启动 |

适配服务没有起来时，可以从三处看到：应用里的提示 “Order service is not running: …”；下单和估价返回的原因；hub 日志里含 “order service” 的行（不分大小写）。适配服务自己的输出在 hub 目录的 `jlc-adapter.log`，每次启动会重写。

日志副本（`BACKPLANE_COPY=1`）、安全模式、测试用的 hub，以及用 `BACKPLANE_ORDER_SERVER` 换掉默认地址的 hub，都不拉起适配服务。

### 文件在哪里

发布包里，适配服务与 hub 在同一个版本目录：

| 系统 | 版本目录 | 随包 Python |
|---|---|---|
| macOS（Apple 芯片） | `~/.local/share/backplane/builds/<版本>/` | `jlc-adapter/python/bin/python3` |
| Linux（x64、arm64） | 同上 | `jlc-adapter/python/bin/python3` |
| Windows x64 | `%LOCALAPPDATA%\Backplane\builds\<版本>\` | `jlc-adapter\python\python.exe` |

hub 只按自己所在的目录拼出上面的完整路径，**从不按名字在 PATH 里找 Python**，所以碰不到 macOS 上会弹安装窗口的 `/usr/bin/python3`。随包 Python 不存在时，适配服务不启动并写明原因，不会退回系统 Python。它带 `-I` 运行，不受本机 Python 设置影响。

核对页和报价里给出的 `price.py`、`fill.py` 命令，已经写好随包 Python 的绝对路径，照抄即可。本文其他地方写的 `python3 jlc-adapter/…` 是在仓库里运行的写法。

### 想改默认行为时

都不是安装步骤。

- **换成别的服务**：设置 `order.server`。已经设过的地址继续有效，优先于默认地址和环境变量。
- **国际站**：让 hub 带着环境变量 `JLC_ADAPTER_SITE=intl` 启动。下面表格里的其他环境变量也会传给适配服务，但端口固定为 8787。
- **自己运行一份**：先在 8787 上手动启动，hub 会直接复用。

### 打包

发布流程在每个平台上运行：

```sh
python3 scripts/jlc-adapter.py build <包目录>/jlc-adapter --target darwin-arm64
```

它复制这个目录（不含测试），再放入 [python-build-standalone](https://github.com/astral-sh/python-build-standalone) 的 CPython。版本和各平台的 sha256 固定在 `deploy/jlc-adapter-python.lock.json`，对不上就停。pip、Tk、测试等用不到的部分不带；归档里的链接也不带，因为更新器拒收含链接的包。目标平台就是本机时，会实际启动一次。

**`deploy/jlc-adapter-python.lock.json` 里的 sha256 还是空的，填好之前打包会失败。** 在能联网的机器上运行一次，检查后提交这个文件：

```sh
python3 scripts/jlc-adapter.py pin    # 换版本时加 --release <发布日期> --python <版本>
```

## 手动运行

开发时，或想自己指定参数时用。在仓库根目录：

```sh
# macOS / Linux：国内站（¥）
python3 jlc-adapter/run.py
# 国际站（$）
python3 jlc-adapter/run.py --site intl
```

```powershell
# Windows
py -3 jlc-adapter\run.py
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
| `--max-upload-mb` | `JLC_ADAPTER_MAX_UPLOAD_MB` | `100` | |
| `--quote-ttl-days` | `JLC_ADAPTER_QUOTE_TTL_DAYS` | `7` | 未确认的报价多少天后过期 |
| `--exit-on-stdin-close` | 无 | 关 | 标准输入关闭时退出，供 hub 使用 |

命令行参数优先于环境变量。

## 在 Backplane 里下单

1. Ordering 默认是打开的，关过的话在 Settings → Ordering 里打开。Price estimates 可以不开：这里没有上传前的估价，打开后只会显示 “estimate incomplete” 和原因。
2. 项目里按 Buy it。发送文件前的确认卡会写着 “Backplane's quote service (127.0.0.1:8787)”，也就是本机的适配服务。
3. 文件整理好后，订单卡先显示 “Can't be priced right now — ask again later”，这时还没有金额。不用按 Re-quote，让 Codex 或 Claude Code 按「实时报价」读取价格并写回。
4. 写回后约一分钟，订单卡出现 Buy now · ¥X，它会打开本地核对页。

切换站点要重启适配服务，已有的报价保留它原来的站点。hub 会缓存估价（10 分钟内直接用，24 小时内先显示旧值再刷新），所以从旧版本升级后，可能短时间还显示以前的规则价。

**改 `order.server`。** 设置界面里没有这一项。hub 运行时，用仓库自带的脚本发一次 `setting.set`，需要 bun，或自带 WebSocket 的较新 Node。值必须是 https 地址，或本机的 http 地址；设为 `""` 就恢复默认：

```sh
# macOS 默认安装的 hub 目录；Linux 是 ~/.backplane/hub，Windows 是 %USERPROFILE%\AppData\Roaming\Backplane\hub
HUB="$HOME/Library/Application Support/Backplane/hub"
cat "$HUB/hub.lock"        # 内容为 "<pid> <端口> flock"，中间那个数是端口
node scripts/hub-rpc.mjs "$HUB/token" ws://127.0.0.1:<端口> setting.set '{"key":"order.server","value":"https://order.example.com"}'
```

环境变量 `BACKPLANE_ORDER_SERVER` 只替换默认地址，`order.server` 有值时以设置为准。

**从手机或其他电脑打开核对页**：链接是 `order.server` 拼出来的，`127.0.0.1` 只在本机有效。需要时保持回环监听，用 `tailscale serve --bg --https=<空闲端口> http://127.0.0.1:8787` 转发，把 `order.server` 设为对应的 `https://` 地址，并让 hub 带着环境变量 `JLC_ADAPTER_ALLOW_HOSTS=<机器名>.<tailnet>.ts.net` 启动。

## 核对页

`GET /q/<id>?t=<token>`，内容有目标站点、工艺参数（注明哪些是默认值）、实时报价（没有时说明原因）、BOM 状态表、BOM / CPL 离线核对结果、下载按钮、下单页链接、制造备注，以及 Gerber 包里放了什么、没放什么。

BOM 每行的状态：

| 状态 | 含义 |
|---|---|
| 已有编号 | 有格式正确的 LCSC 编号，且与其他行不冲突 |
| 缺失 | 没有 LCSC 编号，要在嘉立创页面手工选料 |
| 存疑 | 编号格式不对、一格多个编号、数量与位号数不符、位号重复、同一编号用在不同 Value 或封装上、Value 写着 DNP |
| 不贴 | DNP 列为真，不进 BOM |

“已有编号”只说明格式和一致性，**没有联网核实型号、封装和库存**。

按钮只在本地记状态：“我已核对，确认”会锁定制造备注；“我已在嘉立创完成下单”之后 hub 才显示 Ordered；之后可以标记发货（带运单号）和收货。这些状态不会从嘉立创自动同步。制造备注只有在用 `fill.py` 时才会填进国内站的“PCB订单备注”，JLCPCB 和 SMT 页面请自己粘贴。

“去下单”一节还有填单计划的摘要和真正上传要运行的命令。页面本身没有上传按钮，也不能触发上传。`GET /q/<id>/plan.json?t=<token>` 给出完整计划。

### BOM / CPL 离线核对

要贴装的板子生成 BOM 和 CPL 之后，适配服务会用 `skills/jlc-pcb-smt/scripts/check_bom_cpl.py` 核对这两个文件，结果列在该板的 BOM 表下面。提示里的“文件名:行号”对应下载到的文件。

| 页面显示 | 含义 | 怎么办 |
|---|---|---|
| 0 个错误 | 位号一一对应，列、数字和贴装面都读得懂 | 继续核对下面“不检查”的内容 |
| 错误 | 位号重复或写法不支持、坐标或角度不是数字、`仅 BOM`（没有坐标）、`仅 CPL`（不在 BOM 里）等 | 上传前先查清原因 |
| 警告 | 没有 C 编号的行。本服务会把格式不对的编号留空，所以“存疑”的行也可能在这里 | 在嘉立创页面人工选料 |
| 没能核对 | 脚本报 `无法检查: …`、超过 20 秒、缺失或输出异常，页面写明原因 | 自己检查这两个文件 |

`仅 CPL` 常见的来源是基准点，以及标了 DNP 却仍在坐标文件里的器件。它们不会被适配服务自动删掉，请确认确实不贴。

有错误或没能核对时，报价照常完成，“请留意”里多一条提醒，不影响写回价格、Buy now 和确认按钮，由你判断。每类最多列 100 条，总数照实显示。

核对是离线、只读的：脚本在单独的进程里读临时目录中的副本，用完即删，下载的文件不会被改动。它**不检查**库存、型号和封装是否正确、坐标的绝对位置、旋转角度，也发现不了 BOM 和 CPL 共同漏掉的器件。脚本支持的 `--side`、`--exclude`、`--expected-count` 需要一份独立的清单才有意义，这里没有传；有清单时请照下面技能里的写法自己跑一遍。

## 上传和填单

| 谁 | 做什么 |
|---|---|
| `fill.py` | 打开下单页，上传 Gerber、BOM、CPL，填已知的工艺和数量，填完停下，列出没填的项 |
| 你 | 登录、验证码、查重，决定没填的参数，点“下一步 / NEXT”，核对料号和方向，提交订单，付款 |

### 1. 生成计划（不联网）

```sh
python3 jlc-adapter/fill.py list                       # 本机有哪些报价
python3 jlc-adapter/fill.py plan <报价编号>            # 也可以写 latest
python3 jlc-adapter/fill.py plan <报价编号> --json     # 给程序看
python3 jlc-adapter/fill.py plan <报价编号> --site intl   # 换成另一个站点的计划
```

适配服务用了别的 `--data-dir` 时，这里也要加上同一个。计划包含站点、板名、数量、贴片数量、要上传的文件（绝对路径和 sha256）、每个参数的状态、离线核对里要人工确认的问题、制造备注，以及逐条的操作步骤。参数有五种状态，**只有第一种会自动填**：

| 状态 | 含义 |
|---|---|
| 会替你填 | 订单明确写了，或从 Gerber、CPL 里量出来的，并且页面上有完全对应的选项 |
| 已知，要你选 | 值已知，但页面上没有完全对应的选项。例如国内站的黑色只有“哑黑色”，半孔还要选几边 |
| 默认值，没有填 | 订单没写，列出的只是目录里的默认值，页面上仍写作“估价默认值” |
| 有冲突，没有填 | 两处对不上，例如订单的板厚与 KiCad 叠层不同 |
| 未知，没有填 | 订单里没有这项信息，例如过孔工艺、阻抗、是否确认生产稿 |

想让更多参数自动填，就在 Backplane 下单时把板厚、颜色、表面处理、铜厚写明，再重新报价。

文件缺失、在生成之后被改过、报价没就绪时，不会给出半份计划，而是报错并指出是哪个文件。报价有 `problems`、已过期或已标记下单时，仍能看计划，但不能上传。

### 2. 真正上传

```sh
python3 jlc-adapter/fill.py upload <报价编号>               # 国内站：PCB；国际站：PCB 和贴片
python3 jlc-adapter/fill.py upload <报价编号> --stage smt   # 国内站：PCB 订单审核通过后，上传 BOM 和 CPL
```

不止一块板时加 `--board <板名>`；浏览器不在默认位置时用 `--browser <路径>` 或环境变量 `JLC_ADAPTER_BROWSER`。

1. 必须在终端里运行。它先列出完整计划，你**输入站点网址**（`jlc.com` 或 `jlcpcb.com`）才会继续，输入别的内容就什么也不做。
2. 打开一个空白的浏览器窗口，先停下，等你登录、关掉公告和新手引导、确认没有旧订单，再回终端按回车。
3. 上传文件，逐项填写，每一步都打印结果，填完再回读一遍。
4. 停下并列出没填上的项，以及要你决定的项和网站自己的预选值。**预选值不是我们填的，请逐项看过。**
5. 窗口留给你核对、提交和付款。关掉窗口后，临时配置连同登录状态一起删除，所以每次都要重新登录。

### 停在哪一步

| 站点 | 停下的位置 | 之后由你做 |
|---|---|---|
| 国内站 PCB | PCB 参数填完，“检查订单 / 提交订单”之前 | 补参数、提交、付款 |
| 国内站 SMT | 你选好 PCB 订单并点“上传BOM和坐标”后，两张表和贴片数量、焊接层填完，“下一步”之前 | BOM 匹配、核对料号和方向、提交、付款 |
| 国际站 | 填完 PCB 先停，等你打开 PCB Assembly 开关；填完贴片参数再停，等你点 NEXT；放好 BOM 和 CPL 后停下 | 处理 BOM、核对料号和方向、加购物车、付款 |

遇到下面的情况会提前停下，写明是第几步和原因；你处理好后按回车从同一步继续，输入 `q` 就不再自动填：需要登录、验证码、有弹窗或遮挡、页面上已经有旧文件、地址像是在改旧订单、已经到了购物车或付款页、找不到唯一的上传控件。上传这一步还可以输入 `s`，表示你自己上传，跳过它继续填。

程序只会做六种动作：打开计划里的下单页、放文件、在指定标签下点文字完全一致的选项、填尺寸、填备注、等你。没有“点任意按钮”的能力；文字里含提交、付款、购物车、下一步、生产稿、DFM、取消、删除等的内容，在生成计划时和点击前各拦一次。

### 页面依据

表单的标签和选项写在 `jlc_adapter/forms.py`。2026-12-25 用空白浏览器在**未登录、未上传**的公开页面上核对过，网站改版后要更新这个文件。

| 部分 | 核实情况 |
|---|---|
| 国内站 PCB 表单 | 层数、尺寸、数量、是否贴片、板厚、颜色、喷镀实际填过并回读一致 |
| 国际站 PCB 表单 | 层数、数量、板厚、颜色、表面处理、铜厚、半孔、交付方式实际填过并回读一致 |
| 国内站 Gerber 上传控件 | **没见到**：未登录时页面上没有。登录后如果也不在这一页，会停在上传这一步，可以自己上传后输入 `s` |
| 国际站 Gerber 上传控件 | 找得到，没有真的传过文件 |
| 国内站 SMT 页 | 见过“焊接层”的选项；登录后才出现的贴片数量选项、BOM / CPL 控件没见过 |
| 国际站 PCB Assembly 参数和 BOM / CPL 页 | 要先上传 Gerber 才出现，**没见过**，标签按已知写法填的 |

没核实的部分对不上时，只会停下或列进“没有填上”，不会改点别的。

## 嘉立创下单技能

`skills/jlc-live-quote/` 是读取实时价并写回的操作说明，它引用下面这份技能和你机器上的 browser-use，不含两者的副本。

`skills/jlc-pcb-smt/` 是“嘉立创 PCB 打样、SMT 贴片与立创商城散件采购”技能的原样副本（逐字节一致），包括 `SKILL.md`、工艺与贴片检查表、立创商城采购说明、BOM/CPL 核对脚本、采购 BOM 生成脚本和 `agents/openai.yaml`。适配服务只用其中的 BOM/CPL 核对脚本，其余是给 agent 和人看的操作说明。

**为什么放在这里，而不是 `deploy/skills/`：**

- `deploy/skills/` 里的技能会编译进 hub 发给所有用户，每个文件都要在 Rust 的清单（`native/host/crates/bp-bundled/src/lib.rs`）里登记。只放文件不登记，看起来像内置技能，实际不会安装。
- 这个技能只适用于自己在嘉立创下单的人，与内置 `backplane-buy` 的“不联系制造商、不说出制造商名字”相反，不适合默认发给所有人。因此 `backplane-buy` 也没有改动。
- 适配服务按自身位置找脚本，两者放在一起，单独拷走 `jlc-adapter/` 也能用。

**怎么用**：让 agent 直接读 `jlc-adapter/skills/jlc-pcb-smt/SKILL.md`；或在 Backplane 里让 agent 用 `skill_add` 登记，`local_path` 填这个目录的绝对路径（含脚本，会请你确认一次）。

**确认边界不变**：PCB 提交、SMT 提交、商城加购、商城提交、付款、生产稿放行、DFM 最终提交、取消、删除、替料，每一项都要由你分别确认；登录、验证码和支付验证由你自己完成，不保存登录凭据。`fill.py` 里的确认只授权上传文件和填写草稿；核对页上的“我已核对，确认”只是本地记录，两者都**不代表**对以上任何一项的授权。

**更新 `jlc-pcb-smt`**：把新版整个目录原样覆盖过来，不要在这里单独修改，然后跑一遍测试。脚本的输出格式变了时，核对会显示“没能核对”，需要同步改 `jlc_adapter/preflight.py`。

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

## 实时报价

**没有本地价格表，适配服务不估价。** 金额只有一个来源：Codex 或 Claude Code 用自己的 browser-use 技能，从嘉立创官网或 jlc-assistant 的页面上读到价格，再用 `price.py` 写回。没有写回，就不显示金额。

| 谁 | 做什么 |
|---|---|
| 适配服务 | 准备制造文件、离线核对、保存并显示写回的价格。不打开浏览器，不调用 browser-use |
| Codex / Claude Code | 按 `skills/jlc-live-quote/SKILL.md` 打开页面、读取账单、写回，停在提交和付款之前 |
| 你 | 同意上传、登录、确认提交和付款 |

报价做好后，适配服务会把原因和起始命令放进 `unavailable`，hub 会转告项目里的 agent。你也可以直接说：“按 jlc-adapter/skills/jlc-live-quote/SKILL.md 读取 q_… 的实时价并写回”。

```sh
python3 jlc-adapter/price.py list                             # 本机有哪些报价
python3 jlc-adapter/price.py show <报价编号>                   # 要上传的文件、参数、写回模板
python3 jlc-adapter/price.py set <报价编号> --from price.json   # 写回；--from - 从标准输入读
python3 jlc-adapter/price.py fail <报价编号> --reason "需要登录"  # 没读到，写明原因
```

适配服务用了别的 `--data-dir` 或 `--quote-ttl-days` 时，这里也要加上同一个。结果是一个 JSON；失败时退出码为 1，标准错误里有原因。字段说明见上面的 SKILL.md。

- **原样采用。** 总价、每行费用、元件单价和库存都照写回的数字显示，不四舍五入，不补数。明细相加与总价对不上时用页面总价，并提醒。
- **写明来历。** 核对页和 hub 的提醒里有来源、站点、读取时间，以及总价不含什么。
- **写错就拒绝。** 缺字段、币种或站点不对、网址不是嘉立创、时间早于报价或在未来、制造文件被改过，都不会写入，原来的记录不变。适配服务只能查这些，不能验证数字真的出自页面。
- **没读到就没有金额。** `fail` 会去掉之前的价格。报价过期后也不再显示价格。旧版本留下的规则价不会再显示。

| 情况 | `POST /v1/estimate` | `GET /v1/quotes/<id>` |
|---|---|---|
| 没有写回 | `label` 为空，`from` 为 `null`，`problems` 说明原因 | `status` 为 `quoted`，`total` 为 `null`，`pay_label` 为空，`unavailable` 说明原因 |
| 已经写回 | 同上，永远不给金额 | `status` 为 `ready`，`total`、`pay_label`、`markdown` 是页面价格，`live` 里有全部明细 |
| 报价有 `problems` | 同上 | `status` 为 `ready`，`total` 为 `null`，先解决问题 |

`/v1/estimate` 只有参数，没有制造文件，而嘉立创要上传文件后才给实时价，所以那里一直没有金额。hub 会显示 “estimate incomplete” 和原因，这是预期的结果。

3D 打印、CNC 和钣金件没有接入：和电路板一起下单时给出提醒，单独下单时报 `problems`。

## 契约对照

以源码为准，核对时的提交是 `5dfe7015d`。`tests/test_contract.py` 会直接读 Rust 源码核对选项键、文件类型和关键常量。

| 接口 | hub 发什么 | 适配服务答什么 | hub 源码（`native/host/src/settings/`） |
|---|---|---|---|
| `GET /v1/health` | `Accept`、`X-Backplane-Version` | `{"ok":true,"pricing":true,"price_source":"jlc-page",…}`；`pricing:false` 会被 hub 当成服务不可用，所以恒为 `true`，不表示有本地价格 | `fab.rs` `fetch_estimate`、`health_got` |
| `POST /v1/estimate` | `X-Backplane-Install`、`X-Backplane-Version`；`{"parts":[{name,kind,qty,options,features}]}` | `{"label":"","parts":[{name,kind,from:null,problems:["原因"],warnings,lead_days:0}]}` | `fab.rs` `look_in`、`row`、`label`、`estimate_extras` |
| `POST /v1/quotes` | 同上两个头加 `Accept`；multipart：`manifest`（普通字段）和多个 `file`（文件名是相对路径） | `202 {"id":"q_…","token":"…","status":"received"}` | `order.rs` `upload`、`go`、`id_ok` |
| `GET /v1/quotes/<id>` | `Authorization: Bearer <token>`、Install、Version | `{"id","status","pilot":false,"quote":{…},"order":null 或 {"status","tracking"}}`；失败时有 `error` | `order.rs` `get`、`poll`、`watch`；`order_view.rs` |
| `POST /v1/quotes/<id>/notes` | 同上加 `Content-Type`；`{"notes":"…"}` | `200 {"ok":true}`；`409` 已确认或已下单 | `order.rs` `notes`、`notes_refused` |
| `GET /q/<id>?t=<token>` | 浏览器打开，链接由 hub 拼 | 核对页 | `order.rs` `pay_of` |

`quote` 的字段：`total`（数字，没有实时价时为 `null`）、`lead_days`（整数，页面没写时为 0）、`pay_label`、`markdown`、`problems`、`unavailable`、`warnings`、`shipping.ddp`；`live` 是附加字段，hub 不读。`problems` 或 `unavailable` 非空时 hub 不给 Buy now。

错误都是 `{"error","detail"}`：`400` 内容不合格（含 sha256 不匹配）、`401` token 不对、`403` 跨站或陌生 Host、`404` 没有这份报价、`409` 状态冲突、`411`/`413` 长度问题。轮询时 hub 只把 `429`、`5xx` 和连不上当作暂时的，其他 `4xx` 会结束等待。

### 只有读源码才知道的几点

- 零件的 `name` 只比较前 64 个字符，所以回答里要同样截断。`from` 不是数字时，hub 显示没有估价，并附上 `problems`。
- hub 只在报价状态变化时更新订单卡，所以没有实时价时答 `quoted`，写回后答 `ready`。如果一直答 `ready`，写回的价格要等 hub 重启才会出现在卡上。
- 卡片上的总价取自 `pay_label` 里 `Buy now · ` 之后的文字，所以显示 ¥ 不用改 hub；换成别的前缀，hub 会退回 `$` 加 `total`。
- 订单的 `status` 只要非空（`cancelled` 除外）就会替换报价状态。因此“已确认”只放在附加字段 `confirmed` 里，否则 Buy now 会消失。

### 与任务描述或文档不同的地方

- `docs/order.md` 提到的 `GET /v1/catalog` 在 hub 里没有调用方，私有实现的返回格式也不在仓库里；这里的格式是自定的。
- 设置界面没有 `order.server` 的入口，一体安装后也用不到，见上文。
- 状态除了 received、analysing、ready、failed，hub 还认 `expired` 和 `quoted`，这里也用到了。
- `409` 时 hub 固定显示“this quote is already paid”，不用服务返回的说明。实际原因可能只是你已在核对页确认，撤销确认就能再改。
- hub 对 `ddp:false` 的说明是“快递会联系你交关税”，这对国内寄国内不成立，所以国内站且收货地为 CN 时返回 `true`，其余都是 `false`。
- 比 hub 多拒绝一类文件名：含冒号的，因为 Windows 解压会出问题。

## 数据存储

| 系统 | 默认目录 |
|---|---|
| macOS | `~/Library/Application Support/jlc-adapter` |
| Linux | `$XDG_DATA_HOME/jlc-adapter`，默认 `~/.local/share/jlc-adapter` |
| Windows | `%LOCALAPPDATA%\jlc-adapter` |

每份报价在 `quotes/<id>/` 下：`record.json`（状态、报价、备注）、`source.zip`（收到的原始文件）、`out/`（转换结果）、`live_price.json`（写回的页面价格）。**数据不会自动删除**，停掉服务后删掉对应目录即可。服务重启后会接着做没做完的报价。

## 安全

- 只监听回环地址。请求的 Host 必须是本机名，防 DNS 重绑定；带 `Origin` 的请求必须同源，别的网页不能借浏览器往这里提交。
- 每份报价有自己的随机 token，磁盘上只存 sha256，访问日志去掉查询串。知道完整链接的人就能打开核对页。
- 收到的文件先对 sha256，全部通过才落盘；原始文件只存在 zip 里，不按外来路径写磁盘。离线核对时，转换后的 BOM 和 CPL 会短暂写进系统临时目录，核对完删除。zip 有个数和解压大小上限。
- 页面转义所有外来文字，没有脚本，CSP 只放行自身样式和同源表单。
- macOS / Linux 上目录为 0700、文件为 0600；Windows 沿用用户目录的权限。
- 写回价格没有 HTTP 接口，只能在本机用 `price.py` 写进数据目录。页面网址只保存到路径，去掉查询串。
- 不保存 `X-Backplane-Install`，不需要也不读取任何嘉立创账号信息。
- `fill.py` 用全新的临时浏览器配置，看不到你平时浏览器里的账号，用完即删。它通过管道控制浏览器，不开放调试端口；只在 `jlc.com`、`jlc-smt.com`、`jlcpcb.com` 的 https 页面上动手；上传前最后一刻再对一次 sha256。
- 报价生成时会记下每个输出文件的 sha256，之后文件被改动，计划会拒绝使用它。更早的报价没有这项记录。

## 扩展

### 下单渠道（`jlc_adapter/providers.py`）

`OrderProvider` 有两个方法：`estimate(part)` 和 `quote(manifest, parts)`，都不产生金额。默认的 `PackageAndJumpProvider` 不联网。`JlcOpenApiProvider` 是预留的空实现，选它会在启动时报错。

接开放平台时要先确认：

- 权限要申请。[JLCPCB API 平台](https://api.jlcpcb.com/docs/api-request-signature)的接口文档需要登录，具体的核价、上传接口和参数请以登录后的文档为准，这里没有核实。国内站是否开放同等接口也需要另行确认。
- 密钥只从环境变量或系统钥匙串读，不进仓库、日志和 `record.json`。
- 只接核价和上传。创建订单要另加一步使用者的明确确认，付款仍留在网站上。
- 联网失败应放进 `unavailable`（hub 会提示稍后再问），不要放进 `problems`。

### 第二套 EDA（`jlc_adapter/eda.py`）

`EdaSource.collect(manifest, files)` 把一次上传变成与 EDA 无关的 `PartFiles`，后面的转换、核对和页面都不用改。默认是 `KicadManifestSource`；`LcedaProCliSource` 是预留的空实现。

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

不联网，数据都在测试里构造，服务用随机端口和临时目录，结束后关闭。`tests/test_live.py` 检查金额只来自写回的内容，以及适配服务不启动浏览器。填单的执行部分用本机的无头浏览器和一张本地样例页测试（没有 Chrome 系浏览器时跳过），其中会检查提交、购物车、下一步按钮从未被点过。其中一项会启动真的 `run.py` 进程，用 curl 按 hub 的配置写法走完上传、轮询和备注（没有 curl 时跳过）。

## 已知限制

- **读取实时价这一步还没有对着真实页面走过。** 写回、保存和显示用测试数据验证过。开发时没有打开嘉立创、登录或上传。
- 国内站的贴装价格通常要有 PCB 订单后才看得到。没有获准提交时，写回的可能只是裸板价格，核对页会写明不含什么。
- browser-use 控制的是浏览器页面。能否连上 jlc-assistant 桌面程序没有验证，连不上就用官网。
- 价格第二次写回时状态没有变化，订单卡会留着上一次的数字，直到 hub 重启；核对页总是最新的。想让卡片更新，先 `fail`，等一分多钟再 `set`。
- 没有实时价时，hub 固定显示 “ask again later” 和 Re-quote。按 Re-quote 只会再上传一份新报价，价格仍要另外读取。
- **还没有登录过嘉立创或 JLCPCB，也没有真的上传过文件。** 上传之后的步骤只在本地样例页上测过，哪些对照过真实页面见「页面依据」。
- 自动填写只做了普通 FR-4 硬板（`kind` 为 `pcb`）；软板、HDI、铝基板等只有计划。拼板不自动填数量和尺寸，因为单位要由你判断。
- 自动上传填单只支持 macOS 和 Linux，且只在 macOS 上测过。Windows 上可以生成计划。
- 国内站每次都会弹公告和新手引导，因为浏览器配置是全新的，要自己关掉。
- 计划只知道报价里的内容，不读工程里的说明文件。“某些位号不装”“备注必须写进订单”这类要求，要先体现在 BOM / CPL 或制造备注里。
- 还没有用真实的 hub 走过一遍；真实的 kicad-cli 导出只在本机转换和生成过计划。
- **一体安装还没有实测。** hub 的 Rust 改动没有编译过，三个平台都没有打过包，随包 Python 的归档结构是按已知布局写的，要等 `pin` 跑过才算核对。相关测试（`tests/test_bundle.py`）写好后还没有运行。
- 随包 Python 里还有 OpenSSL、libffi 等库，发布包只带了 CPython 的许可证全文和指向上游的说明。正式发布前应补齐这些库的许可证文本。
- 测试只在 macOS（Apple Silicon）上用 Python 3.14 和 3.9 跑过，Linux 和 Windows 没有实测。
- `hub-rpc.mjs` 写入设置的命令来自阅读源码，没有对真实 hub 执行过。
- 嘉立创没有公开完整的 Gerber 文件名识别规则，这里用的是通行的 Protel 扩展名，上传后请看网站的预览。
- hub 界面的 Buy now、Paid 等文案是为原服务写的，见 `HUB_INTEGRATION.md`。
