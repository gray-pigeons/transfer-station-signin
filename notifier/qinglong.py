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


# 青龙 notify.py 内部发 HTTP（requests）通常不带超时，海外/网络黑洞环境可能
# 永久挂起（任务卡在通知一步）。这里用独立线程 + result(timeout) 给整个调用
# 加保护：超时即放弃面板渠道（由调度层回退自定义渠道），任务流程不被挂死。
from concurrent.futures import ThreadPoolExecutor  # noqa: E402
from concurrent.futures import TimeoutError as _FutureTimeout  # noqa: E402

_NOTIFY_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tss-notify")

DEFAULT_PANEL_TIMEOUT = 30.0


def _panel_timeout():
    """面板通知调用超时（秒），环境变量 TSS_NOTIFY_TIMEOUT 可调。"""
    raw = str(os.environ.get("TSS_NOTIFY_TIMEOUT") or "").strip()
    try:
        return float(raw) if raw else DEFAULT_PANEL_TIMEOUT
    except ValueError:
        return DEFAULT_PANEL_TIMEOUT


def _invoke_notify(fn, title, content):
    """在 worker 线程里调用 notify 函数（协程返回值就地执行）。"""
    result = fn(title, content)
    _run_maybe_coroutine(result)


def send(title, content):
    """调用青龙面板通知，返回 (是否成功, 详情)。

    ⚠️ 带超时保护：青龙 notify.py 的发送请求普遍无超时，网络黑洞时会挂死任务，
    因此整个调用限制在 ``TSS_NOTIFY_TIMEOUT`` 秒（默认 30）内完成；超时按失败
    返回，调度层会按 panel_first 策略回退企业微信 webhook。
    """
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
    if not callable(send_notify):
        send_notify = getattr(module, "send", None)
    if not callable(send_notify):
        return False, "青龙 notify 模块缺少 sendNotify/send 函数"

    timeout = _panel_timeout()
    future = _NOTIFY_POOL.submit(_invoke_notify, send_notify, title, content)
    try:
        future.result(timeout=timeout)
        return True, "已调用青龙面板通知"
    except _FutureTimeout:
        logger.warning(
            "[通知] 青龙面板通知超过 %.0f 秒未返回（notify.py 发送无超时，"
            "疑似网络黑洞），放弃面板渠道继续后续流程；后台线程随进程退出。"
            "可用环境变量 TSS_NOTIFY_TIMEOUT 调整",
            timeout,
        )
        return False, "面板通知超时({0:.0f}s)".format(timeout)
    except Exception as exc:  # noqa: BLE001
        return False, "面板通知调用失败: {0}".format(exc)
