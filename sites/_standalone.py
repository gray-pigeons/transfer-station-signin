# -*- coding: utf-8 -*-
"""适配器文件直接运行支持。

背景: 青龙里常把定时任务直接指到某个脚本文件（如
``task <repo>/sites/teleagent.py``），而适配器模块原本只能在包上下文中被
main.py 导入，直接运行会报 ``ModuleNotFoundError: No module named 'sites'``。
各 ``sites/<adapter>.py`` 在被直接运行时会调用本模块，复用 main.py 的完整
流程（登录→签到→余额→统一通知），只执行对应 type 的站点。

teleagent 额外提供「极简模式」：环境里没有任何配置来源（TSS_CONFIG_JSON /
TSS_CONFIG / config.json 均不存在）时，仅凭 ``TELEAGENT_TOKEN`` 环境变量即可
运行——与该适配器的前身（独立脚本版 teleagent_signin.py）的使用习惯一致。
"""
from __future__ import annotations

import json
import logging
import os
import sys

logger = logging.getLogger("tss")


def build_minimal_config(site_type, env_token, site_extra=None):
    """构造极简模式的最小配置（单站点 + 环境变量账号源 + panel_first 通知）。"""
    site = {"type": site_type, "token_env": env_token, "accounts": []}
    for key, value in (site_extra or {}).items():
        if value is not None:
            site[key] = value
    return {
        "sites": [site],
        "notify": {"mode": "panel_first"},
        "request": {"timeout": 30, "retries": 2},
    }


def has_config_source():
    """是否存在任何显式配置来源（TSS_CONFIG_JSON / TSS_CONFIG / config.json）。"""
    if os.environ.get("TSS_CONFIG_JSON") or os.environ.get("TSS_CONFIG"):
        return True
    from core.config import default_config_path

    return os.path.isfile(default_config_path())


def run_standalone(site_type, env_token=None, site_extra=None):
    """适配器文件被直接运行时的入口，返回进程退出码。

    - 复用 main.py 入口并附加 ``--site <site_type>``（其余命令行参数透传）；
    - 提供 ``env_token`` 且无任何配置来源时，注入极简模式配置后再执行。
    """
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if root not in sys.path:
        sys.path.insert(0, root)

    if env_token and not has_config_source():
        minimal = build_minimal_config(site_type, env_token, site_extra)
        os.environ["TSS_CONFIG_JSON"] = json.dumps(minimal, ensure_ascii=False)
        logger.info(
            "未检测到任何配置来源，已启用 %s 极简模式（账号来自环境变量 %s）",
            site_type,
            env_token,
        )

    import main as entry  # noqa: C0413 延迟导入，复用项目统一入口

    logger.info("独立运行模式：复用 main.py 流程，只执行 type=%s 的站点", site_type)
    return entry.main(["--site", site_type] + sys.argv[1:])


if __name__ == "__main__":
    # 本模块是内部辅助文件，没有独立任务语义。部分青龙版本开启「自动创建
    # 任务」时会把仓库里新增的 py 一律注册成定时任务（不管内容），误注册到
    # 本文件也只会打印提示并正常退出，无任何副作用。
    print(
        "[tss] sites/_standalone.py 是内部辅助模块，不作为任务入口。"
        "请运行 main.py（全部站点）或 main.py --site <type>（单类型）。",
        flush=True,
    )
