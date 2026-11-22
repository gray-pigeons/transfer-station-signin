# -*- coding: utf-8 -*-
"""青龙面板内置通知（notify.sendNotify）适配。

青龙面板自带 notify.py（位于 /ql/data/scripts/ 或 /ql/scripts/），在面板
「系统设置 → 通知设置」里配好渠道后，脚本调用 sendNotify 即可走面板统一推送
（支持 Telegram、企业微信、钉钉、飞书、PushPlus、Server 酱 等面板已内置的渠道）。

本地环境没有该模块时自动跳过。为避免与本包内模块重名冲突，
这里通过文件路径直接加载青龙 notify.py。

兼容说明:

- notify.py 位置除青龙标准两路径外，可用环境变量 ``TSS_QINGLONG_NOTIFY_PATH``
  显式指定（本地调试/非标准安装目录时用）；
- 函数查找顺序 ``sendNotify`` → ``send``（部分青龙版本导出同步包装 ``send``），
  两者都兼容协程返回（新版青龙 sendNotify 是 async 的）；
- 渠道环境变量（QYWX_KEY 等）**只做日志提示、不做拦截**：各青龙版本注入的
  变量名/时机存在差异，宁可让 sendNotify 自己判断（无渠道时它只在任务日志
  打一行提示），也不要因预检漏配而错过推送。
"""
from __future__ import annotations

import asyncio
import importlib.util
import inspect
import logging
import os

logger = logging.getLogger("tss")

_QINGLONG_NOTIFY_PATHS = (
    "/ql/data/scripts/notify.py",
    "/ql/scripts/notify.py",
)

# 青龙「系统设置 → 通知设置」里配好渠道后，任务进程环境会出现对应变量。
# 仅用于日志提示检测到了哪些渠道（不做发送拦截）。
NOTIFY_ENV_KEYS = (
    "PUSH_KEY", "BARK_PUSH", "BARK_KEY", "BARK_DEVICE_TOKEN",
    "TG_BOT_TOKEN", "TG_USER_ID",
    "DD_BOT_TOKEN", "DD_BOT_SECRET", "FSKEY",
    "WE_COM_KEY", "QYWX_KEY", "QYWX_AM",
    "WEBHOOK_URL", "WEBHOOK_TOKEN",
    "GOTIFY_URL", "GOTIFY_TOKEN",
    "GOBOT_URL", "GOBOT_TOKEN",
    "PUSH_PLUS_TOKEN", "PUSHME_KEY", "SERVERCHAN_KEY", "IGOT_KEY", "CHAT_WEBHOOK",
    "SMTP_EMAIL", "SMTP_PASSWORD", "SMTP_HOST",
)


def _has_channel():
    """是否检测到青龙渠道环境变量（仅用于日志提示）。"""
    return [key for key in NOTIFY_ENV_KEYS if str(os.environ.get(key) or "").strip()]


def _candidate_paths():
    override = str(os.environ.get("TSS_QINGLONG_NOTIFY_PATH") or "").strip()
    paths = []
    if override:
        paths.append(override)
    paths.extend(_QINGLONG_NOTIFY_PATHS)
    return paths


def _load_qinglong_notify():
    for path in _candidate_paths():
        if os.path.isfile(path):
            try:
                spec = importlib.util.spec_from_file_location(
                    "qinglong_notify_module", path
                )
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                logger.debug("已加载青龙 notify 模块: %s", path)
                return module
            except Exception as exc:  # noqa: BLE001
                logger.warning("加载青龙 notify.py(%s) 失败: %s", path, exc)
                return None
    logger.debug(
        "未找到青龙 notify.py（查找路径: %s）", "; ".join(_candidate_paths())
    )
    return None


def _run_maybe_coroutine(result):
    """sendNotify 可能返回协程（青龙新版），统一执行掉。"""
    if inspect.iscoroutine(result) or inspect.iscoroutinefunction(result):
        try:
            asyncio.run(result)
            return
        except RuntimeError:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                asyncio.ensure_future(result)
            else:
                loop.run_until_complete(result)
            return


def send(title, content):
    """调用青龙面板通知，返回 (是否成功, 详情)。"""
    module = _load_qinglong_notify()
    if module is None:
        return False, "未找到青龙 notify 模块（非青龙环境或路径异常）"

    channels = _has_channel()
    if channels:
        logger.info("[通知] 检测到青龙通知渠道变量: %s", ", ".join(channels))
    else:
        # 不拦截：变量名/注入时机因青龙版本而异，让 sendNotify 自行判断
        logger.info(
            "[通知] 未在环境变量中检测到已知渠道名，仍将调用面板 sendNotify 尝试"
        )

    send_notify = getattr(module, "sendNotify", None)
    if callable(send_notify):
        try:
            _run_maybe_coroutine(send_notify(title, content))
            return True, "已调用青龙 sendNotify"
        except TypeError as exc:
            logger.warning("[通知] sendNotify 签名不兼容，尝试 send(): %s", exc)
        except Exception as exc:  # noqa: BLE001
            return False, "sendNotify 调用失败: {0}".format(exc)

    fallback = getattr(module, "send", None)
    if callable(fallback):
        try:
            _run_maybe_coroutine(fallback(title, content))
            return True, "已调用青龙 send()"
        except Exception as exc:  # noqa: BLE001
            return False, "send() 调用失败: {0}".format(exc)

    return False, "青龙 notify 模块缺少 sendNotify/send 函数"
