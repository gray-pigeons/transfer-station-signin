# -*- coding: utf-8 -*-
"""执行编排：构建站点实例 → 逐账号执行 → 输出与通知汇总。"""
from __future__ import annotations

import logging
import os
from datetime import datetime

from core.state import StateStore
from sites import build_sites

logger = logging.getLogger("tss")


def default_state_path():
    env = str(os.environ.get("TSS_STATE") or "").strip()
    if env:
        return env
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, "state.json")


def run(cfg, dry_run=False, only_site=None, only_account=None, state_path=None):
    """按配置执行全部站点账号，返回 CheckinResult 列表。"""
    if state_path is None:
        state_path = default_state_path()
    request_cfg = cfg.get("request") or {}
    options = {
        "state": StateStore(state_path),
        "timeout": request_cfg.get("timeout", 30),
        "retries": request_cfg.get("retries", 2),
    }
    sites = build_sites(
        cfg, options=options, only_site=only_site, only_account=only_account
    )
    results = []
    for site in sites:
        logger.info("开始执行: %s / %s", site.name, site.account_key)
        try:
            result = site.run(dry_run=dry_run)
        except Exception as exc:  # noqa: BLE001 兜底，避免单站点异常中断全局
            logger.exception("站点 %s 执行异常", site.name)
            from sites.base import CheckinResult, mask_account

            result = CheckinResult(
                site=site.name,
                account=mask_account(site.account_key),
                ok=False,
                message="执行异常: {0}".format(exc),
            )
        results.append(result)
        _print_result(result)
    return results


def _print_result(result):
    status = "成功" if result.ok else "失败"
    parts = ["[{0}] {1} {2}".format(result.site, result.account, status), result.message]
    if result.reward:
        parts.append("奖励 {0}".format(result.reward))
    if result.balance:
        parts.append("余额 {0}".format(result.balance))
    line = " | ".join(str(part) for part in parts if str(part).strip())
    for extra in result.extra:
        line += "\n    - {0}".format(extra)
    print(line)
    logger.info(line)


def summarize(results):
    """汇总执行结果，返回 (标题, 正文, 成功数)。"""
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    ok_count = sum(1 for result in results if result.ok)
    title = "公益站签到 {0}/{1}".format(ok_count, len(results))
    lines = ["执行时间: {0}".format(now), ""]
    for result in results:
        status = "成功" if result.ok else "失败"
        line = "[{0}] {1} | {2} | {3}".format(
            result.site, result.account, status, result.message
        )
        if result.reward:
            line += " | 奖励 {0}".format(result.reward)
        if result.balance:
            line += " | 余额 {0}".format(result.balance)
        lines.append(line)
        for extra in result.extra:
            lines.append("  - {0}".format(extra))
    lines.append("")
    lines.append("汇总: {0}/{1} 个账号成功".format(ok_count, len(results)))
    return title, "\n".join(lines), ok_count
