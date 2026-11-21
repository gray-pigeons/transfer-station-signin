# -*- coding: utf-8 -*-
"""账号令牌状态持久化。

refresh token 每次续期后都会轮换（旧值立即失效），因此必须把新值落盘，
否则下一次运行就会因复用旧 token 而失败。状态文件默认为脚本目录下
state.json，已被 .gitignore 排除，请勿提交。
"""
from __future__ import annotations

import json
import logging
import os

logger = logging.getLogger("tss")


class StateStore:
    """简单的 JSON 状态存储（原子写入）。"""

    def __init__(self, path=None):
        self.path = path
        self.data = {}
        if path and os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    loaded = json.load(handle)
                self.data = loaded if isinstance(loaded, dict) else {}
            except (OSError, ValueError) as exc:
                logger.warning("读取状态文件 %s 失败（将重建）: %s", path, exc)
                self.data = {}

    def get(self, key):
        value = self.data.get(key)
        return value if isinstance(value, dict) else {}

    def set(self, key, value):
        self.data[key] = dict(value)
        self.save()

    def remove(self, key):
        if key in self.data:
            del self.data[key]
            self.save()

    def save(self):
        if not self.path:
            return
        directory = os.path.dirname(os.path.abspath(self.path))
        if directory:
            os.makedirs(directory, exist_ok=True)
        tmp_path = "{0}.tmp".format(self.path)
        try:
            with open(tmp_path, "w", encoding="utf-8") as handle:
                json.dump(self.data, handle, ensure_ascii=False, indent=2)
            os.replace(tmp_path, self.path)
        except OSError as exc:
            logger.warning("写入状态文件 %s 失败: %s", self.path, exc)
