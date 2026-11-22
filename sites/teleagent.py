# -*- coding: utf-8 -*-
"""TeleAgent 星辰超级智能体「积分福利社」每日签到适配器。

站点: https://agent.teleai.com.cn/teleagent （积分福利社「每日领取」）

接口（逆向自 ta-web 前端 bundle 的常量表）::

    GET  {api_base}/user/portal/companyStore/v2/checkDayTask              查询每日任务状态
    GET  {api_base}/user/portal/companyStore/v3/checkDayTask              新版状态（v2 异常时兜底）
    GET  {api_base}/user/portal/companyStore/checkTask?type=daily_login   领取每日积分
    GET  {api_base}/user/portal/companyStore/userCenter                   积分余额

鉴权: 请求头 ``X-Token``（网页版 cookie / localStorage 里的 JWT）。
该 token **没有刷新机制**，过期（约数天）后需到网页重新抓取并更新配置。

请求头策略: 实测服务端对「带 X-Timestamp/X-Nonce 但无配套签名」的请求返回 401，
精简头反而能拿到业务响应；适配器按「精简头优先，401 自动换前端全量头重试」自适应。

⚠️ 领取接口**静默幂等**：今日已领时 checkTask 仍返回 ``{"code":200,"data":[]}``，
不报错误码。因此「领到没」只能靠领取前后重查 claimed_today 判定——
本适配器无证据不报成功（复核未见生效时按失败上报，下次运行会再试）。

账号配置（两种方式，可并存）::

    # 方式一：直接写在 TSS_CONFIG_JSON / config.json 的 accounts 里
    {"name": "主号备注", "token": "x-token 原值，或直接粘贴整串 cookie（自动抽取）"}

    # 方式二：环境变量（青龙「环境变量」新建 TELEAGENT_TOKEN，多账号换行分隔）
    # 站点配置写 {"type": "teleagent", "token_env": "TELEAGENT_TOKEN", "accounts": []}
    # 值示例（备注#token 格式，详见 accounts_from_env）:
    #   主号#eyJhbGciOi...
    #   小号#eyJhbGciOi...

本文件也支持被直接运行（青龙任务可直接指向本文件，如
``task <repo>/sites/teleagent.py``）：自动复用 main.py 完整流程只执行 teleagent
站点；无任何配置来源时进入「仅 TELEAGENT_TOKEN」的极简模式。
"""
from __future__ import annotations

import logging
import os
import re
import sys
import time
import urllib.parse
import uuid

# 支持直接运行本文件（如青龙 task <repo>/sites/teleagent.py）：
# 先把项目根目录补进 sys.path，保证包内导入可用
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from sites.base import BaseSite, SiteError

logger = logging.getLogger("tss")

DEFAULT_API_BASE = "https://agent.teleai.com.cn/superCowork/sapi"
DEFAULT_APP_VERSION = "2.7.1"
VERIFY_DELAYS = (0.8, 1.8, 3.0)

_TOKEN_RE = re.compile(r"(?:^|[;\s])x-token=([^;\s]+)", re.IGNORECASE)


def _clean_token(raw):
    """兼容直接粘整串 cookie / Bearer 前缀 / x-token= 前缀的输入。"""
    tok = str(raw or "").strip().strip('"').strip("'")
    if not tok:
        return ""
    match = _TOKEN_RE.search(tok)
    if match:
        tok = urllib.parse.unquote(match.group(1).strip())
    if tok.lower().startswith("bearer "):
        tok = tok[7:].strip()
    if tok.lower().startswith("x-token="):
        tok = tok.split("=", 1)[1].strip()
    return tok


def accounts_from_env(raw):
    """把环境变量原文（如 TELEAGENT_TOKEN）解析为账号配置列表。

    格式（与独立脚本版习惯兼容）::

        备注一#token1
        备注二#token2
        token3                     # 无备注时显示为 账号N

    支持换行 / ``&`` / ``,``（含中文逗号）分隔多账号；每段可直接粘贴
    整串 cookie 或带 Bearer/x-token= 前缀的值（自动抽取）。按 token 去重。
    """
    parts = []
    for line in str(raw or "").replace("\r", "\n").split("\n"):
        for chunk in re.split(r"[&,，]", line):  # noqa: PLC2801 支持中文逗号
            chunk = chunk.strip()
            if chunk:
                parts.append(chunk)
    accounts, seen = [], set()
    for index, part in enumerate(parts, 1):
        remark = "账号{0}".format(index)
        body = part
        # 备注#token（JWT/base64url 不含 #，可安全切分；用 ey 开头防误判）
        if "#" in part:
            head, tail = part.split("#", 1)
            if head.strip() and not head.strip().startswith("ey"):
                remark, body = head.strip(), tail.strip()
        token = _clean_token(body)
        if not token or token in seen:
            continue
        seen.add(token)
        accounts.append({"name": remark, "token": token})
    return accounts


