# transfer-station-signin

AI 公益站 / 中转站**自动登录与每日签到**脚本（Python 3，支持青龙面板）。

目标： 把你每天手动去各个 AI 站点的「签到/领积分/领额度」变成无人值守的定时任务：
脚本自动登录 → 签到 → （可选）抽奖/开盲盒 → 汇总余额变化 → 按统一策略推送通知（面板优先，回退企业微信）。

## 支持的站点类型

| type | 平台家族 | 状态 | 说明 |
| --- | --- | --- | --- |
| `sub2api` | sub2api 系（含各公益站定制分支） | ✅ 已验证 | **星驰API公益站**（api.xingchiapi.com）即此家族，已逐一核对接口并实测 |
| `newapi` | new-api / Veloera / one-api 系 | 🧪 实验性 | 该家族站点众多，首次使用请先 `--dry-run` 验证 |
| `openminds` | OpenMinds 公益站（openminds.one） | ✅ 已验证 | 基于 sub2api 平台，认证体系一致；签到为站长自定义「每日补满额度」接口（`/claim/api/`），响应为裸 JSON |
| `teleagent` | TeleAgent 星辰超级智能体 | ✅ | 积分福利社「每日领取」；X-Token 鉴权；领取静默幂等，靠前后状态复核确认，无证据不报成功 |
| `sheapi` | SheApi（new-api 自定义前端分叉） | ✅ 已验证 | 账号密码+图形验证码 OCR 自动登录/签到；refresh cookie 30 天免登录；需装 `ddddocr` |

> 每个适配器可服务任意多个同家族站点（改 `base_url` 即可）。
> 新增其它家族的站点只需实现一个新的适配器类，见 [docs/add-new-site.md](docs/add-new-site.md)。

## 重要：关于登录方式（先读这里）

sub2api 系站点的登录接口在服务端校验人机验证（Cloudflare Turnstile 等）。
**星驰API公益站已开启 Turnstile**，因此纯账号密码的自动登录会被拒绝（实测返回
`turnstile verification failed`）。本项目对 sub2api 适配器提供三种鉴权模式，按以下优先级自动择优：

| 模式 | 配置字段 | 适用 | 特点 |
| --- | --- | --- | --- |
| **refresh_token**（推荐） | `refresh_token` | 开启验证码的站点 | 手动登录一次抓取；脚本每次运行自动续期并**轮换保存**新 token，长期免维护 |
| access_token | `access_token` | 同上（备用） | 浏览器 localStorage 的 `auth_token`；有效期较短，且可能绑定 IP/UA 会话指纹，跨设备可能失效 |
| 账号密码 | `email` + `password` | 未开启验证码的站点 | 全自动，无需任何 token；站点开了验证码会得到明确报错引导 |

### 获取 Token（一次性的手动操作）

1. 用浏览器正常登录站点（如 https://api.xingchiapi.com/login）。
2. **取 refresh_token（推荐）**：F12 → Application（应用）→ Local Storage → 站点域名 → 键 `refresh_token`，复制其值。（sub2api 家族前端会把 `auth_token`、`refresh_token` 都存进 Local Storage，直接复制即可，无需抓包；已在星驰API公益站实测）
3. **取 access_token（备用）**：同一位置的键 `auth_token`。
4. 把值填进 `config.json`（本地）或青龙环境变量 `TSS_CONFIG_JSON`（面板）。

> 有的站点可能不在 Local Storage 存 refresh_token，可改从：F12 → Network（网络）→ 勾选 Preserve log → 重新登录一次 → `login` 请求 → Response（响应）→ 复制 `data.refresh_token`。

**teleagent 站点取 token**（无自动续期，过期重抓）：F12 → Application → Cookies → `x-token`，整串 cookie 直接粘进来也行（脚本自动抽取）。token 数天过期一次，报「X-Token 无效或已过期」时重抓更新配置即可。

注意：

- refresh token 每次续期都会轮换（旧值立即失效），脚本会自动把新值写入脚本目录的 `state.json`（已被 .gitignore 排除，**请勿提交**）；只要定时任务的运行间隔小于站点的 refresh token 有效期（通常按天计，请保持至少每 1~3 天跑一次），即可一直免维护。
- 脚本首次运行会消耗掉浏览器里的那个 refresh_token（一次性轮换），浏览器会话本身不受影响（其 access_token 仍有效至过期）；此后浏览器若要求重新登录，属于正常现象，不影响脚本自身的续期链（保存在 `state.json` 里）。
- 在浏览器重新登录**不会**使脚本的 token 失效（新登录属于新会话家族）。若想让脚本token作废：站点「个人设置 → 撤销所有会话」或修改密码。
- 如果你清空了 `state.json`、换了运行机器，重新抓一次 refresh_token 即可。
- 报 `TOKEN_EXPIRED` / `REFRESH_TOKEN_INVALID` 时，重新执行上面第 2 步即可。

