# -*- coding: utf-8 -*-
"""配置加载与校验。

加载优先级:
    1. --config 命令行参数指定的文件
    2. 环境变量 TSS_CONFIG_JSON（完整配置 JSON，青龙面板推荐方式）
    3. 环境变量 TSS_CONFIG（配置文件路径）
    4. 当前目录 / 脚本目录下的 config.json
"""
from __future__ import annotations

import json
import logging
import os

logger = logging.getLogger("tss")

CONFIG_HELP = (
    "未找到配置。支持以下方式:\n"
    "  1) 在脚本目录创建 config.json（可参考仓库内 config.example.json）;\n"
    "  2) 设置环境变量 TSS_CONFIG_JSON 为完整配置 JSON（青龙面板推荐）;\n"
    "  3) 设置环境变量 TSS_CONFIG 指向配置文件路径。"
)


class ConfigError(Exception):
    """配置缺失或非法。"""


def project_root():
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def default_config_path():
    """按「当前目录 → 项目根目录」顺序寻找 config.json。"""
    candidates = [
        os.path.join(os.getcwd(), "config.json"),
        os.path.join(project_root(), "config.json"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    return candidates[-1]


def load_config(config_path=None):
    """加载并校验配置，返回配置 dict；失败抛出 ConfigError。"""
    if config_path:
        raw, source = _read_file(config_path), config_path
    else:
        env_json = str(os.environ.get("TSS_CONFIG_JSON") or "").strip()
        if env_json:
            raw, source = env_json, "环境变量 TSS_CONFIG_JSON"
        else:
            env_path = str(os.environ.get("TSS_CONFIG") or "").strip()
            if env_path:
                if not os.path.isfile(env_path):
                    raise ConfigError(
                        "环境变量 TSS_CONFIG 指向的文件不存在: {0}".format(env_path)
                    )
                raw, source = _read_file(env_path), env_path
            else:
                path = default_config_path()
                if os.path.isfile(path):
                    raw, source = _read_file(path), path
                else:
                    raise ConfigError(CONFIG_HELP)

    try:
        cfg = json.loads(raw)
    except ValueError as exc:
        raise ConfigError(
            "配置不是合法 JSON（来源: {0}）: {1}".format(source, exc)
        )

    validate(cfg)
    logger.info("已加载配置（来源: %s）", source)
    return cfg


def _read_file(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read()
    except OSError as exc:
        raise ConfigError("读取配置文件 {0} 失败: {1}".format(path, exc))


def validate(cfg):
    """轻量校验配置结构，返回 cfg；问题较多时抛出 ConfigError。"""
    if not isinstance(cfg, dict):
        raise ConfigError("配置必须是 JSON 对象。\n" + CONFIG_HELP)

    sites = cfg.get("sites")
    if not isinstance(sites, list) or not sites:
        raise ConfigError("配置缺少 sites 数组（至少一个站点）。\n" + CONFIG_HELP)

    issues = []
    for index, site in enumerate(sites, 1):
        label = "站点#{0}({1})".format(index, (site or {}).get("name") or (site or {}).get("type") or "?")
        if not isinstance(site, dict):
            issues.append("{0}: 必须是 JSON 对象".format(label))
            continue
        site_type = str(site.get("type") or "").strip()
        if not site_type:
            issues.append(
                "{0}: 缺少 type 字段（如 sub2api / newapi / openminds / teleagent / sheapi）".format(label)
            )
            continue
        token_env = str(site.get("token_env") or "").strip()
        if not site.get("enabled", True):
            # 已禁用的站点不参与校验与执行（可用 enabled:false 放占位配置）
            continue
        if site_type == "teleagent" and not str(
            site.get("base_url") or ""
        ).strip():
            # teleagent 固定官方域名，base_url 可省略
            site["base_url"] = "https://agent.teleai.com.cn"
        if site_type == "sheapi" and not str(
            site.get("base_url") or ""
        ).strip():
            # sheapi 同样固定官方域名
            site["base_url"] = "https://www.sheapi.top"
        if not str(site.get("base_url") or "").strip():
            issues.append("{0}: 缺少 base_url".format(label))
        accounts = site.get("accounts")
        if (not isinstance(accounts, list) or not accounts) and not token_env:
            issues.append(
                "{0}: 缺少 accounts 数组（或配置 token_env 从环境变量读取账号）".format(label)
            )
            continue
        if token_env:
            continue  # 环境变量账号源的结构在运行时展开，这里不再逐一校验
        for acc_index, account in enumerate(accounts, 1):
            if not isinstance(account, dict):
                issues.append("{0} 账号#{1}: 必须是 JSON 对象".format(label, acc_index))
                continue
            has_login = any(
                account.get(key)
                for key in ("email", "username", "access_token", "refresh_token", "token")
            )
            if not has_login:
                issues.append(
                    "{0} 账号#{1}: 至少需要 email/username/password 或 "
                    "refresh_token/access_token/token 其一".format(label, acc_index)
                )

    if issues:
        raise ConfigError("配置校验失败:\n  - " + "\n  - ".join(issues))
    return cfg
