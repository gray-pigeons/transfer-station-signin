# -*- coding: utf-8 -*-
"""OpenMinds 公益站适配器（openminds.one）。

背景: OpenMinds 基于 sub2api 平台（认证体系一致：refresh_token 续期、
access_token Bearer 鉴权、/api/v1/user/profile 余额接口），但签到功能为
站长自定义的「每日补满额度」机制，接口路径与 sub2api 原生签到不同::

    签到状态: GET  /claim/api/status  → {target_usd, available, claimed_today, ...}
    每日领取: POST /claim/api/daily   → {amount}

鉴权与 sub2api 一致（refresh_token > access_token > 账号密码），
签到接口直接用 Bearer access_token 调用，响应为裸 JSON（非 {code,data} 包装）。

账号配置::

    {"email": "your@mail.com", "refresh_token": "浏览器抓取，见 README"}
"""
from __future__ import annotations

import logging
import os
import sys

from sites.base import SiteError
from sites.sub2api import Sub2ApiSite

logger = logging.getLogger("tss")


class OpenMindsSite(Sub2ApiSite):
    """OpenMinds 公益站：复用 sub2api 认证，自定义签到接口。"""

    site_type = "openminds"

    def __init__(self, site_cfg, account_cfg, options=None):
        super(OpenMindsSite, self).__init__(site_cfg, account_cfg, options)
        # 自定义签到接口路径（相对 base_url，站点改版可经配置覆盖）
        self.claim_status_path = (
            site_cfg.get("claim_status_path") or "/claim/api/status"
        )
        self.claim_daily_path = (
            site_cfg.get("claim_daily_path") or "/claim/api/daily"
        )
        # 独立 state_key，避免与 sub2api 站点状态串台
        self.state_key = "openminds::{0}::{1}".format(
            self.base_url,
            (self.email or self.account_key).lower(),
        )

    # ---------------------------------------------------------------- 签到业务
    def checkin(self):
        status = self._claim_status()
        if status is None:
            return False, "查询签到状态失败", ""
        # 签到功能暂停
        if status.get("enabled") is False:
            return True, "签到功能暂停中", ""
        # 今日已领取
        if status.get("claimed_today"):
            return True, self._claimed_summary(status), ""
        # 余额已满（可用额度不足）
        available = self._to_float(status.get("available"))
        if available < 0.01:
            return True, "余额已满，无需领取", ""
        # 执行领取
        data = self._claim_post(self.claim_daily_path)
        amount = self._to_float(data.get("amount")) if isinstance(data, dict) else 0.0
        reward = "${0:.2f}".format(amount) if amount > 0 else ""
        message = "领取成功"
        if amount > 0:
            message = "领取成功，获得 {0}".format(reward)
        return True, message, reward

    def _claim_status(self):
        """查询签到状态，401 时自动续期重试一次。"""
        try:
            resp, body = self._claim_request("GET", self.claim_status_path)
        except SiteError as exc:
            logger.warning("[%s] 查询签到状态失败: %s", self.name, exc)
            return None
        if not isinstance(body, dict):
            return {}
        return body

    def _claim_post(self, path):
        """执行领取操作，401 时自动续期重试一次。"""
        resp, body = self._claim_request("POST", path, json_body={})
        if resp.status_code >= 400:
            raise SiteError(
                "领取失败(HTTP {0}): {1}".format(
                    resp.status_code, str(body)[:160]
                )
            )
        return body if isinstance(body, dict) else {}

    def _claim_request(self, method, path, json_body=None):
        """带鉴权的 claim 接口请求；401 自动续期重试一次。

        claim 接口响应为裸 JSON（非 sub2api 的 {code,data} 包装），
        因此直接用 self.request() 而非 self._api()。
        """
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if self._token:
            headers["Authorization"] = "Bearer {0}".format(self._token)
        resp = self.request(method, path, json=json_body, headers=headers)
        try:
            body = resp.json()
        except ValueError:
            body = {}
        # 401 → 续期重试
        if resp.status_code == 401:
            logger.info("[%s] claim 接口 401，尝试自动续期", self.name)
            if not self._recover_token():
                raise SiteError("登录态失效且续期失败")
            resp = self.request(method, path, json=json_body, headers=headers)
            try:
                body = resp.json()
            except ValueError:
                body = {}
        return resp, body

    def _claimed_summary(self, status):
        parts = ["今日已领取"]
        target = self._to_float(status.get("target_usd"))
        if target > 0:
            parts.append("每日额度 ${0:.2f}".format(target))
        return "，".join(parts)

    @staticmethod
    def _to_float(value):
        try:
            return float(value)
        except (TypeError, ValueError):
            return 0.0


if __name__ == "__main__" and __package__ in (None, ""):
    # 被直接运行（如青龙 task <repo>/sites/openminds.py）时的入口：
    # 复用 main.py 完整流程只执行 openminds 站点
    from sites import _standalone

    sys.exit(_standalone.run_standalone(OpenMindsSite.site_type))