## 快速开始（本地）

```bash
git clone https://github.com/gray-pigeons/transfer-station-signin.git
cd transfer-station-signin
pip3 install -r requirements.txt
# 只用 sub2api/newapi/teleagent 时可只装: pip3 install requests
# （sheapi 站点的图形验证码自动识别需要 ddddocr，含 onnxruntime 约 50MB）

# 1. 复制示例配置并填入你的账号
cp config.example.json config.json

# 2. 先用 dry-run 验证登录（不会真的签到）
python3 main.py --dry-run

# 3. 正式执行
python3 main.py
```

## 配置说明

配置文件结构（`config.example.json` 有完整示例）；**accounts 数组怎么填、多账号/环境变量/token 格式等详细规则**
见 👉 [账号配置指南（accounts 与环境变量）](docs/account-config.md)：

| 位置 | 字段 | 必填 | 说明 |
| --- | --- | --- | --- |
| `sites[]` | `type` | ✅ | 站点适配器类型：`sub2api` / `newapi` / `openminds` / `teleagent` / `sheapi` |
| | `name` |  | 显示名称（默认取 type） |
| | `base_url` | ✅ | 站点根地址，如 `https://api.xingchiapi.com`（teleagent 固定为官方域名即可） |
| | `enabled` |  | `false` 时跳过该站点 |
| | `lottery` |  | sub2api：签到后自动抽奖（默认 false） |
| | `blind_box` |  | sub2api：自动开盲盒（默认 false） |
| | `api_base` / `app_version` / `verify_delays` |  | teleagent：接口前缀 / 客户端版本号 / 领取后复核等待秒数（默认 0.8/1.8/3.0） |
| | `dedicated_balance` |  | sub2api（星驰）：`true` 时推送主余额+专属余额及分组明细（主 $X · 专属 $Y），默认 false |
| | `captcha_retries` / `quota_per_unit` |  | sheapi：验证码识别失败重试次数（默认 3）/ quota→美元换算基数（默认 500000） |
| | `token_env` |  | 账号从环境变量读取（如 teleagent 填 `TELEAGENT_TOKEN`，详见「环境变量」节），可与 accounts 并存自动去重 |
| | `*_path` |  | 接口路径覆盖（站点改版时无需改代码，如 `checkin_path`、`login_path`） |
| `sites[].accounts[]` | `email` / `username` | ✅* | 账号（sub2api 用 email；newapi / sheapi 用 username） |
| | `password` | ✅* | 密码（无验证码站点可用） |
| | `refresh_token` | ✅* | sub2api 推荐，见上文「获取 Token」 |
| | `access_token` | ✅* | sub2api 备用 |
| | `token` | ✅* | teleagent 的 X-Token（可粘整串 cookie） |
| `notify` | `mode` |  | 推送策略：`panel_first`（默认，面板优先失败回退企业微信）/ `all`（两者都推）/ `custom_only`（只用企业微信），见「消息推送策略」 |
| | `wecom_webhooks` |  | 企业微信群机器人 webhook 地址数组（也可用旧字段 `wecom_webhook` 单个） |
| | `qinglong_notify` |  | 是否走青龙面板通知，默认 `true`（仅在青龙环境生效） |
| | `notify_on_success` / `notify_on_failure` |  | 是否在全部成功/存在失败时推送，默认都 `true` |
| `request` | `timeout` / `retries` |  | 请求超时（秒）与网络错误重试次数，默认 30 / 2 |

\* "email+password" 与 "refresh_token / access_token / token" 至少配置其一。

### 环境变量

