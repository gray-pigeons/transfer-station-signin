# -*- coding: utf-8 -*-
"""站点适配器基类。

所有站点的自动化逻辑都继承 ``BaseSite`` 并实现 ``login()`` 与 ``checkin()``；
新增站点请参考 docs/add-new-site.md。
"""
from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import List

import requests

logger = logging.getLogger("tss")

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 "
    "transfer-station-signin/1.0"
)


class SiteError(Exception):
    """站点操作失败（登录失败 / 接口异常等）。"""


@dataclass
class CheckinResult:
    """单个账号一次执行的结果。"""

    site: str
    account: str
    ok: bool
    message: str
    reward: str = ""
    balance: str = ""
    extra: List[str] = field(default_factory=list)


def mask_account(name):
    """对账号（邮箱/用户名）做脱敏，用于日志与通知。"""
    name = str(name or "")
    if not name:
        return "(未配置)"
    if "@" in name:
        head, _, tail = name.partition("@")
        if len(head) > 2:
            head = head[:2] + "***"
        else:
            head = head + "***"
        return "{0}@{1}".format(head, tail)
    if len(name) <= 3:
        return name[:1] + "***"
    return "{0}***{1}".format(name[:2], name[-1])


class BaseSite(ABC):
    """站点适配器基类：封装「登录 → 签到 → 余额 → 附加动作」模板流程。"""

    site_type = "base"

    def __init__(self, site_cfg, account_cfg, options=None):
        options = options or {}
        self.site_cfg = site_cfg or {}
        self.account_cfg = account_cfg or {}
        self.name = str(self.site_cfg.get("name") or self.site_type)
        self.base_url = str(self.site_cfg.get("base_url") or "").rstrip("/")
        self.timeout = int(
            self.site_cfg.get("timeout") or options.get("timeout") or 30
        )
        self.retries = int(
            self.site_cfg.get("retries") or options.get("retries") or 2
        )
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": DEFAULT_USER_AGENT,
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            }
        )
        if not self.base_url:
            raise SiteError("站点 [{0}] 缺少 base_url 配置".format(self.name))

    # ---------------- 子类必须实现 ----------------
    @abstractmethod
    def login(self):
        """完成登录/鉴权，失败时抛出 SiteError。"""

    @abstractmethod
    def checkin(self):
        """执行签到，返回 (是否成功, 消息, 奖励描述)。"""

    # ---------------- 可选覆写 ----------------
    def balance(self):
        """返回当前余额的可读描述（如 $12.34），不支持时返回空字符串。"""
        return ""

    def extra_actions(self):
        """签到之外的附加动作（抽奖/开盲盒等），返回描述字符串列表。"""
        return []

    # ---------------- 模板流程 ----------------
    def run(self, dry_run=False):
        masked = mask_account(self.account_key)
        try:
            self.login()
            logger.info("[%s] %s 登录成功", self.name, masked)
        except SiteError as exc:
            logger.warning("[%s] %s 登录失败: %s", self.name, masked, exc)
            return CheckinResult(
                self.name, masked, False, "登录失败: {0}".format(exc)
            )
        except requests.RequestException as exc:
            logger.warning("[%s] %s 网络错误: %s", self.name, masked, exc)
            return CheckinResult(
                self.name, masked, False, "网络错误: {0}".format(exc)
            )

        balance_before = ""
        try:
            balance_before = self.balance()
        except Exception as exc:  # noqa: BLE001 余额查询失败不应中断签到
            logger.debug("[%s] 查询余额失败(忽略): %s", self.name, exc)

        if dry_run:
            return CheckinResult(
                self.name,
                masked,
                True,
                "登录成功（dry-run 验证模式，未执行签到）",
                balance=balance_before,
            )

        ok, message, reward = False, "", ""
        try:
            ok, message, reward = self.checkin()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[%s] %s 签到异常: %s", self.name, masked, exc)
            ok, message = False, "签到异常: {0}".format(exc)

        extra = []
        try:
            extra = self.extra_actions()
        except Exception as exc:  # noqa: BLE001
            logger.debug("[%s] 附加动作失败(忽略): %s", self.name, exc)
            extra = ["附加动作失败: {0}".format(exc)]

        balance_after = ""
        try:
            balance_after = self.balance()
        except Exception:  # noqa: BLE001
            pass

        # 签到前后余额对比：有变化时展示「前 → 后」，一眼看清奖励到账
        if balance_before and balance_after and balance_before != balance_after:
            balance_field = "{0} → {1}".format(balance_before, balance_after)
        else:
            balance_field = balance_after or balance_before

        return CheckinResult(
            self.name,
            masked,
            ok,
            message,
            reward=reward,
            balance=balance_field,
            extra=extra,
        )

    # ---------------- 工具 ----------------
    @property
    def account_key(self):
        """用于区分账号的标识（邮箱/用户名/自定义名称）。"""
        for key in ("email", "username", "name"):
            value = str(self.account_cfg.get(key) or "").strip()
            if value:
                return value
        return "account"

    def request(self, method, path, **kwargs):
        """带重试的 HTTP 请求（相对路径自动拼接 base_url）。

        仅对幂等的 GET/HEAD 自动重试：POST（签到/抽奖等）可能在服务端已生效，
        盲目重试可能造成重复消费（例如抽奖门票被扣两次），因此 POST 失败快速抛出。
        """
        url = path if path.startswith("http") else "{0}{1}".format(self.base_url, path)
        method_upper = str(method or "").upper()
        retryable = method_upper in ("GET", "HEAD")
        attempts = (self.retries + 1) if retryable else 1
        last_error = None
        for attempt in range(attempts):
            try:
                return self.session.request(
                    method, url, timeout=self.timeout, **kwargs
                )
            except requests.RequestException as exc:
                last_error = exc
                if attempt < attempts - 1:
                    delay = 2 * (attempt + 1)
                    logger.debug(
                        "[%s] GET 请求失败，%.1fs 后重试(%s/%s): %s",
                        self.name,
                        delay,
                        attempt + 1,
                        self.retries,
                        exc,
                    )
                    time.sleep(delay)
        raise SiteError(
            "请求 {0} 失败（{1}）: {2}".format(
                path, "已重试 {0} 次".format(attempts - 1) if retryable else "未重试(POST不自动重试)", last_error
            )
        )
