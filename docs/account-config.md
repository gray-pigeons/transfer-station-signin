# 账号配置指南（accounts 与环境变量）

本文档说明配置文件（`config.json` / 环境变量 `TSS_CONFIG_JSON`）里 `accounts`
数组的填写规则，覆盖三种站点类型、多账号写法、环境变量替代方式与常见问题。

- 面板部署总览见 [README](../README.md#青龙面板部署)
- 私有仓库拉取见 [qinglong-private-repo.md](qinglong-private-repo.md)
- 开发新适配器见 [add-new-site.md](add-new-site.md)

## 核心规则

> **`accounts` 数组里每个 JSON 对象就是一个账号；放几个对象就是几个账号。**

```json
"accounts": [
  { "name": "主号", "token": "token-A" },
  { "name": "小号", "token": "token-B" }
]
```

多账号在通知里逐行汇总，一条推送看到所有账号结果；单个账号失败不会中断其他账号。

## 各站点类型的字段

### 1. `teleagent`（星辰积分福利社）

```json
{
  "type": "teleagent",
  "name": "TeleAgent 星辰（积分福利社）",
  "accounts": [
    { "name": "主号", "token": "eyJhbGciOiJIUzI1NiIs..." },
    { "name": "小号", "token": "eyJhbGciOiJIUzI1NiIs..." }
  ]
}
```

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `name` | 否 | 备注名，仅用于日志/通知区分账号（脱敏显示，如 `主***`）；不填时显示为 `te***` 之类 |
| `token` | ✅ | X-Token 原值，见下方「token 获取」 |

**`token` 字段很宽容**，以下写法都能被自动识别：

| 你粘贴的内容 | 处理方式 |
| --- | --- |
| `eyJhbGciOi...`（纯值） | 直接使用 |
| `Bearer eyJhbGciOi...` | 去掉 Bearer 前缀 |
| `x-token=eyJhbGciOi...` | 去掉 x-token= 前缀 |
| 整串 cookie（`acw_tc=xx; x-token=eyJ...; foo=bar`） | 自动抽取其中 x-token 的值 |
| URL 编码过的值 | 自动解码 |

⚠️ token 每数天过期一次，报「X-Token 无效或已过期」就到网页重抓更新配置（该平台无自动续期机制）。

**token 获取**：`agent.teleai.com.cn` 网页登录 → F12 → Application（应用）→ Cookies → `x-token`。

### 2. `sub2api`（星驰API公益站同族）

```json
{
  "type": "sub2api",
  "name": "星驰API公益站",
  "base_url": "https://api.xingchiapi.com",
  "accounts": [
    { "email": "a@example.com", "refresh_token": "rt_xxxx" },
    { "email": "b@example.com", "refresh_token": "rt_yyyy" }
  ]
}
```

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `email` | 建议填 | 账号标识（用于日志显示与 state.json 区分）；只在密码登录时参与请求 |
| `refresh_token` | ✅* | **推荐**。脚本每次运行自动续期并轮换保存，长期免维护 |
| `access_token` | ✅* | 备用短效 token（浏览器 Local Storage 的 `auth_token`），优先级低于 refresh_token |
| `password` | ✅* | 配合 email 做密码登录，**仅限未开人机验证的同族站点**（星驰不行） |

\* 三种模式至少配其一；都配了就按 **refresh_token → access_token → 密码** 的顺序自动择优。

**token 获取**（sub2api 族）：网页登录 → F12 → Application → Local Storage：
- `refresh_token` 键（推荐）
- `auth_token` 键（即 access_token，备用）

⚠️ ⚠️ **同一账号只能在一处运行**（比如本地和青龙）：refresh_token 每次续期都会轮换，
两处各自的 `state.json` 不互通会互相顶掉。移交青龙后就别在本地跑该账号的 `main.py`。

### 3. `newapi`（new-api / Veloera / one-api 系）

```json
{
  "type": "newapi",
  "base_url": "https://example.com",
  "accounts": [
    { "username": "user-a", "password": "pass-a" },
    { "username": "user-b", "password": "pass-b" }
  ]
}
```

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `username` | ✅ | 用户名（部分站点用邮箱注册，填邮箱亦可，支持 `email` 字段名） |
| `password` | ✅ | 密码 |

该适配器为实验性，首次使用建议先 `python3 main.py --dry-run --site newapi` 验证。

### 4. `sheapi`（SheApi，图形验证码自动识别）

```json
{
  "type": "sheapi",
  "name": "SheApi",
  "accounts": [
    { "username": "your-name", "password": "your-password" }
  ]
}
```

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `username` | ✅ | 用户名 |
| `password` | ✅ | 密码 |

**特点**（与其他站点的关键差异）：

- 该站登录与签到均强制**图形验证码**，适配器用 `ddddocr` OCR 自动识别（需装依赖：
  `pip3 install ddddocr`；青龙：依赖管理 → Python3 → 添加）；
- 登录成功后 refresh cookie 自动持久化到 `state.json`，**30 天内免登录**（无需配置任何 token）；
- OCR 偶发识别失败会自动重拉验证码重试（默认 3 次，站点配置 `captcha_retries` 可调）；
- 站点级可选配置：`quota_per_unit`（默认 500000，余额换算）、`captcha_retries`、`*_path`。

## 环境变量方式（不放 JSON 里的账号）

不想把 token 写进配置 JSON 时，可以用环境变量（teleagent 专属，青龙「环境变量」新建）：

| 环境变量 | 内容 |
| --- | --- |
| `TELEAGENT_TOKEN` | 一个或多个 X-Token，多账号用换行 / `&` / `,` 或 `，`（中文逗号）分隔 |

站点配置改成引用该变量：

```json
{
  "type": "teleagent",
  "token_env": "TELEAGENT_TOKEN",
  "accounts": []
}
```

**环境变量值的格式**（每一段都支持 teleagent 的宽容格式：Bearer / x-token= / 整串 cookie 自动处理）：

```
主号#eyJhbGciOi...
小号#eyJhbGciOi...
小号2&eyJhbGciOi...
```

- `备注#token` —— `#` 前是备注名（用作账号显示），后面是 token；
  JWT 以 `ey` 开头，所以备注里不会和 token 混淆；
- 不写备注时自动叫 `账号1`、`账号2`…；
- 相同 token 自动去重。

> 环境变量名可以自定义：`token_env` 填什么名字就读什么变量，`TELEAGENT_TOKEN` 只是约定。

**极简模式（不写任何配置）**：青龙里如果只建了 `TELEAGENT_TOKEN` 环境变量、没有配 `TSS_CONFIG_JSON` / `TSS_CONFIG` / 也没有 `config.json`，直接运行 `sites/teleagent.py`（任务命令 `task <仓库目录>/sites/teleagent.py`）时会自动构造最小配置运行，行为与独立脚本版一致（通知走 panel_first）；`TELEAGENT_API_BASE` 环境变量可选覆盖接口地址（一般不需要）。适配器文件（`sites/sub2api.py`、`sites/newapi.py` 同理）都支持被直接运行，会复用 main.py 完整流程只执行对应类型的站点。

## accounts 与 token_env 并存

两种来源可以**同时使用**，规则：

1. `accounts` 里的账号 + 环境变量里的账号合并执行；
2. 按 token 值去重（谁先出现保留谁，`accounts` 在前）；
3. 例如：`accounts` 里放长期主号，环境变量里临时加小号，互不冲突。

## 校验行为差异（重要）

| 场景 | 表现 |
| --- | --- |
| `accounts` 为空 **且** 没配 `token_env` | 配置校验直接报错（缺少账号），脚本退出码 2 |
| 配了 `token_env` 但环境变量未设置 | 配置通过，运行时**跳过该站点**并在日志提醒，不影响其它站点执行 |
| `token_env` 与 `accounts` 都为空，但站点 `enabled: false` | 整个站点跳过（禁用状态不校验，可放占位配置） |

## 同站点多账号 vs 多站点实例

两种组织方式都合法，按需选：

```json
{
  "type": "sub2api",
  "base_url": "https://site-a.com",
  "accounts": [
    { "email": "a1@x.com", "refresh_token": "rt1" },
    { "email": "a2@x.com", "refresh_token": "rt2" }
  ]
}
```

```json
{ "sites": [
    { "type": "sub2api", "base_url": "https://site-a.com", "accounts": [ {"email": "a1@x.com", "refresh_token": "rt1"} ] },
    { "type": "sub2api", "base_url": "https://site-b.com", "accounts": [ {"email": "b1@x.com", "refresh_token": "rtB"} ] }
] }
```

- **同站多账号**（上）：一个站点块 + accounts 数组；适合「一个站多个号」；
- **同族多站点**（下）：多个站点块改 `base_url`；适合「多个站各一个号」。两者可以嵌套组合。

## 常见问题

- **「登录失败: 未配置 refresh_token / access_token；未配置 email / password」**：sub2api 账号任何凭证都没填。
- **`ModuleNotFoundError: No module named 'sites'`**：任务命令指到了 `sites/` 下的适配器文件且代码为旧版本；更新到最新代码即可直接运行，推荐入口仍是 `main.py`。
- **「登录失败: 站点开启了人机验证…」**：该站开了 Turnstile 等验证码，密码登录不可用，换 token 模式。
- **teleagent「X-Token 无效或已过期」**：正常过期，网页重抓 x-token 更新（配 token_env 就更新环境变量）。
- **sub2api「REFRESH_TOKEN_INVALID」**：refresh_token 已失效（被另一处运行轮换掉 / 过期 / state.json 被删），
  网页重抓 `refresh_token` 更新配置。
- **只想试跑不想真签到**：`python3 main.py --dry-run`（只登录+查余额）；指定站点用 `--site teleagent`，
  指定账号用 `--account 关键字`。
- **换 token 后旧的怎么办**：teleagent 的 x-token 等它自然过期即可；sub2api 想主动作废用站点
  「个人设置 → 撤销所有会话」或改密码。

## 安全提醒

- `config.json`、`state.json` 均已在 `.gitignore` 中，**确认从不提交**（仓库里 `git check-ignore config.json` 可自检）；
- 环境变量方式在青龙面板里管理，避免 token 散落在多个脚本配置里；
- 日志与推送里的账号均为脱敏显示（`fe***@gmail.com`、`主***`），token 原文不落日志；
- token 泄露的补救：teleagent 等待/重新登录；sub2api 用「撤销所有会话」或改密码。