| 变量 | 说明 |
| --- | --- |
| `TSS_CONFIG_JSON` | 完整配置 JSON 字符串（**青龙面板推荐方式**） |
| `TSS_CONFIG` | 配置文件路径 |
| `TSS_STATE` | token 状态文件路径（默认脚本目录 `state.json`） |
| `TSS_LOG` | 日志级别（默认 INFO，调试用 DEBUG） |
| `TSS_NOTIFY_TIMEOUT` | 青龙面板通知调用的超时秒数（默认 30；青龙 notify.py 发送无超时保护，网络黑洞时会挂死任务，超时后自动放弃面板渠道并按回退策略走企业微信） |
| `TSS_QINGLONG_NOTIFY_PATH` | 显式指定青龙 notify.py 路径（非标准安装位置时用） |
| `TELEAGENT_TOKEN` | teleagent 站点可用 `token_env` 指向本变量，多账号换行/`&`/`,`分隔，支持 `备注#token` 格式（也可直接粘整串 cookie），详见上文 teleagent 示例 |

> 依赖说明：`requests` 为全项目必需；sheapi 站点额外需要 `ddddocr`（图形验证码 OCR，含 onnxruntime 约 50MB）；本地安装 `pip3 install -r requirements.txt`，青龙面板在「依赖管理 → Python3」添加。

## 青龙面板部署

1. **安装依赖**：面板「依赖管理」→ Python3 → 添加 `requests`；配置了 sheapi 站点再添加 `ddddocr`（含 onnxruntime 约 50MB，装得慢属正常）。
2. **拉取仓库**（含私有仓库认证的完整步骤）👉 **[青龙面板拉取私有仓库指南](docs/qinglong-private-repo.md)**
   - 要点：GitHub 建 Fine-grained 只读 Token → 订阅管理创建订阅（仓库类型=**私有仓库**、拉取方式=**用户名密码/Token**、链接不嵌 token）→ 运行订阅验证。
3. **创建定时任务（只需注册入口脚本 main.py 一个任务）**：
   - 本项目**唯一需要注册的入口**是 `main.py`（一次跑配置里的全部站点），命令 `task <仓库目录>/main.py`，定时规则如 `30 8 * * *`；
   - 「自动创建任务」说明：订阅拉取后青龙会按脚本头部的 `# new Env('任务名')` / `# cron:` 注释自动建任务。本项目只有 `main.py` 带标记；**如果发现青龙把 `sites/teleagent.py` 等其他 py 也建成了任务**（你会在系统通知里看到「teleagent.py -> 添加成功」之类），说明你的青龙版本对仓库脚本全建——**请到「定时任务」里删掉这些多余任务，只保留 main.py 的**（否则 main.py 和 teleagent.py 各自定时都会跑，同一账号签到执行两遍、通知也收两份）；也可以直接关掉订阅的「自动创建任务」改手动建一条 main.py 任务最省心；
   - 任务也可以单独指向某个适配器文件（如 `task <仓库目录>/sites/teleagent.py` 只跑 TeleAgent 站点）：适配器文件被直接运行时会复用 main.py 完整流程只执行该类型站点，命令行参数透传（如末尾加 `--dry-run`）——**但与 main.py 任务二选一，别同时建**；
   - teleagent 还支持「极简模式」：**不配置 TSS_CONFIG_JSON、只建 `TELEAGENT_TOKEN` 环境变量**也能直接运行（自动构造最小配置，通知走 panel_first）。
   > 订阅拉取后的实际目录名是 `<用户名>_<仓库名>_main`（如 `gray-pigeons_transfer-station-signin_main`），命令里的路径以此为准。
4. **配置账号**（二选一）：
   - **推荐**：面板「环境变量」新建 `TSS_CONFIG_JSON`，值为完整配置 JSON（与 `config.json` 内容一致，一行即可）；
   - 或把 `config.json` 放到脚本项目目录 `/ql/data/scripts/transfer-station-signin/`（该文件已被 gitignore，git pull 不会动它）；
   - teleagent 的 token 可以不写在 JSON 里：另建环境变量 `TELEAGENT_TOKEN` 存 x-token，`TSS_CONFIG_JSON` 里 teleagent 站点配置 `"token_env": "TELEAGENT_TOKEN"` 即可（多账号支持，见「环境变量」节）。
5. **通知**：默认 `panel_first`——先用青龙面板内置通知（`qinglong_notify: true`），在面板「系统设置 → 通知设置」里配好任一渠道即可（配好后面板自身的系统通知能发出，脚本通知也走同渠道）；面板没配渠道时自动回退 `wecom_webhooks`。想两处同时推送改 `notify.mode: "all"`。详见下节。
6. **验证**：手动点一次任务的「运行」，查看日志；日志里的 `[通知]` 开头的行会写明检测到的渠道与推送结果，没收到推送时先看这几行。

