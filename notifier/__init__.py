# -*- coding: utf-8 -*-
"""消息推送调度: 企业微信群机器人 Webhook + 青龙面板内置通知(sendNotify)。

两种渠道可同时启用，也可只留其一:
- ``notify.wecom_webhooks``: 企业微信机器人 webhook 地址列表；
- ``notify.qinglong_notify``: 是否走青龙面板自带通知（默认 true，仅在
  青龙环境检测到 notify.py 时生效，本地运行自动跳过）。
"""
from __future__ import annotations

import logging

from . import qinglong, wecom

logger = logging.getLogger("tss")


def send_all(cfg, title, content):
    """按配置推送消息，返回 [(渠道, 是否成功, 详情), ...] 列表。"""
    notify_cfg = (cfg or {}).get("notify") or {}
    results = []

    webhooks = []
    raw_webhooks = notify_cfg.get("wecom_webhooks")
    if isinstance(raw_webhooks, list):
        webhooks = [str(u).strip() for u in raw_webhooks if str(u).strip()]
    elif notify_cfg.get("wecom_webhook"):
        webhooks = [str(notify_cfg.get("wecom_webhook")).strip()]

    for index, url in enumerate(webhooks, 1):
        ok, detail = wecom.send(url, title, content)
        results.append(("企业微信机器人#{0}".format(index), ok, detail))

    if bool(notify_cfg.get("qinglong_notify", True)):
        ok, detail = qinglong.send(title, content)
        if ok:
            results.append(("青龙面板通知", ok, detail))
        else:
            logger.debug("青龙 notify 不可用，跳过: %s", detail)

    if not results:
        logger.info(
            "未配置任何推送渠道（notify.wecom_webhooks / qinglong_notify），仅控制台输出"
        )
    return results
