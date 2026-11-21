# -*- coding: utf-8 -*-
"""企业微信群机器人 Webhook 推送。

在企业微信群里「添加群机器人」即可获得 webhook 地址，形如:
https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxxxxxxx-xxxx-xxxx
"""
from __future__ import annotations

import logging

import requests

logger = logging.getLogger("tss")


def send(webhook_url, title, content, timeout=15):
    """向企业微信群机器人推送 markdown 消息，返回 (是否成功, 详情)。"""
    if not webhook_url or not webhook_url.startswith("http"):
        return False, "webhook 地址不合法"
    payload = {
        "msgtype": "markdown",
        "markdown": {"content": "## {0}\n{1}".format(title, content)},
    }
    try:
        resp = requests.post(webhook_url, json=payload, timeout=timeout)
    except requests.RequestException as exc:
        return False, "网络错误: {0}".format(exc)
    try:
        body = resp.json()
    except ValueError:
        return False, "响应不是 JSON: HTTP {0}".format(resp.status_code)
    if body.get("errcode") == 0:
        return True, "ok"
    return False, "errcode={0} errmsg={1}".format(
        body.get("errcode"), body.get("errmsg")
    )