> 时区提示：签到按站点服务器时区（星驰为 Asia/Shanghai）每日重置；青龙容器默认时区若为 UTC，请把 cron 对应前移 8 小时（如 `30 0 * * *`）。

## 消息推送策略（全项目统一）

所有站点适配器共用一套推送链路，由 `notify.mode` 控制（默认 `panel_first`）：

| mode | 行为 |
| --- | --- |
| `panel_first`（默认） | 先走青龙面板通知（面板「通知设置」配任意渠道）；未装 notify.py / 未配渠道 / 调用失败时，自动回退企业微信 webhook，同一事件只推一处 |
| `all` | 青龙面板 + 企业微信同时推送（两处都发） |
| `custom_only` | 只用企业微信 webhook，完全绕过面板通知 |

检测逻辑：青龙面板可用性的判定是「存在 notify.py **且**配了任一渠道（TG_BOT_TOKEN、QYWX_KEY、PUSH_KEY 等 23 个环境变量之一）」，避免 sendNotify 往任务日志里写「无推送渠道」噪音；本地运行无 notify.py 时自动跳过。

## 消息推送示例

成功时企业微信收到（markdown）：

```
## 公益站签到 1/1
执行时间: 2026-11-21 08:30:12

[星驰API公益站] te***@qq.com | 成功 | 签到成功 | 奖励 $600.00 | 主 $1585.61 · 专属 $5.00 → 主 $2185.61 · 专属 $5.00
  - 专属余额[GPT公益] 本周消耗 $14.39，距下一档还需 $14985.61

汇总: 1/1 个账号成功
```

余额展示规则：

- 开启 `dedicated_balance` 的 sub2api 站点显示「主 $X · 专属 $Y」；未开启只显示 `$X`；
- 签到前后余额变化时展示「前 → 后」（奖励到账一目了然），无变化只显示当前值；
- 专属余额分组明细（本周消耗/距下一档）作为附加行进推送。

## 新增站点适配器

多站点扩展是本项目的核心设计：`BaseSite` 抽象 + 注册表，新增一个站点家族只需在
`sites/` 下新增一个类并实现 `login()` / `checkin()`（可选覆写 `balance()` /
`extra_actions()`），具体步骤与模板见 [docs/add-new-site.md](docs/add-new-site.md)。

## 目录结构

```
transfer-station-signin/
├── main.py                 # 入口（含青龙 cron 注释）
├── config.example.json     # 配置示例
├── core/
│   ├── config.py           # 配置加载与校验（文件 / 环境变量）
│   ├── runner.py            # 执行编排与汇总
│   └── state.py             # token 轮换状态持久化（state.json）
├── sites/
│   ├── base.py              # 站点适配器基类（模板流程）
│   ├── sub2api.py           # sub2api 系（星驰API公益站等）
│   ├── openminds.py          # OpenMinds 公益站（sub2api 认证 + 自定义签到接口）
│   ├── newapi.py            # new-api / Veloera 系（实验性）
│   ├── teleagent.py         # TeleAgent 星辰积分福利社
│   └── sheapi.py            # SheApi（图形验证码 OCR 自动登录签到）
├── notifier/
│   ├── wecom.py             # 企业微信群机器人 webhook
│   └── qinglong.py          # 青龙面板 sendNotify 适配（含渠道探测）
├── tests/
│   ├── mock_server.py       # 本地 mock 站点（sub2api/newapi/teleagent/sheapi/webhook）
│   └── test_smoke.py        # 端到端冒烟测试（python tests/test_smoke.py）
└── docs/
    ├── account-config.md    # 账号配置指南（accounts 与环境变量）
    ├── add-new-site.md      # 新增站点指南
    └── qinglong-private-repo.md  # 青龙拉取私有仓库指南
```

## 常见问题

