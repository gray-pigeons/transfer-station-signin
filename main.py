# -*- coding: utf-8 -*-
# cron: 30 8 * * *
# new Env('transfer-station-signin 公益站自动签到');
"""transfer-station-signin — AI 公益站/中转站自动登录与签到（Python3，支持青龙面板）。

用法::

    python3 main.py                     # 按配置执行全部站点账号
    python3 main.py --dry-run           # 仅登录验证，不执行签到
    python3 main.py --site sub2api      # 只执行指定 type 的站点
    python3 main.py --account foo@bar   # 只执行账号包含该关键字的账号
    python3 main.py --config /path/x.json

配置加载优先级:
    --config 参数 > 环境变量 TSS_CONFIG_JSON > 环境变量 TSS_CONFIG(路径)
    > 当前目录/脚本目录下的 config.json

退出码: 0 全部成功; 1 存在失败账号; 2 配置或环境错误
"""
from __future__ import annotations

import argparse
import logging
import os
import sys

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from core.config import ConfigError, load_config
from core.runner import run, summarize
from notifier import send_all


def setup_logging():
    level = str(os.environ.get("TSS_LOG", "INFO")).upper()
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def build_parser():
    parser = argparse.ArgumentParser(
        prog="transfer-station-signin",
        description="AI 公益站/中转站自动登录与签到（支持青龙面板）",
    )
    parser.add_argument(
        "--config",
        help="配置文件路径（默认: TSS_CONFIG_JSON / TSS_CONFIG 环境变量或 config.json）",
    )
    parser.add_argument(
        "--state",
        help="token 状态文件路径（默认: 脚本目录 state.json）",
    )
    parser.add_argument("--site", help="只执行指定 type 的站点（如 sub2api）")
    parser.add_argument("--account", help="只执行账号包含指定关键字的账号")
    parser.add_argument("--dry-run", action="store_true", help="仅登录验证，不执行签到")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    setup_logging()
    logger = logging.getLogger("tss")
    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print("[配置错误] {0}".format(exc), file=sys.stderr)
        return 2

    try:
        results = run(
            cfg,
            dry_run=args.dry_run,
            only_site=args.site,
            only_account=args.account,
            state_path=args.state,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("执行异常: %s", exc)
        return 2

    if not results:
        print("没有匹配到可执行的站点/账号，请检查配置与过滤参数")
        return 2

    title, content, ok_count = summarize(results)
    print("\n" + content)

    notify_cfg = cfg.get("notify") or {}
    notify_on_success = bool(notify_cfg.get("notify_on_success", True))
    notify_on_failure = bool(notify_cfg.get("notify_on_failure", True))
    all_ok = ok_count == len(results)
    should_notify = not args.dry_run and (
        (all_ok and notify_on_success) or ((not all_ok) and notify_on_failure)
    )
    if should_notify:
        for channel, ok, detail in send_all(cfg, title, content):
            status = "推送成功" if ok else "推送失败"
            logger.info("[通知] %s: %s（%s）", channel, status, detail)

    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
