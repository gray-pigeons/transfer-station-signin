# -*- coding: utf-8 -*-
"""SheApi 站点适配器（www.sheapi.top，new-api 自定义前端分叉）。

接口结构（2026-11 实测核对）::

    登录:     POST /api/user/login          {"username","password","captcha_id","captcha_code"}
    续期:     POST /api/user/auth/refresh    （空 body，靠 httpOnly refresh cookie，30 天有效）
    签到状态: GET  /api/user/checkin?month=YYYY-MM
    签到:     POST /api/user/checkin         {"captcha_id","captcha_code"}
    用户信息: GET  /api/user/self            → quota（÷500000=美元）
    验证码:   GET  /api/captcha?scene=login|checkin → {captcha_id, image(PNG base64), expires_in}

鉴权与验证码::

- 请求头 ``Authorization: Bearer <access_token>``（约 15 分钟短效）；
- refresh session 存于 httpOnly cookie（登录时 Set-Cookie 下发，30 天有效），
  每次运行先带 cookie 调 ``/api/user/auth/refresh`` 换新 access token，
  cookie 失效才需要重新走「用户名+密码+图形验证码」登录；
- ⚠️ 签到与登录**均强制图形验证码**（服务端校验，实测无 captcha 直接拒绝）。
  本适配器用 ``ddddocr``（纯 Python OCR）自动识别，识别错误会重新拉验证码重试
  （默认最多 ``captcha_retries`` 次，默认 3 次）。装依赖：``pip install ddddocr``。

账号配置::

    {"username": "your-name", "password": "your-password"}

登录成功后 refresh cookie 会随 state.json 持久化（30 天内免再次登录，
也不需要在配置里存任何 token）。
"""
from __future__ import annotations

import base64
import json
import logging
import os
import sys
import time

from sites.base import BaseSite, SiteError

logger = logging.getLogger("tss")

DEFAULT_QUOTA_PER_UNIT = 500000.0
DEFAULT_CAPTCHA_RETRIES = 3


class ApiError(SiteError):
    """SheApi 接口业务错误。"""

    def __init__(self, message, code=None, status=None):
        super(ApiError, self).__init__(message)
        self.api_code = code
        self.http_status = status


def _load_ocr():
    """加载 ddddocr（仅 sheapi 站点需要；未安装时给出明确指引）。"""
    try:
        import ddddocr  # noqa: PLC0415
    except ImportError as exc:
        raise SiteError(
            "sheapi 站点需要图形验证码 OCR，请安装依赖: pip3 install ddddocr "
            "（青龙面板: 依赖管理 → Python3 → 添加 ddddocr）"
        ) from exc
    return ddddocr.DdddOcr(show_ad=False)