- **任务跑完卡住不动（停在「[通知] 检测到青龙通知渠道变量」之后）**：青龙 notify.py 发送请求无超时，服务器到企业微信接口网络黑洞时永久挂起。现版本已带超时保护（默认 30s，`TSS_NOTIFY_TIMEOUT` 可调），超时自动放弃并回退企业微信 webhook，任务不会再被挂死；被卡住的旧任务在面板点「停止」即可。
- **拉取仓库时自动冒出新任务（如 `_standalone.py -> 添加成功`）**：青龙订阅「自动创建任务」开关对新增 py 文件一律注册（不看内容）。处理：订阅编辑里**关掉该开关**，并到「定时任务」删掉多余任务只留 main.py 的；误注册执行 `_standalone.py` 无害（打印提示即退出）。
- **任务该注册几个脚本？**：只需要**一个入口任务**——`main.py`。青龙会把仓库里所有识别到的脚本建成任务时（系统通知「xxx.py -> 添加成功」），删掉多余任务只留 main.py 的；或关掉订阅的「自动创建任务」手动建。main.py 与 sites/*.py 任务并存会导致同一账号跑两遍。
- **签到执行了两遍（main.py 跑了 teleagent，sites/teleagent.py 又跑一遍）**：两个独立定时任务各自触发所致。删掉其中一个任务（建议删 sites/teleagent.py 的，留 main.py 跑全部站点）。
- **任务跑完没收到推送**：看任务日志里 `[通知]` 开头的行——①`检测到青龙通知渠道变量: QYWX_KEY...`说明面板渠道已注入，继续看调用是否成功；②`未找到青龙 notify 模块`说明 notify.py 位置异常（可用环境变量 `TSS_QINGLONG_NOTIFY_PATH` 指定路径）；③`本轮未通过任何渠道推送`且你确实没配面板渠道，则配 `notify.wecom_webhooks` 或在青龙「系统设置→通知设置」里配好渠道。
- **`ModuleNotFoundError: No module named 'sites'`**：任务命令指到了 `sites/` 下的适配器文件，而代码是旧版本（适配器原本只能被 main.py 导入）。**请更新到最新代码（订阅重新拉取）**——现版本适配器文件可直接运行；推荐任务仍用 `main.py` 一次跑全部站点。
- **登录失败: 站点开启了人机验证…**：站点开了 Turnstile/腾讯验证码，账号密码模式不可用，改配置 `refresh_token`（见上文）。
- **`TOKEN_EXPIRED` / 401**：access_token 过期属正常（脚本会先尝试自动续期）；若 refresh token 也失效（`REFRESH_TOKEN_INVALID`），重新抓一次（浏览器登录 → F12 → Local Storage → `refresh_token`）。
- **`turnstile verification failed`**：说明站点开启了验证码且你配置的是密码模式，同上处理。
- **teleagent 报「X-Token 无效或已过期」**：正常现象，token 数天过期一次，到网页重新抓 x-token 更新配置即可（无自动续期机制）。
- **teleagent 报「领取请求已受理但复核未见生效」**：领取接口静默幂等、无明确回执，脚本坚持无证据不报成功；稍后重跑一次，若已领会报「今日已领」。
- **签到返回字段变化（站点改版）**：各适配器所有接口路径均可通过站点配置 `*_path` 覆盖，无需改代码。
- **通知没收到**：默认 `panel_first`——检查青龙「通知设置」是否配了渠道；没配则自动回退企业微信 webhook（需配置 `wecom_webhooks`）；日志里会打印每轮的策略判定。
- **sheapi「验证码 N 次识别未成功」**：该站登录/签到强制图形验证码，OCR 自动识别偶发失败属正常，重跑一次即可（默认重试 3 次；可在站点配置 `captcha_retries` 调大）。
- **`ModuleNotFoundError: ddddocr`**：用了 sheapi 站点但未装 OCR 依赖：`pip3 install ddddocr`（青龙：依赖管理 → Python3 → 添加）。
- **青龙装 ddddocr 报 `ResolutionImpossible ... onnxruntime`**：青龙是 Alpine（musl）镜像，onnxruntime 只有 glibc 版，musl 环境无解（安装日志 wheel 名带 `musllinux` 即可确认）。解法：换 `whyour/qinglong:debian` 镜像（`/ql/data` 卷不受影响，任务/订阅/环境变量全保留），或 sheapi 单独留在本地跑、青龙只跑其余站点。详见 [青龙文档专门章节](docs/qinglong-private-repo.md)。
- **限流**：登录接口一般限 20 次/分钟，本脚本每日 1~2 次调用，正常使用不会触发。
- **多账号**：一个站点 `accounts` 数组里放多个对象即可，通知会汇总所有账号。

## 免责声明

- 本项目仅用于自动化管理**你自己**的账号的每日签到与奖励领取，请勿用于他人账号或任何违规用途；
- 使用即代表你了解并遵守对应站点的服务条款；站点接口改版可能导致功能失效；
- token 与账号密码只保存在你本地（`config.json` / 环境变量 / `state.json`，均不入库），请妥善保管。

## License

[MIT](LICENSE) © 2026 gray-pigeons