def _dig(node, key, depth=0):
    """宽松递归找字段，接口结构调整时不至于全盘失效。"""
    if depth > 5:
        return None
    if isinstance(node, dict):
        if key in node:
            return node[key]
        for value in node.values():
            found = _dig(value, key, depth + 1)
            if found is not None:
                return found
    elif isinstance(node, list):
        for value in node:
            found = _dig(value, key, depth + 1)
            if found is not None:
                return found
    return None


def _ok_body(body):
    return isinstance(body, dict) and body.get("code") in (0, 200, "0", "200")


def _already_done(task):
    for key in ("claimed_today", "claimedToday", "is_claimed", "claimed"):
        if key in task:
            value = task[key]
            return value is True or value == 1 or str(value).lower() in ("true", "1")
    return False


def _tail(days, total):
    bits = []
    if isinstance(days, int):
        bits.append("本期已领 {0} 天".format(days))
    if isinstance(total, int):
        bits.append("累计 {0} 积分".format(total))
    return "（{0}）".format(" · ".join(bits)) if bits else ""


class TeleAgentSite(BaseSite):
    site_type = "teleagent"

    def __init__(self, site_cfg, account_cfg, options=None):
        super(TeleAgentSite, self).__init__(site_cfg, account_cfg, options)
        self.api_base = str(
            self.site_cfg.get("api_base") or DEFAULT_API_BASE
        ).rstrip("/")
        self.token = _clean_token(self.account_cfg.get("token"))
        self.app_version = str(
            self.site_cfg.get("app_version") or DEFAULT_APP_VERSION
        ).strip()
        self.status_path = (
            self.site_cfg.get("status_path")
            or "/user/portal/companyStore/v2/checkDayTask"
        )
        self.status_v3_path = (
            self.site_cfg.get("status_v3_path")
            or "/user/portal/companyStore/v3/checkDayTask"
        )
        self.claim_path = (
            self.site_cfg.get("claim_path")
            or "/user/portal/companyStore/checkTask?type=daily_login"
        )
        self.center_path = (
            self.site_cfg.get("center_path")
            or "/user/portal/companyStore/userCenter"
        )
        raw_delays = self.site_cfg.get("verify_delays")
        if isinstance(raw_delays, list) and raw_delays:
            self.verify_delays = tuple(float(item) for item in raw_delays)
        else:
            self.verify_delays = VERIFY_DELAYS
        # None=未探测；True/False=已缓存可用的请求头模式（精简/全量）
        self._full_headers_mode = None

    # ---------------------------------------------------------------- 请求底层
    def _headers(self, full):
        headers = {
            "Accept": "application/json",
            "X-Token": self.token,
            "X-App-Version": self.app_version,
            "X-OS-Type": "linux",
            "User-Agent": "TeleAgent/{0}".format(self.app_version),
            "Referer": "https://agent.teleai.com.cn/teleagent",
            "Origin": "https://agent.teleai.com.cn",
        }
        if full:
            headers.update(
                {
                    "Content-Type": "application/json",
                    "X-Timestamp": str(int(time.time())),
                    "X-Nonce": str(uuid.uuid4()),
                    "X-SuperAgent-Device-Id": "",
                    "X-Channel-Id": "",
                    "X-Runtime-Env": "",
                }
            )
        return headers

    def _get(self, path):
        """自适应头策略 GET，返回 (http_status, body_dict)。

        精简头优先；401 时自动换前端全量头重试一次，探测成功后缓存模式。
        """
        url = path if path.startswith("http") else self.api_base + path
        if self._full_headers_mode is None:
            resp = None
            for full in (False, True):
                resp = self.request("GET", url, headers=self._headers(full))
                if resp.status_code != 401:
                    self._full_headers_mode = full
                    break
            else:
                self._full_headers_mode = False
        else:
            resp = self.request(
                "GET", url, headers=self._headers(self._full_headers_mode)
            )
        try:
            body = resp.json()
        except ValueError:
            body = {
                "code": resp.status_code,
                "message": (resp.text or "")[:120],
            }
        return resp.status_code, body

    def _status(self):
        """查询每日任务状态；v2 异常时用 v3 兜底。"""
        code, body = self._get(self.status_path)
        if code == 200 and not _ok_body(body):
            code3, body3 = self._get(self.status_v3_path)
            if code3 == 200 and _ok_body(body3):
                code, body = code3, body3
        return code, body

    # ---------------------------------------------------------------- 登录鉴权
    def login(self):
        if not self.token:
            raise SiteError(
                "缺少 token 配置（网页登录后 F12 → Application → Cookies → x-token；"
                "或直接粘贴整串 cookie，脚本会自动抽取）"
            )
        code, body = self._status()
        message = str((body or {}).get("message") or "")
        if code in (401, 403) or "JWT" in message or "令牌" in message or "登录" in message:
            raise SiteError(
                "X-Token 无效或已过期（HTTP {0} / {1}），请到网页版重新抓取 token 更新配置".format(
                    code, message or "无描述"
                )
            )
        if code != 200 or not _ok_body(body):
            # 鉴权可能没问题（非 401），放行到 checkin 阶段报更详细的错误
            logger.warning(
                "[%s] 状态接口异常 HTTP %s: %s", self.name, code, message[:120]
            )
            return
        task = _dig(body, "daily_task")
        if not isinstance(task, dict) or not task:
            return
        if _already_done(task):
            logger.info("[%s] 今日已领过每日积分%s", self.name, _tail(
                task.get("total_claim_days"), task.get("total_claimed_points")))
        elif task.get("visible") is not False:
            points = task.get("daily_claimable_points") or task.get("daily_points")
            logger.info("[%s] 今日可领 %s 积分，尚未领取", self.name, points)

    # ---------------------------------------------------------------- 业务动作
    def checkin(self):
        code, body = self._status()
        if code != 200 or not _ok_body(body):
            return False, "状态接口异常 HTTP {0}：{1}".format(
                code, str((body or {}).get("message") or body)[:160]
            ), ""
        task = _dig(body, "daily_task")
        if not isinstance(task, dict) or not task:
            return True, "未见「积分福利社」日签任务（可能活动已下线或接口改版，详见日志）", ""
        if task.get("visible") is False:
            return True, "今日无「积分福利社」日签任务，跳过", ""

        points = task.get("daily_claimable_points") or task.get("daily_points")
        days = task.get("total_claim_days")
        total = task.get("total_claimed_points")
        if _already_done(task):
            return True, "今日已领过每日积分{0}".format(_tail(days, total)), ""

        # 领取（静默幂等，无明确回执）
        ccode, cbody = self._get(self.claim_path)
        if ccode in (401, 403):
            return False, "领取时登录态失效（HTTP {0}），请重新抓取 token".format(ccode), ""
        claim_failed = ""
        if ccode != 200 or not _ok_body(cbody):
            claim_failed = str((cbody or {}).get("message") or "")[:120]

        # 复核：必须看到 claimed_today 变为真才报成功
        for wait in self.verify_delays:
            time.sleep(wait)
            vcode, vbody = self._status()
            if vcode != 200 or not _ok_body(vbody):
                continue
            vtask = _dig(vbody, "daily_task") or {}
            if _already_done(vtask):
                vdays = vtask.get("total_claim_days")
                vtotal = vtask.get("total_claimed_points")
                got = None
                if isinstance(vtotal, int) and isinstance(total, int):
                    got = vtotal - total
                if isinstance(got, int) and got > 0:
                    reward = "+{0} 积分".format(got)
                elif points:
                    reward = "+{0} 积分".format(points)
                else:
                    reward = ""
                head = "签到成功" + ("，本次 {0}".format(reward) if reward else "")
                return True, head + _tail(vdays, vtotal), reward

        # 无证据不报成功
        if claim_failed:
            return False, "领取失败：{0}".format(claim_failed), ""
        return False, "领取请求已受理但复核未见生效（服务端延迟可能），请稍后重跑一次或到网页确认", ""

    def balance(self):
        try:
            code, body = self._get(self.center_path)
        except SiteError:
            return ""
        if code != 200 or not _ok_body(body):
            return ""
        value = _dig(body, "current_points_balance")
        if isinstance(value, int):
            return "{0} 积分".format(value)
        return ""


if __name__ == "__main__" and __package__ in (None, ""):
    # 被直接运行（如青龙 task <repo>/sites/teleagent.py）时的入口：
    # 复用 main.py 完整流程只执行 teleagent 站点；无任何配置来源时支持
    # 仅凭 TELEAGENT_TOKEN 环境变量的极简模式（TELEAGENT_API_BASE 可选覆盖接口地址）
    from sites import _standalone

    sys.exit(
        _standalone.run_standalone(
            TeleAgentSite.site_type,
            env_token="TELEAGENT_TOKEN",
            site_extra={"api_base": os.environ.get("TELEAGENT_API_BASE")},
        )
    )
