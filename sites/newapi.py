# -*- coding: utf-8 -*-
"""new-api / Veloera / one-api 系站点适配器（实验性）。

适用于基于 new-api、Veloera、one-api 等开源网关搭建的公益站/中转站。该家族常见约定::

    登录: POST /api/user/login {"username","password"}
          → {"success": true, "data": {"id": ...}}，并种下 session cookie
    用户接口需附带请求头 ``new-api-user: <用户ID>``
    签到: 常见为 POST /api/user/check_in（不同分支路径可能不同，
          可用站点配置 checkin_path 覆盖）
    余额: GET /api/user/self → data.quota，按 quota_per_unit（默认 500000）换算美元

注意: 该适配器尚未在真实站点上逐站验证，首次使用请先 ``--dry-run`` 观察日志，
不同分支的签到路径/响应字段可能存在差异，可通过站点级路径配置微调。
"""
from __future__ import annotations

import logging
import os
import sys

# 支持直接运行本文件（如青龙 task <repo>/sites/newapi.py）：
# 先把项目根目录补进 sys.path，保证包内导入可用
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from sites.base import BaseSite, SiteError

logger = logging.getLogger("tss")


class NewApiSite(BaseSite):
    site_type = "newapi"

    def __init__(self, site_cfg, account_cfg, options=None):
        super(NewApiSite, self).__init__(site_cfg, account_cfg, options)
        self.username = str(
            self.account_cfg.get("username") or self.account_cfg.get("email") or ""
        ).strip()
        self.password = str(self.account_cfg.get("password") or "")
        self.login_path = self.site_cfg.get("login_path") or "/api/user/login"
        self.checkin_path = self.site_cfg.get("checkin_path") or "/api/user/check_in"
        self.profile_path = self.site_cfg.get("profile_path") or "/api/user/self"
        try:
            self.quota_per_unit = float(
                self.site_cfg.get("quota_per_unit") or 500000
            )
        except (TypeError, ValueError):
            self.quota_per_unit = 500000.0
        self.user_id = None

    # ---------------------------------------------------------------- 请求底层
    def _api(self, method, path, json_body=None):
        headers = {"Content-Type": "application/json"}
        if self.user_id is not None:
            headers["new-api-user"] = str(self.user_id)
        resp = self.request(method, path, json=json_body, headers=headers)
        try:
            body = resp.json()
        except ValueError:
            raise SiteError(
                "响应不是 JSON(HTTP {0}): {1}".format(
                    resp.status_code, (resp.text or "")[:160]
                )
            )
        if isinstance(body, dict) and body.get("success"):
            return body.get("data")
        message = ""
        if isinstance(body, dict):
            message = str(body.get("message") or "")
        raise SiteError(
            "接口返回失败(HTTP {0}): {1}".format(
                resp.status_code, message or (resp.text or "")[:160]
            )
        )

    # ---------------------------------------------------------------- 登录鉴权
    def login(self):
        if not (self.username and self.password):
            raise SiteError("newapi 站点需要 username(或 email) + password 配置")
        data = self._api(
            "POST",
            self.login_path,
            json_body={"username": self.username, "password": self.password},
        )
        if not isinstance(data, dict):
            raise SiteError("登录响应格式异常")
        self.user_id = data.get("id") or data.get("user_id")
        if self.user_id is None:
            raise SiteError("登录响应中缺少用户 ID（new-api-user 请求头需要它）")
        logger.info(
            "[%s] 登录成功(user_id=%s，session cookie 已保持)", self.name, self.user_id
        )

    # ---------------------------------------------------------------- 业务动作
    def checkin(self):
        try:
            data = self._api("POST", self.checkin_path, json_body={})
        except SiteError as exc:
            message = str(exc)
            if "已" in message and ("签到" in message or "打卡" in message):
                # 多数分支把「今日已签到」当作失败消息返回，这里视为成功
                cleaned = message.split(":", 1)[-1].strip()
                return True, cleaned or message, ""
            raise SiteError("签到失败: {0}".format(exc))
        if not isinstance(data, dict):
            return True, "签到成功", ""
        reward = ""
        amount = data.get("reward") or data.get("amount") or data.get("quota")
        if amount:
            reward = self._fmt_quota(amount)
        return True, str(data.get("message") or "签到成功"), reward

    def balance(self):
        try:
            data = self._api("GET", self.profile_path)
        except SiteError:
            return ""
        if not isinstance(data, dict):
            return ""
        quota = data.get("quota")
        if quota is None:
            return ""
        return self._fmt_quota(quota)

    # ---------------------------------------------------------------- 工具
    def _fmt_quota(self, quota):
        try:
            return "${0:.2f}".format(float(quota) / self.quota_per_unit)
        except (TypeError, ValueError):
            return "{0}".format(quota)


if __name__ == "__main__" and __package__ in (None, ""):
    # 被直接运行（如青龙 task <repo>/sites/newapi.py）时的入口：
    # 复用 main.py 完整流程只执行 newapi 站点
    from sites import _standalone

    sys.exit(_standalone.run_standalone(NewApiSite.site_type))
