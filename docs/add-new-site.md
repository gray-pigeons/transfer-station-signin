# 新增站点适配器指南

本项目通过「适配器注册表」支持任意站点家族：每个家族一个 Python 类，
注册后即可在配置里通过 `type` 选用，同家族的多个站点只需改 `base_url`。

## 步骤

### 1. 调研目标站点的接口

优先看站点是什么开源平台（new-api / Veloera / one-api / sub2api 等），去对应开源仓库读路由与
handler 源码，比抓包更可靠。重点确认：

- 登录/鉴权方式（账号密码？cookie？JWT Bearer？是否有人机验证码）；
- 签到接口的路径、方法、请求体、响应结构（含「今日已签到」的返回形态）；
- 余额/用户信息接口。

### 2. 写适配器类

在 `sites/` 下新建文件（如 `sites/veloera.py`），继承 `BaseSite`，实现 `login()` 与
`checkin()`，可选覆写 `balance()` 与 `extra_actions()`：

```python
# -*- coding: utf-8 -*-
from sites.base import BaseSite, SiteError


class VeloeraSite(BaseSite):
    site_type = "veloera"          # 配置里 type=veloera 选中它

    def login(self):
        # 1. 发登录请求（self.request() 自带超时与重试）
        resp = self.request("POST", "/api/user/login",
                            json={"username": ..., "password": ...})
        # 2. 校验响应，保存鉴权材料（token / cookie / 用户ID 等）
        #    失败时抛 SiteError("原因")，模板流程会把它转成失败结果

    def checkin(self):
        # 返回 (是否成功, 消息, 奖励描述)
        # 例: return True, "签到成功", "$0.5"

    def balance(self):        # 可选
        # 返回可读余额，如 "$12.34"；查询失败返回 "" 即可

    def extra_actions(self): # 可选，抽奖等附加动作
        return ["抽奖: 获得 $0.1"]
```

模板流程（`BaseSite.run`）会自动串联：登录 → 余额 → 签到 → 附加动作 → 余额，
并把每一步的异常都收敛为一条失败结果，不会中断其它账号。

### 3. 注册

在 `sites/__init__.py` 里 import 并加入 `SITE_REGISTRY`：

```python
from sites.veloera import VeloeraSite

SITE_REGISTRY = {
    Sub2ApiSite.site_type: Sub2ApiSite,
    NewApiSite.site_type: NewApiSite,
    VeloeraSite.site_type: VeloeraSite,   # 新增
}
```

### 4. 配置使用

```json
{
  "sites": [
    {
      "type": "veloera",
      "name": "某 Veloera 站",
      "base_url": "https://example.com",
      "accounts": [{"username": "u", "password": "p"}]
    }
  ]
}
```

（账号字段的多账号/环境变量/凭证优先级等完整规则见 [account-config.md](account-config.md)；
新适配器若支持环境变量账号源，在 `sites/__init__.py` 的 `_expand_accounts` 里接入。）

### 5. 用 mock 验证

参照 `tests/mock_server.py` 给你的适配器写一个最小 mock（登录、签到、余额三接口即可），
再在 `tests/test_smoke.py` 加一个用例；跑 `python tests/test_smoke.py` 全绿后再上真实站点
`--dry-run` 验证。

## 实践建议

- **鉴权优先级**：参考 `sites/sub2api.py` 的三模式设计（refresh_token 自动续期 > 静态 token >
  账号密码），对开了人机验证的站点给出清晰引导而不是含糊报错；
- **图形验证码站点**：参考 `sites/sheapi.py`——用 `ddddocr` OCR 自动识别，识别失败自动重拉
  重试（`captcha_retries` 可配），并把「未装依赖」的报错写清安装指引；
- **响应解析要防御**：不同分支字段名可能不同，写多候选字段解析，别假设单一结构；
- **接口路径可配置**：把路径做成站点配置默认值（如 `checkin_path`），站点改版时
  用户改配置即可，不用等代码更新；
- **敏感信息**：账号/token 只走 `config.json`、环境变量与 `state.json`，绝不要写死在代码里。
