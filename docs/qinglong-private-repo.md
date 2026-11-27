# 青龙面板拉取私有仓库指南

本文档说明如何让青龙面板正确拉取 GitHub **私有仓库**（公开仓库的步骤是其子集，去掉认证即可）。
对应的「青龙面板部署」总览见 [README](../README.md#青龙面板部署)；账号（accounts/环境变量）怎么填见
[account-config.md](account-config.md)。

## 目录

1. [整体流程](#整体流程)
2. [第 1 步：创建 GitHub 只读 Token](#第-1-步创建-github-只读-token)
3. [第 2 步：青龙创建订阅](#第-2-步青龙创建订阅)
4. [第 3 步：验证拉取](#第-3-步验证拉取)
5. [常见报错与处理](#常见报错与处理)
6. [备选方案](#备选方案)

## 整体流程

```
GitHub 建 Fine-grained Token（仅本仓库、Contents 只读）
        │
        ▼
青龙「订阅管理」创建订阅（仓库类型=私有仓库，拉取方式=用户名密码/Token）
        │
        ▼
青龙后台自动拉取仓库 → scripts/transfer-station-signin/
        │
        ▼
配依赖(requests) + 环境变量(TSS_CONFIG_JSON 等) → 定时任务运行
```

## 第 1 步：创建 GitHub 只读 Token

在 GitHub 上创建一个**仅能读取本仓库**的 Fine-grained Token：

1. 打开 <https://github.com/settings/personal-access-tokens/new>
   （路径：GitHub 右上角头像 → Settings → Developer settings →
   Personal access tokens → Fine-grained tokens → Generate new token）
2. 填写：
   - **Token name**：如 `qinglong-pull-readonly`（随意）
   - **Expiration**：建议 90 天或自定义（到期需换新并更新青龙里的密码字段）
3. **Repository access**：选 **Only select repositories** → 选中 `transfer-station-signin`
   ⚠️ 不要选 All repositories，遵守最小权限原则。
4. **Permissions** → Repository permissions → **Contents** 设为 **Read-only**
   （只拉代码不需要写权限，其它权限保持 No access）
5. 点 **Generate token**，复制生成的 token（`github_pat_` 开头）。

> 安全说明：该 token 即使泄露，最多只能被人**读取**这一个仓库，不能改代码、不能访问你的其它仓库。
> 想吊销随时回 Settings → Developer settings 里删除。

## 第 2 步：青龙创建订阅

青龙面板 → **订阅管理** → **创建订阅**，按下表填写：

| 字段 | 填写值 | 说明 |
| --- | --- | --- |
| 名称 | `transfer-station-signin` | 随意，便于辨认 |
| **仓库类型** | **私有仓库** | 公开仓库则选「公开仓库」（无需认证，跳过用户名/密码） |
| 链接 | `https://github.com/gray-pigeons/transfer-station-signin.git` | **干净的 URL，不要嵌 token**（见下方说明） |
| 分支 | `main` | |
| **拉取方式** | **用户名密码/Token** | 「私钥(SSH)」方式见文末备选说明 |
| 用户名 | `gray-pigeons` | 你的 GitHub 用户名 |
| 密码/Token | 粘贴第 1 步生成的 `github_pat_...` | |
| 定时规则 | `0 7 * * *`（示例） | 每天早上检查一次远端更新；也可留空只手动拉 |
| 自动创建任务 | 可不勾 | 本项目只需注册 main.py 一个入口任务；勾了自动创建后若发现青龙把 sites/*.py 等其他脚本也建成了任务（系统通知「xxx.py -> 添加成功」），请删掉多余任务只留 main.py 的，或保持不勾手动建一条 |
| 拉取前后执行脚本 | 留空 | 本项目无前置依赖命令（requests 在面板依赖管理里装） |

> **为什么不在链接里嵌 token？**（形如 `https://<token>@github.com/...`）
> 那是没有专门认证字段时的写法。既然面板提供了「用户名密码/Token」方式，
> 就把凭证放专用字段里，链接保持干净——两种写法二选一，**不要同时用**。

## 第 3 步：验证拉取

1. 保存订阅后，点订阅条目的「**运行**」（或等待定时触发）
2. 到「**脚本管理**」查看是否出现 `transfer-station-signin/` 目录
   （完整结构含 `main.py`、`core/`、`sites/`、`notifier/`、`tests/`、`docs/`）
3. 若勾选了自动创建任务，「定时任务」里应出现任务；**检查只保留 main.py 一个入口任务**（多个并存会导致同一账号跑两遍、通知收两份），没有的话手动新建：命令 `task <仓库目录>/main.py`，定时如 `30 8 * * *`

之后每次 GitHub 上有新提交，订阅触发 `git pull` 即可增量更新；
项目中被 gitignore 的文件（`config.json`、`state.json`）不会被拉取覆盖，放心。

## 常见报错与处理

| 报错/现象 | 原因 | 处理 |
| --- | --- | --- |
| `Authentication failed` / `401` | token 权限没勾对或过期 | 回第 1 步确认：Repository access 选中了本仓库、Contents=Read-only；过期则重新生成并更新订阅里的密码字段 |
| `Repository not found` | 仓库名/用户名拼错；或 token 没授权这个仓库 | 核对链接与用户名；确认 token 的 Repository access 包含本仓库 |
| `could not read Username` | 私有仓库但没配认证（选了公开仓库类型） | 订阅编辑里把仓库类型改「私有仓库」、补用户名+Token |
| 长时间无输出/超时 | 服务器连不上 GitHub（大陆常见） | 见备选方案：配代理或改用镜像 |
| 拉取成功但没有任务 | 未勾自动创建任务 | 手动新建，命令 `task <仓库目录>/main.py` |
| 手动点任务运行报 `ModuleNotFoundError: requests` | 未装依赖 | 面板「依赖管理」→ Python3 → 新建 `requests` |
| 运行报 `ModuleNotFoundError: ddddocr`（用了 sheapi 站点时） | 未装 OCR 依赖 | 面板「依赖管理」→ Python3 → 新建 `ddddocr`（含 onnxruntime 约 50MB，安装慢属正常；只用 sub2api/newapi/teleagent 时不需要） |
| 装 ddddocr 报 `ResolutionImpossible ... onnxruntime` | 青龙容器是 **Alpine**（musl libc）镜像，而 onnxruntime 只发布 glibc（manylinux）wheel，musl 环境永远装不上（看日志 wheel 名带 `musllinux` 即可确认） | 见下方「Alpine 容器装不了 ddddocr」 |
| `ModuleNotFoundError: No module named 'sites'` | 任务命令指到了 `sites/` 下适配器文件且代码为旧版本（适配器原本只能被 main.py 导入） | 更新代码（订阅重新拉取）后即支持直接运行 `task <仓库目录>/sites/teleagent.py`（teleagent 还支持只配 `TELEAGENT_TOKEN` 的极简模式）；推荐入口仍是 `main.py` |

## Alpine 容器装不了 ddddocr（onnxruntime 无 musl 版）

青龙默认镜像是 Alpine（musl libc），而 onnxruntime 官方只发 glibc（manylinux）wheel——
`pip3 install ddddocr` 会报 `ResolutionImpossible`，且**换 ddddocr 版本无意义**。
判断：安装日志里 wheel 文件名带 `musllinux` 即是此问题。

三种解法（按推荐排序）：

1. **换 Debian 版青龙镜像（推荐，一次到位）**：数据都在 `/ql/data` 卷里，换镜像不影响任务/订阅/环境变量。
   ```bash
   docker pull whyour/qinglong:debian
   docker stop qinglong && docker rm qinglong
   # 用与原先相同的卷挂载与端口重建（举例）：
   docker run -dit \
     -v <你原来的ql数据目录>:/ql/data \
     -p 5700:5700 --name qinglong --restart unless-stopped \
     whyour/qinglong:debian
   ```
   起来后重新「依赖管理」装 `requests` + `ddddocr`（glibc 环境直接装成功）。
2. **sheapi 单独留在任意一台 glibc/Windows 机器本地跑**：
   `python3 main.py --site sheapi`（配合 `TSS_STATE` 指定独立 state 文件，不碰其它站点的 token 链），
   挂个系统计划任务每天执行；青龙继续跑 sub2api/newapi/teleagent（它们只需 requests）。
3. **Alpine 上用 tesseract 替代 OCR**：`apk add tesseract-ocr` 后改造适配器（识别率一般不如 ddddocr，
   不推荐，除非换镜像完全不可行）。

## 备选方案

- **服务器连不上 GitHub**：
  1. 有代理：青龙「系统设置 → 代理设置」配置 HTTP 代理；
  2. 无代理：链接可改用镜像站（如 `https://ghproxy类镜像/github.com/gray-pigeons/transfer-station-signin.git`，镜像站时效性强，注意甄别可用性）。
- **私钥（SSH）方式**：`ssh-keygen` 生成密钥 → 公钥加到 GitHub → 青龙订阅拉取方式选「私钥」并粘贴私钥。
  仅当你已有顺手的 SSH key 时建议用；新建的话 token 方式更省事，且权限粒度更小（SSH key 是账户级所有仓库可写，token 是单仓库只读）。
- **完全离线**：面板「脚本管理」手动新建目录逐文件粘贴（本项目 20 来个文件）。可用但每次更新都要重做，仅作兜底。
- **仓库转公开后**：把订阅里的「仓库类型」改回「公开仓库」、清空用户名/密码/token 即可，链接不变。
