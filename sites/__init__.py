# -*- coding: utf-8 -*-
"""站点注册表与构建。

新增站点: 在 sites/ 下新增适配器模块（继承 BaseSite），并在下方 import 后
自动进入 SITE_REGISTRY 即可被配置 type 选中。参见 docs/add-new-site.md。
"""
from __future__ import annotations

import logging
import os

from sites.base import BaseSite, CheckinResult, SiteError, mask_account
from sites.newapi import NewApiSite
from sites.openminds import OpenMindsSite
from sites.sheapi import SheApiSite
from sites.sub2api import Sub2ApiSite
from sites.teleagent import TeleAgentSite, accounts_from_env

logger = logging.getLogger("tss")

SITE_REGISTRY = {
    Sub2ApiSite.site_type: Sub2ApiSite,
    NewApiSite.site_type: NewApiSite,
    OpenMindsSite.site_type: OpenMindsSite,
    SheApiSite.site_type: SheApiSite,
    TeleAgentSite.site_type: TeleAgentSite,
}


def _expand_accounts(site_cfg, site_type):
    """合并 accounts 与 token_env 环境变量源，按 token/账号特征去重。"""
    accounts = []
    for account in site_cfg.get("accounts") or []:
        if isinstance(account, dict):
            accounts.append(account)

    env_name = str(site_cfg.get("token_env") or "").strip()
    if env_name:
        raw = os.environ.get(env_name) or ""
        env_accounts = []
        if site_type == TeleAgentSite.site_type:
            env_accounts = accounts_from_env(raw)
        else:
            # 通用兜底：环境变量整串视为单账号 token（teleagent 之外的类型可自行扩展）
            token = str(raw).strip()
            if token:
                env_accounts = [{"token": token}]
        if env_accounts:
            accounts.extend(env_accounts)
            logger.info(
                "站点 %s 从环境变量 %s 追加了 %d 个账号",
                site_cfg.get("name") or site_type,
                env_name,
                len(env_accounts),
            )
        elif not raw.strip():
            logger.warning(
                "站点 %s 配置了 token_env=%s 但该环境变量未设置，"
                "将只使用 accounts 里的账号",
                site_cfg.get("name") or site_type,
                env_name,
            )

    # 按 token 去重（环境变量与 accounts 重复时保留先前出现的）
    seen = set()
    unique = []
    for account in accounts:
        marker = account.get("token") or account.get("refresh_token") or account.get(
            "access_token"
        ) or account.get("email") or account.get("username") or str(account)
        marker = str(marker).strip()
        if marker and marker in seen:
            continue
        if marker:
            seen.add(marker)
        unique.append(account)
    return unique


def build_sites(cfg, options=None, only_site=None, only_account=None):
    """根据配置构建待执行的站点实例列表（含所有账号）。"""
    sites = []
    for index, site_cfg in enumerate(cfg.get("sites") or []):
        if not isinstance(site_cfg, dict):
            logger.warning("跳过格式错误的站点配置: %r", site_cfg)
            continue
        site_type = str(site_cfg.get("type") or "").strip()
        if not site_type:
            logger.warning("第 %s 个站点缺少 type 字段，已跳过", index + 1)
            continue
        if only_site and site_type != only_site:
            continue
        if not site_cfg.get("enabled", True):
            logger.info(
                "站点 %s 已禁用（enabled=false）", site_cfg.get("name") or site_type
            )
            continue
        cls = SITE_REGISTRY.get(site_type)
        if cls is None:
            logger.warning(
                "未知的站点类型 %s（当前已注册: %s），已跳过",
                site_type,
                ", ".join(sorted(SITE_REGISTRY)),
            )
            continue
        accounts = _expand_accounts(site_cfg, site_type)
        if not accounts:
            logger.warning(
                "站点 %s 未配置任何账号（accounts 为空且 token_env 环境变量未配置），已跳过",
                site_cfg.get("name") or site_type,
            )
            continue
        for account in accounts:
            if not isinstance(account, dict):
                logger.warning("站点 %s 存在格式错误的账号，已跳过", site_type)
                continue
            if only_account:
                keys = (
                    str(account.get("email") or ""),
                    str(account.get("username") or ""),
                    str(account.get("name") or ""),
                )
                if not any(only_account in key for key in keys if key):
                    continue
            try:
                sites.append(cls(site_cfg, account, options))
            except Exception as exc:  # noqa: BLE001
                logger.warning("构建站点 %s 实例失败: %s", site_type, exc)
    return sites
