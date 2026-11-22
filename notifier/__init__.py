# -*- coding: utf-8 -*-
"""消息推送调度（全项目统一约束）。

渠道:
- ``青龙面板通知``（notify.sendNotify）: 青龙「系统设置 → 通知设置」里配置的任意渠道;
- ``企业微信机器人``（notify.wecom_webhooks）: 自定义 webhook 直推。

推送策略由 ``notify.mode`` 控制（默认 ``panel_first``）:
- ``panel_first``: 先用青龙面板通知；未装 notify.py / 面板没配任何渠道 / 调用
  失败时，自动回退企业微信 webhook（避免同一事件推送两遍）;
- ``all``: 面板 + 企业微信同时推送;
- ``custom_only``: 只用企业微信 webhook。

新加站点/脚本无需自行处理通知——只要走 ``core.runner.summarize`` →
``send_all`` 的统一链路，推送行为全项目一致。
"""
from __future__ import annotations

import logging

from . import qinglong, wecom

logger = logging.getLogger("tss")

VALID_MODES = ("panel_first", "all", "custom_only")
DEFAULT_MODE = "panel_first"


def _collect_webhooks(notify_cfg):
    webhooks = []
    raw_webhooks = notify_cfg.get("wecom_webhooks")
    if isinstance(raw_webhooks, list):
        webhooks = [str(u).strip() for u in raw_webhooks if str(u).strip()]
    elif notify_cfg.get("wecom_webhook"):
        webhooks = [str(notify_cfg.get("wecom_webhook")).strip()]
    return [u for u in webhooks if u.startswith("http")]


def send_all(cfg, title, content):
    """按统一策略推送消息，返回 [(渠道, 是否成功, 详情), ...] 列表。"""
    notify_cfg = (cfg or {}).get("notify") or {}
    mode = str(notify_cfg.get("mode") or DEFAULT_MODE).strip().lower()
    if mode not in VALID_MODES:
        logger.warning("未知的 notify.mode=%s，回退默认 %s", mode, DEFAULT_MODE)
        mode = DEFAULT_MODE

    webhooks = _collect_webhooks(notify_cfg)
    panel_enabled = bool(notify_cfg.get("qinglong_notify", True))

    results = []
    panel_ok = False
    if mode in ("panel_first", "all") and panel_enabled:
        ok, detail = qinglong.send(title, content)
        if ok:
            results.append(("青龙面板通知", True, detail))
            panel_ok = True
        elif mode == "panel_first":
            logger.warning(
                "青龙面板通知不可用（%s），按回退策略改用自定义渠道", detail
            )
        else:  # all：面板失败也如实记录
            results.append(("青龙面板通知", False, detail))

    use_custom = bool(webhooks) and (
        mode == "custom_only" or mode == "all" or (mode == "panel_first" and not panel_ok)
    )
    if use_custom:
        for index, url in enumerate(webhooks, 1):
            ok, detail = wecom.send(url, title, content)
            results.append(("企业微信机器人#{0}".format(index), ok, detail))

    if not results:
        logger.warning(
            "[通知] 本轮未通过任何渠道推送（mode=%s | 青龙面板: %s | 企业微信: %s）。"
            "走青龙面板请在「系统设置→通知设置」配置渠道；走企业微信请在 notify."
            "wecom_webhooks 填入机器人地址",
            mode,
            "启用但未成功" if panel_enabled else "停用",
            "未配置" if not webhooks else "已配置",
        )
    return results