class SheApiSite(BaseSite):
    site_type = "sheapi"

    def __init__(self, site_cfg, account_cfg, options=None):
        super(SheApiSite, self).__init__(site_cfg, account_cfg, options)
        options = options or {}
        self.state = options.get("state")
        self.username = str(self.account_cfg.get("username") or "").strip()
        self.password = str(self.account_cfg.get("password") or "")
        self._token = ""
        self._ocr = None
        self._ocr_loaded = False
        try:
            self.quota_per_unit = float(
                self.site_cfg.get("quota_per_unit") or DEFAULT_QUOTA_PER_UNIT
            )
        except (TypeError, ValueError):
            self.quota_per_unit = DEFAULT_QUOTA_PER_UNIT
        try:
            self.captcha_retries = int(
                self.site_cfg.get("captcha_retries") or DEFAULT_CAPTCHA_RETRIES
            )
        except (TypeError, ValueError):
            self.captcha_retries = DEFAULT_CAPTCHA_RETRIES
        # 接口路径可由站点配置覆盖（站点改版无需改代码）
        self.path_login = self.site_cfg.get("login_path") or "/api/user/login"
        self.path_refresh = (
            self.site_cfg.get("refresh_path") or "/api/user/auth/refresh"
        )
        self.path_checkin_status = (
            self.site_cfg.get("checkin_status_path") or "/api/user/checkin"
        )
        self.path_checkin = self.site_cfg.get("checkin_path") or "/api/user/checkin"
        self.path_self = self.site_cfg.get("profile_path") or "/api/user/self"
        self.path_captcha = self.site_cfg.get("captcha_path") or "/api/captcha"
        self.state_key = "sheapi::{0}::{1}".format(
            self.base_url, (self.username or self.account_key).lower()
        )

    # ---------------------------------------------------------------- 请求底层
    def _headers(self):
        headers = {"Accept": "application/json"}
        if self._token:
            headers["Authorization"] = "Bearer {0}".format(self._token)
        return headers

    def _api(self, method, path, json_body=None, ok_codes=(200,), allow_refresh=True):
        """带鉴权的 API 调用；401 时自动用 refresh cookie 换新 token 重试一次。"""
        resp = self.request(
            method, path, json=json_body, headers=self._headers()
        )
        try:
            body = resp.json()
        except ValueError:
            raise ApiError(
                "响应不是 JSON(HTTP {0}): {1}".format(
                    resp.status_code, (resp.text or "")[:120]
                ),
                status=resp.status_code,
            )
        if resp.status_code in ok_codes and body.get("success") is not False:
            return body
        code = body.get("code")
        message = str(body.get("message") or "")
        # 401 → 尝试 refresh 后重试一次
        if (
            allow_refresh
            and resp.status_code == 401
            and (code == "AUTH_UNAUTHORIZED" or "Unauthorized" in message)
        ):
            if self._try_refresh():
                return self._api(
                    method, path, json_body=json_body, ok_codes=ok_codes,
                    allow_refresh=False,
                )
            raise ApiError(
                "登录态失效且续期失败（请检查账号密码或重新登录）",
                code=code, status=resp.status_code,
            )
        raise ApiError(
            "接口返回失败(HTTP {0}): {1}".format(resp.status_code, message[:160]),
            code=code, status=resp.status_code,
        )

    # ---------------------------------------------------------------- 登录鉴权
    def login(self):
        if not (self.username and self.password):
            raise SiteError(
                "sheapi 站点需要 username + password 配置（该站注册即账号密码体系）"
            )
        # 1. 已有有效 access token → 直接用
        if self._load_token_from_state() and self._probe_token():
            logger.info("[%s] 使用续期 token 认证成功", self.name)
            return
        # 2. refresh cookie 续期
        if self._try_refresh():
            logger.info("[%s] refresh cookie 续期成功", self.name)
            return
        # 3. 用户名密码 + 图形验证码登录
        if self._password_login():
            logger.info("[%s] 账号密码+OCR验证码登录成功", self.name)
            return
        raise SiteError(
            "登录失败：验证码多次识别未成功或账号密码错误（详见日志）"
        )

    def _load_token_from_state(self):
        if self.state is None:
            return ""
        entry = self.state.get(self.state_key) or {}
        token = str(entry.get("access_token") or "")
        if not token:
            return ""
        self._token = token
        # 恢复 refresh cookie（httpOnly，需手工回填 session）
        cookie = entry.get("refresh_cookie") or ""
        if cookie:
            self.session.headers.pop("Cookie", None)
            self.session.cookies.clear()
            self.session.cookies.update(self._parse_cookie(cookie))
        return token

    @staticmethod
    def _parse_cookie(raw):
        """把 `k=v; k2=v2` 字符串解析成 requests cookie dict。"""
        result = {}
        for part in str(raw or "").split(";"):
            part = part.strip()
            if "=" in part:
                key, _, value = part.partition("=")
                result[key.strip()] = value.strip()
        return result

    def _save_state(self, refresh_cookie=""):
        if self.state is None:
            return
        entry = {
            "access_token": self._token,
            "saved_at": int(time.time()),
        }
        if refresh_cookie:
            entry["refresh_cookie"] = refresh_cookie
        # 保留历史 refresh_cookie（refresh 响应不回 Set-Cookie 时不清空）
        if not refresh_cookie:
            old = self.state.get(self.state_key) or {}
            if old.get("refresh_cookie"):
                entry["refresh_cookie"] = old["refresh_cookie"]
        self.state.set(self.state_key, entry)

    def _probe_token(self):
        try:
            self._api("GET", self.path_self, allow_refresh=False)
            return True
        except ApiError:
            return False

    def _try_refresh(self):
        """带 refresh cookie 调续期接口换新 access token。"""
        try:
            resp = self.request(
                "POST", self.path_refresh, json={}, headers={"Accept": "application/json"}
            )
        except SiteError as exc:
            logger.debug("[%s] refresh 请求失败(忽略): %s", self.name, exc)
            return False
        try:
            body = resp.json()
        except ValueError:
            return False
        if resp.status_code != 200 or body.get("success") is False:
            logger.info("[%s] refresh cookie 无效或已过期，需重新登录", self.name)
            return False
        data = body.get("data") or {}
        token = str(data.get("access_token") or "")
        if not token:
            return False
        self._token = token
        # requests 自动保存了 Set-Cookie（若有）；把当前 cookie 字符串持久化
        refresh_cookie = self._cookie_header()
        self._save_state(refresh_cookie or None)
        logger.info("[%s] 已续期 access token（有效期至 %s）", self.name,
                    data.get("access_expires_at"))
        return True

    def _cookie_header(self):
        """把当前 session cookie 序列化为 `k=v; ...` 字符串。"""
        if not self.session.cookies:
            return ""
        return "; ".join(
            "{0}={1}".format(c.name, c.value) for c in self.session.cookies
        )

    def _password_login(self):
        for attempt in range(1, self.captcha_retries + 1):
            captcha_id, image_b64 = self._fetch_captcha("login")
            code = self._ocr_image(image_b64)
            if not code:
                continue
            resp = self.request(
                "POST",
                self.path_login,
                json={
                    "username": self.username,
                    "password": self.password,
                    "captcha_id": captcha_id,
                    "captcha_code": code,
                },
                headers={"Accept": "application/json"},
            )
            try:
                body = resp.json()
            except ValueError:
                raise ApiError(
                    "登录响应不是 JSON(HTTP {0})".format(resp.status_code),
                    status=resp.status_code,
                )
            message = str(body.get("message") or "")
            if resp.status_code == 200 and body.get("success") is not False:
                data = body.get("data") or {}
                token = str(data.get("access_token") or "")
                if not token:
                    raise SiteError("登录响应缺少 access_token")
                self._token = token
                refresh_cookie = self._cookie_header()
                self._save_state(refresh_cookie or None)
                return True
            if "验证码" in message:
                logger.info(
                    "[%s] 登录验证码识别错误(第 %s/%s 次): %s",
                    self.name, attempt, self.captcha_retries, message,
                )
                continue
            raise SiteError("账号密码登录失败: {0}".format(message[:160]))
        return False

    # ---------------------------------------------------------------- 验证码
    def _fetch_captcha(self, scene):
        """拉取图形验证码，返回 (captcha_id, image_base64)。无需鉴权。"""
        resp = self.request(
            "GET",
            "{0}?scene={1}".format(self.path_captcha, scene),
            headers={"Accept": "application/json"},
        )
        try:
            body = resp.json()
        except ValueError:
            raise ApiError(
                "验证码响应不是 JSON(HTTP {0})".format(resp.status_code),
                status=resp.status_code,
            )
        data = body.get("data") or {}
        captcha_id = str(data.get("captcha_id") or "")
        image = str(data.get("image") or "")
        if not captcha_id or not image:
            raise ApiError(
                "验证码响应缺少 captcha_id/image（站点改版？）",
                status=resp.status_code,
            )
        return captcha_id, image

    def _ocr_image(self, image_data_url):
        """用 ddddocr 识别验证码图片（data URL 或裸 base64）。"""
        if not self._ocr_loaded:
            self._ocr = _load_ocr()
            self._ocr_loaded = True
        raw = str(image_data_url or "")
        if "," in raw and raw.startswith("data:"):
            raw = raw.split(",", 1)[1]
        try:
            image_bytes = base64.b64decode(raw)
        except (ValueError, TypeError):
            logger.warning("[%s] 验证码图片 base64 解码失败", self.name)
            return ""
        try:
            result = self._ocr.classification(image_bytes)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[%s] OCR 识别异常: %s", self.name, exc)
            return ""
        code = "".join(ch for ch in str(result or "") if ch.isalnum()).lower()
        logger.debug("[%s] 验证码 OCR 结果: %r", self.name, result)
        return code

    # ---------------------------------------------------------------- 业务动作
    def checkin(self):
        # 查状态（已签到直接返回）
        month = time.strftime("%Y-%m")
        status_body = self._api("GET", "{0}?month={1}".format(self.path_checkin_status, month))
        stats = self._extract_stats(status_body)
        if stats and stats.get("checked_in_today"):
            return True, self._claimed_summary(stats), ""
        # 未签到：拉验证码 → OCR → 提交（失败重试）
        for attempt in range(1, self.captcha_retries + 1):
            captcha_id, image_b64 = self._fetch_captcha("checkin")
            code = self._ocr_image(image_b64)
            if not code:
                logger.info("[%s] 签到验证码识别为空，重拉(第 %s 次)", self.name, attempt)
                continue
            resp = self.request(
                "POST",
                self.path_checkin,
                json={"captcha_id": captcha_id, "captcha_code": code},
                headers=self._headers(),
            )
            try:
                body = resp.json()
            except ValueError:
                raise ApiError(
                    "签到响应不是 JSON(HTTP {0})".format(resp.status_code),
                    status=resp.status_code,
                )
            message = str(body.get("message") or "")
            if resp.status_code == 200 and body.get("success") is not False:
                data = body.get("data") or {}
                quota = data.get("quota")
                reward = self._fmt_quota(quota) if quota is not None else ""
                return True, "签到成功", reward
            if "验证码" in message:
                logger.info(
                    "[%s] 签到验证码识别错误(第 %s/%s 次): %s",
                    self.name, attempt, self.captcha_retries, message,
                )
                continue
            raise SiteError("签到失败: {0}".format(message[:160]))
        return (
            False,
            "验证码 {0} 次识别未成功，今日签到未完成（可重跑再试）".format(
                self.captcha_retries
            ),
            "",
        )

    @staticmethod
    def _extract_stats(body):
        data = (body or {}).get("data") or {}
        if isinstance(data, dict):
            stats = data.get("stats")
            return stats if isinstance(stats, dict) else {}
        return {}

    def _claimed_summary(self, stats):
        parts = ["今日已签到"]
        count = stats.get("checkin_count")
        total = stats.get("total_quota")
        if count:
            parts.append("累计 {0} 天".format(count))
        if isinstance(total, (int, float)):
            parts.append("累计获得 {0}".format(self._fmt_quota(total)))
        return "，".join(parts)

    def balance(self):
        body = self._api("GET", self.path_self)
        data = body.get("data") or {}
        quota = data.get("quota")
        if quota is None:
            return ""
        return self._fmt_quota(quota)

    def _fmt_quota(self, quota):
        try:
            return "${0:.2f}".format(float(quota) / self.quota_per_unit)
        except (TypeError, ValueError):
            return "{0}".format(quota)
