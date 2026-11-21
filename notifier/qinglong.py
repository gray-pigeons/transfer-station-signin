# -*- coding: utf-8 -*-
"""青龙面板内置通知（notify.sendNotify）适配。

青龙面板自带 notify.py（位于 /ql/data/scripts/ 或 /ql/scripts/），在面板
「系统设置 → 通知设置」里配好渠道后，脚本调用 sendNotify 即可走面板统一推送
（支持 Telegram、企业微信、钉钉、飞书、PushPlus、Server 酱 等面板已内置的渠道）。

本地环境没有该模块时自动跳过。为避免与本包内模块重名冲突，
这里通过文件路径直接加载青龙 notify.py。
"""
from __future__ import annotations

import asyncio
import importlib.util
import inspect
import logging
import os

logger = logging.getLogger("tss")

_CANDIDATE_FILES = (
    "/ql/data/scripts/notify.py",
    "/ql/scripts/notify.py",
)

# 青龙「系统设置 → 通知设置」里配好任意一个渠道后，对应环境变量即存在。
# 调用前先检查，可避免 sendNotify 在任务日志里写
# 「无推送渠道，请检查通知变量是否正确」这类噪音。
NOTIFY_ENV_KEYS = (
    "PUSH_KEY", "BARK_PUSH", "BARK_KEY", "BARK_DEVICE_TOKEN",
    "TG_BOT_TOKEN", "TG_USER_ID",
    "DD_BOT_TOKEN", "DD_BOT_SECRET", "FSKEY",
    "WE_COM_KEY", "QYWX_KEY", "QYWX_AM",
    "WEBHOOK_URL", "WEBHOOK_TOKEN",
    "GOTIFY_URL", "GOTIFY_TOKEN",
    "GOBOT_URL", "GOBOT_TOKEN",
    "PUSH_PLUS_TOKEN", "PUSHME_KEY", "SERVERCHAN_KEY", "IGOT_KEY", "CHAT_WEBHOOK",
)


def _has_channel():
    return any(str(os.environ.get(key) or "").strip() for key in NOTIFY_ENV_KEYS)


def _load_qinglong_notify():
    for path in _CANDIDATE_FILES:
        if os.path.isfile(path):
            try:
                spec = importlib.util.spec_from_file_location(
                    "qinglong_notify_module", path
                )
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                return module
            except Exception as exc:  # noqa: BLE001
                logger.warning("加载青龙 notify.py(%s) 失败: %s", path, exc)
    return None


def send(title, content):
    """调用青龙面板 notify.sendNotify，返回 (是否成功, 详情)。"""
    module = _load_qinglong_notify()
    if module is None:
        return False, "未检测到青龙 notify 模块（本地/非青龙环境）"
    send_notify = getattr(module, "sendNotify", None)
    if not callable(send_notify):
        return False, "青龙 notify 模块缺少 sendNotify 函数"
    if not _has_channel():
        return False, "青龙面板未配置任何通知渠道（系统设置 → 通知设置）"
    try:
        result = send_notify(title, content)
        if inspect.iscoroutine(result):
            try:
                asyncio.run(result)
            except RuntimeError:
                loop = asyncio.get_event_loop()
                if loop.is_running():
                    asyncio.ensure_future(result)
                else:
                    loop.run_until_complete(result)
        return True, "ok"
    except TypeError as exc:
        return False, "sendNotify 签名不兼容: {0}".format(exc)
    except Exception as exc:  # noqa: BLE001
        return False, "sendNotify 调用失败: {0}".format(exc)
