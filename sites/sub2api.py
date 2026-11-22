# -*- coding: utf-8 -*-
"""sub2api 系站点适配器（星驰API公益站同源站点）。

背景: sub2api 是开源的「订阅转 API」网关（https://github.com/Wei-Shaw/sub2api），
众多 AI 公益站基于它二次开发；星驰API公益站即为其带「签到/抽奖/盲盒/专属余额」
福利模块的分支。

接口约定（已与上游 Go 源码逐一核对，并在星驰实测）::

    响应统一包装: {"code": 0, "message": "success", "data": {...}}
    失败时 code 为数字(400/401)或字符串("UNAUTHORIZED")并常带 reason 字段。

    登录:     POST /api/v1/auth/login        {"email","password","turnstile_token"?}
    续期:     POST /api/v1/auth/refresh       {"refresh_token"} → 新 access/refresh token
    用户资料: GET  /api/v1/user/profile        → data.balance / data.dedicated_balance
    专属余额: GET  /api/v1/user/dedicated-balance → data.balance + 分组明细(按周重置)
    签到:     GET  /api/v1/user/checkin       → 今日状态; POST /api/v1/user/checkin → 领取
    抽奖:     GET  /api/v1/lottery            → 门票状态; POST /api/v1/lottery/draw
    盲盒:     GET  /api/v1/lottery/blind-box; POST /api/v1/lottery/blind-box/open

鉴权模式（自动按优先级择优，详见 README「获取 Token」一节）:

1. ``refresh_token``（推荐）: 浏览器手动登录一次后抓取（Local Storage 的
   ``refresh_token`` 键）；脚本每次运行自动续期并把轮换后的新 token 保存到
   state.json。只要两次运行的间隔小于站点的 refresh token 有效期（按天计），
   即可长期免维护。
2. ``access_token``: 浏览器 localStorage 中的 auth_token（JWT）；有效期较短且可能
   绑定 IP/UA 会话指纹，跨设备复用可能失效，过期后需重新抓取。
3. ``email + password``: 仅当站点未开启人机验证时可用（星驰API已开启 Turnstile，
   密码登录会被服务端拒绝并得到明确提示）。

专属余额（星驰分支福利，站点配置 ``dedicated_balance: true`` 开启）::

    GET /api/v1/user/dedicated-balance →
    {"enabled": true, "balance": 0, "week_start": "...", "week_end": "...",
     "groups": [{"group_name": "GPT公益", "spent": 14.38, "granted": 0,
                 "per": 15000, "amount": 5000, "next_at": 14985.61}],
     "spend_groups": ["Astra-专属余额"]}

    - 余额展示为「主 $X · 专属 $Y」（profile 缺 dedicated_balance 字段时回退
      独立接口查询）；
    - 分组明细（本周消耗/距下一档）追加到结果 extra，一并进通知推送；
    - 非 sub2api 星驰分支的站点无此接口（404）时静默降级，不影响签到。
"""
from __future__ import annotations

import logging
import os
import sys
import time

# 支持直接运行本文件（如青龙 task <repo>/sites/sub2api.py）：
# 先把项目根目录补进 sys.path，保证包内导入可用
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from sites.base import BaseSite, SiteError

logger = logging.getLogger("tss")


class ApiError(SiteError):
    """sub2api 接口返回的业务错误。"""

    def __init__(self, message, code=None, reason=None, status=None):
        super(ApiError, self).__init__(message)
        self.api_code = code
        self.reason = reason or ""
        self.http_status = status


class Sub2ApiSite(BaseSite):
    site_type = "sub2api"

    API_PREFIX = "/api/v1"

    def __init__(self, site_cfg, account_cfg, options=None):
        super(Sub2ApiSite, self).__init__(site_cfg, account_cfg, options)
        options = options or {}
        self.state = options.get("state")
        self.email = str(self.account_cfg.get("email") or "").strip()
        self.password = str(self.account_cfg.get("password") or "")
        self.cfg_access_token = str(self.account_cfg.get("access_token") or "").strip()
        self.cfg_refresh_token = str(
            self.account_cfg.get("refresh_token") or ""
        ).strip()
        self.lottery_enabled = bool(self.site_cfg.get("lottery", False))
        self.blind_box_enabled = bool(self.site_cfg.get("blind_box", False))
        # 专属余额（星驰等公益站分支的福利机制，按周重置；非本家族接口可保持 false）
        self.dedicated_enabled = bool(self.site_cfg.get("dedicated_balance", False))
        # 站点改版时可经由配置覆盖接口路径
        self.path_settings = self.site_cfg.get("settings_path") or "/settings/public"
        self.path_login = self.site_cfg.get("login_path") or "/auth/login"
        self.path_refresh = self.site_cfg.get("refresh_path") or "/auth/refresh"
        self.path_profile = self.site_cfg.get("profile_path") or "/user/profile"
        self.path_dedicated = (
            self.site_cfg.get("dedicated_balance_path") or "/user/dedicated-balance"
        )
        self.path_checkin = self.site_cfg.get("checkin_path") or "/user/checkin"
        self.path_lottery = self.site_cfg.get("lottery_path") or "/lottery"
        self.path_lottery_draw = self.site_cfg.get("lottery_draw_path") or "/lottery/draw"
        self.path_blind_box = self.site_cfg.get("blind_box_path") or "/lottery/blind-box"
        self.path_blind_box_open = (
            self.site_cfg.get("blind_box_open_path") or "/lottery/blind-box/open"
        )
        self._token = ""
        self._dedicated_detail = None
        self.state_key = "sub2api::{0}::{1}".format(
            self.base_url,
            (self.email or self.account_key).lower(),
        )

    # ---------------------------------------------------------------- 请求底层
    def _api(self, method, path, json_body=None, auth=True, _allow_recover=True):
        headers = {"Content-Type": "application/json"}
        if auth:
            if not self._token:
                raise SiteError("尚未登录（没有可用访问令牌）")
            headers["Authorization"] = "Bearer {0}".format(self._token)
        resp = self.request(
            method, self.API_PREFIX + path, json=json_body, headers=headers
        )
        try:
            body = resp.json()
        except ValueError:
            raise SiteError(
                "响应不是 JSON(HTTP {0}): {1}".format(
                    resp.status_code, (resp.text or "")[:160]
                )
            )
        code = body.get("code")
        if code == 0 or code == "0" or (code is None and resp.status_code < 400):
            return body.get("data")

        # 令牌中途失效(401) → 自动尝试续期并重试一次
        if auth and _allow_recover and resp.status_code == 401:
            if self._recover_token():
                return self._api(
                    method, path, json_body=json_body, auth=True, _allow_recover=False
                )
        reason = str(body.get("reason") or "")
        message = str(
            body.get("message") or reason or "HTTP {0}".format(resp.status_code)
        )
        raise ApiError(message, code=code, reason=reason, status=resp.status_code)

    # ---------------------------------------------------------------- 登录鉴权
    def login(self):
        if self._ensure_token():
            return
        hints = []
        if not (self.cfg_refresh_token or self.cfg_access_token):
            hints.append("未配置 refresh_token / access_token")
        if not (self.email and self.password):
            hints.append("未配置 email / password")
        detail = "；".join(hints) or "所有登录方式均失败（token 可能已过期，请重新抓取）"
        raise SiteError(
            "登录失败: {0}。参见 README「获取 Token」一节。".format(detail)
        )

    def _ensure_token(self):
        """依次尝试 refresh_token → access_token → 账号密码，拿到可用令牌即返回。"""
        if self._try_all_refresh_tokens():
            return True
        if self._try_access_tokens():
            return True
        if self.email and self.password:
            return self._password_login()
        return False

    def _try_all_refresh_tokens(self):
        candidates = []
        state_tokens = self._load_state_tokens()
        if state_tokens.get("refresh_token"):
            candidates.append(("state", state_tokens["refresh_token"]))
        if self.cfg_refresh_token:
            candidates.append(("config", self.cfg_refresh_token))
        seen = set()
        for source, token in candidates:
            if not token or token in seen:
                continue
            seen.add(token)
            if self._do_refresh(token, source):
                return True
        return False

    def _try_access_tokens(self):
        candidates = []
        state_tokens = self._load_state_tokens()
        if state_tokens.get("access_token"):
            candidates.append(("state", state_tokens["access_token"]))
        if self.cfg_access_token:
            candidates.append(("config", self.cfg_access_token))
        seen = set()
        for source, token in candidates:
            if not token or token in seen:
                continue
            seen.add(token)
            self._token = token
            if self._probe_token():
                logger.info(
                    "[%s] 使用 access_token(%s) 认证成功", self.name, source
                )
                return True
            self._token = ""
        return False

    def _probe_token(self):
        try:
            self._api("GET", self.path_profile, auth=True, _allow_recover=False)
            return True
        except ApiError:
            return False

    def _do_refresh(self, refresh_token, source):
        try:
            data = self._api(
                "POST",
                self.path_refresh,
                json_body={"refresh_token": refresh_token},
                auth=False,
            )
        except ApiError as exc:
            logger.info(
                "[%s] refresh_token(%s) 续期失败: %s", self.name, source, exc
            )
            if source == "state" and self.state is not None:
                # 轮换后的旧 token 已失效，清掉避免一直复用
                self._clear_state_tokens()
            return False
        if not isinstance(data, dict):
            return False
        access = str(data.get("access_token") or "")
        if not access:
            return False
        refresh = str(data.get("refresh_token") or "") or refresh_token
        self._token = access
        self._save_state_tokens(refresh)
        logger.info("[%s] refresh_token(%s) 续期成功", self.name, source)
        return True

    def _password_login(self):
        try:
            settings = self._api("GET", self.path_settings, auth=False)
        except ApiError as exc:
            logger.warning("[%s] 读取站点公共配置失败: %s", self.name, exc)
            settings = {}
        captcha_on = any(
            settings.get(key)
            for key in (
                "turnstile_enabled",
                "tencent_captcha_enabled",
                "aliyun_captcha_enabled",
            )
        )
        if captcha_on:
            raise SiteError(
                "站点开启了人机验证(Turnstile/腾讯/阿里验证码)，账号密码自动登录不可用，"
                "请改用 refresh_token / access_token 模式（README「获取 Token」一节）"
            )
        try:
            data = self._api(
                "POST",
                self.path_login,
                json_body={"email": self.email, "password": self.password},
                auth=False,
            )
        except ApiError as exc:
            raise SiteError("账号密码登录失败: {0}".format(exc))
        if not isinstance(data, dict):
            raise SiteError("登录响应格式异常")
        if data.get("requires_2fa"):
            raise SiteError(
                "账号开启了两步验证(2FA)，请改用 refresh_token / access_token 模式"
            )
        token = str(data.get("access_token") or "")
        if not token:
            raise SiteError("登录响应中缺少 access_token")
        self._token = token
        self._save_state_tokens(str(data.get("refresh_token") or ""))
        logger.info("[%s] 账号密码登录成功", self.name)
        return True

    def _recover_token(self):
        """运行过程中令牌失效(401)时尝试续期。"""
        logger.info("[%s] 访问令牌失效(401)，尝试自动续期", self.name)
        if self._try_all_refresh_tokens():
            return True
        return False

    # ---------------------------------------------------------------- 状态存取
    def _load_state_tokens(self):
        if self.state is None:
            return {}
        tokens = self.state.get(self.state_key)
        return tokens if isinstance(tokens, dict) else {}

    def _save_state_tokens(self, refresh_token=""):
        if self.state is None:
            return
        payload = {"access_token": self._token, "saved_at": int(time.time())}
        if refresh_token:
            payload["refresh_token"] = refresh_token
        self.state.set(self.state_key, payload)

    def _clear_state_tokens(self):
        if self.state is None:
            return
        self.state.remove(self.state_key)

    # ---------------------------------------------------------------- 业务动作
    def checkin(self):
        status = self._checkin_status()
        if status and self._status_claimed(status):
            return True, self._claimed_summary(status), ""
        try:
            data = self._api("POST", self.path_checkin, json_body={})
        except ApiError as exc:
            if exc.reason == "CHECKIN_ALREADY_CLAIMED" or "already" in str(exc).lower():
                status = self._checkin_status() or {}
                return True, self._claimed_summary(status), ""
            raise SiteError("签到失败: {0}".format(exc))
        message, reward = self._parse_claim_result(data)
        return True, message, reward

    def _checkin_status(self):
        try:
            data = self._api("GET", self.path_checkin)
        except ApiError as exc:
            logger.debug("[%s] 查询签到状态失败(忽略): %s", self.name, exc)
            return {}
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _status_claimed(status):
        for key in ("claimed", "checked_in", "checked"):
            if key in status and status.get(key) is True:
                return True
        if isinstance(status.get("available"), bool):
            return not status["available"]
        return False

    def _claimed_summary(self, status):
        parts = ["今日已签到"]
        total_count = status.get("total_count")
        total_amount = status.get("total_amount")
        if total_count:
            parts.append("累计 {0} 天".format(total_count))
        if total_amount is not None and total_amount != "":
            parts.append("累计奖励 {0}".format(self._fmt_money(total_amount)))
        return "，".join(parts)

    def _parse_claim_result(self, data):
        if not isinstance(data, dict):
            return "签到成功", ""
        inner = data.get("status") if isinstance(data.get("status"), dict) else {}
        amount = data.get("amount")
        if amount is None:
            amount = inner.get("amount")
        message_parts = ["签到成功"]
        reward = ""
        if amount is not None and amount != "":
            reward = self._fmt_money(amount)
        return "，".join(message_parts), reward

    # ---------------------------------------------------------------- 余额
    def balance(self):
        data = self._api("GET", self.path_profile)
        if not isinstance(data, dict):
            return ""
        value = data.get("balance")
        if value is None:
            return ""
        if not self.dedicated_enabled:
            return self._fmt_money(value)
        # 开启专属余额时：主 + 专属一起展示，并查询分组明细（供 extra 推送）
        dedicated = data.get("dedicated_balance")
        fallback = self._dedicated_balance()
        if dedicated is None:
            dedicated = fallback
        parts = ["主 {0}".format(self._fmt_money(value))]
        if dedicated is not None:
            parts.append("专属 {0}".format(self._fmt_money(dedicated)))
        return " · ".join(parts)

    def _dedicated_balance(self):
        """查询专属余额总量并缓存分组明细（供 extra 展示）。"""
        if self._dedicated_detail is not None:
            return self._dedicated_detail.get("balance")
        try:
            data = self._api("GET", self.path_dedicated)
        except ApiError as exc:
            # 非星驰分支无此接口（404）时静默降级，不影响签到
            logger.debug("[%s] 专属余额接口不可用(忽略): %s", self.name, exc)
            self._dedicated_detail = {}
            return None
        if not isinstance(data, dict):
            self._dedicated_detail = {}
            return None
        self._dedicated_detail = data
        if data.get("enabled") is False:
            return None  # 专属余额功能未开启
        value = data.get("balance")
        return value if value is not None else 0

    def _dedicated_lines(self):
        """专属余额分组明细（推送 extra），仅开启 dedicated_balance 时展示。"""
        if not self.dedicated_enabled or not isinstance(self._dedicated_detail, dict):
            return ""
        data = self._dedicated_detail
        if data.get("enabled") is False:
            return ""
        groups = data.get("groups")
        if not isinstance(groups, list) or not groups:
            return ""
        lines = []
        for group in groups:
            if not isinstance(group, dict):
                continue
            name = str(group.get("group_name") or "分组")
            spent = group.get("spent")
            nxt = group.get("next_at")
            piece = "专属余额[{0}] 本周消耗 {1}".format(
                name, self._fmt_money(spent) if spent is not None else "-"
            )
            if isinstance(nxt, (int, float)) and nxt > 0:
                piece += "，距下一档还需 {0}".format(self._fmt_money(nxt))
            lines.append(piece)
        return "\n".join(lines)

    # ---------------------------------------------------------------- 附加动作
    def extra_actions(self):
        actions = []
        detail = self._dedicated_lines()
        if detail:
            actions.append(detail)
        if self.lottery_enabled:
            actions.append(self._lottery_draw())
        if self.blind_box_enabled:
            actions.append(self._blind_box_open())
        return [item for item in actions if item]

    def _lottery_draw(self):
        try:
            status = self._api("GET", self.path_lottery)
        except ApiError as exc:
            return "抽奖状态查询失败: {0}".format(exc)
        if not isinstance(status, dict) or not status.get("available_tickets"):
            return ""
        try:
            data = self._api("POST", self.path_lottery_draw, json_body={})
        except ApiError as exc:
            return "抽奖失败: {0}".format(exc)
        return "抽奖: {0}".format(self._describe_prize(data))

    def _blind_box_open(self):
        try:
            status = self._api("GET", self.path_blind_box)
        except ApiError as exc:
            return "盲盒状态查询失败: {0}".format(exc)
        if not isinstance(status, dict) or not status.get("available_blind_boxes"):
            return ""
        try:
            data = self._api("POST", self.path_blind_box_open, json_body={})
        except ApiError as exc:
            return "开盲盒失败: {0}".format(exc)
        return "盲盒: {0}".format(self._describe_prize(data))

    def _describe_prize(self, data):
        if not isinstance(data, dict):
            return "已执行"
        if data.get("prize_kind") == "blind_box":
            return "获得一个盲盒"
        amount = data.get("prize_amount") or data.get("amount")
        if amount:
            return "获得 {0}".format(self._fmt_money(amount))
        return str(data.get("message") or "已执行")

    @staticmethod
    def _fmt_money(value):
        try:
            return "${0:.2f}".format(float(value))
        except (TypeError, ValueError):
            return "{0}".format(value)


if __name__ == "__main__" and __package__ in (None, ""):
    # 被直接运行（如青龙 task <repo>/sites/sub2api.py）时的入口：
    # 复用 main.py 完整流程只执行 sub2api 站点
    from sites import _standalone

    sys.exit(_standalone.run_standalone(Sub2ApiSite.site_type))
