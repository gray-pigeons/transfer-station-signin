# -*- coding: utf-8 -*-
"""本地自测用的模拟站点（无需真实账号即可跑通全流程）。

- ``Sub2ApiMock``: sub2api 面板核心接口（含星驰专属余额分支）；
- ``NewApiMock``: new-api 家族常用接口（session cookie + new-api-user 请求头）；
- ``TeleAgentMock``: TeleAgent 积分福利社接口（X-Token 头 + 静默幂等领取）；
- ``WebhookCaptureMock``: 企业微信 webhook 捕获器（记录 POST 并返回 errcode=0）。
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer


class _NoReuseHTTPServer(HTTPServer):
    """禁止端口复用：避免 Windows 下 SO_REUSEADDR 造成前后两个 mock 串台。"""

    allow_reuse_address = False


class Sub2ApiMock(object):
    """实现 sub2api 面板核心接口的最小模拟站点。

    - 登录在 captcha 关闭时可用密码；
    - /auth/refresh 会像真实站点一样轮换 refresh_token（旧值立即失效）；
    - /user/checkin 支持「查询状态 + 领取 + 已领取提示」，领取后余额真实入账；
    - /user/profile 与 /user/dedicated-balance 提供主余额 + 专属余额（星驰分支）。
    """

    def __init__(self):
        self.email = "tester@example.com"
        self.password = "pass-123456"
        self.access_token = ""
        self.refresh_token = "srt-initial-refresh-token"
        self.claimed = False
        self.balance_value = 12.5
        # 专属余额（星驰分支福利机制，按周重置）
        self.dedicated_balance_value = 5.0
        self.dedicated_enabled_flag = True
        self.dedicated_groups = [
            {
                "group_id": 3,
                "group_name": "GPT公益",
                "spent": 14.3868553,
                "granted": 0,
                "per": 15000,
                "amount": 5000,
                "next_at": 14985.6131447,
            }
        ]
        self.turnstile_enabled = False
        self.prize_amount = 0.3
        self.checkin_amount = 0.3
        self.total_count = 4
        self.total_amount = 1.2
        self._counter = 0
        self._server = None
        self.base_url = ""

    def start(self, host="0.0.0.0", port=0):
        handler = self._build_handler()
        # 说明: 个别 Windows 环境下（安全/过滤驱动）会黑洞「绑定到 127.0.0.1 的监听」的
        # 入站连接（连接超时而非拒绝）；绑定 0.0.0.0 后经 127.0.0.1 访问不受影响，
        # 因此 mock 默认绑定任意地址、URL 固定用 127.0.0.1 访问。
        self._server = _NoReuseHTTPServer((host, port), handler)
        thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        thread.start()
        self.base_url = "http://127.0.0.1:{0}".format(self._server.server_address[1])
        return self.base_url

    def stop(self):
        # 说明: Windows 下 OS 可能把刚释放的端口再分配给下一个 mock，而旧监听 socket 可能仍未完全释放，
        # 造成请求串台(打到上一个测试的 mock)。测试是短生命周期进程，这里选择不真正关闭服务器:
        # 端口保持占用不会被复用，daemon 线程随进程退出自动清理，测试因此稳定确定。
        pass

    def _rotate(self):
        self._counter += 1
        self.access_token = "mock-access-{0}".format(self._counter)
        self.refresh_token = "mock-refresh-{0}".format(self._counter)

    def _checkin_status_payload(self):
        return {
            "claimed": self.claimed,
            "available": not self.claimed,
            "amount": self.checkin_amount,
            "total_count": self.total_count + (1 if self.claimed else 0),
            "total_amount": self.total_amount
            + (self.checkin_amount if self.claimed else 0),
            "reset_at": "2026-11-22T00:00:00+08:00",
        }

    def _build_handler(self):
        mock = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"  # keep-alive，避免连接频繁重建造成偶发 RST 竞态

            def log_message(self, *args):
                pass

            def _send(self, status, payload):
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _read_json(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    return json.loads(raw.decode("utf-8") or "{}")
                except ValueError:
                    return {}

            def _authed(self):
                auth = self.headers.get("Authorization", "")
                return bool(mock.access_token) and auth == "Bearer " + mock.access_token

            def _unauthorized(self):
                self._send(
                    401,
                    {"code": "UNAUTHORIZED", "message": "Authorization header is required"},
                )

            def do_GET(self):
                path = self.path.split("?")[0]
                if path == "/api/v1/settings/public":
                    self._send(
                        200,
                        {
                            "code": 0,
                            "message": "success",
                            "data": {
                                "site_name": "Mock 公益站",
                                "turnstile_enabled": mock.turnstile_enabled,
                                "tencent_captcha_enabled": False,
                            },
                        },
                    )
                elif path == "/api/v1/user/profile":
                    if not self._authed():
                        self._unauthorized()
                        return
                    self._send(
                        200,
                        {
                            "code": 0,
                            "message": "success",
                            "data": {
                                "id": 1,
                                "email": mock.email,
                                "balance": mock.balance_value,
                                "dedicated_balance": mock.dedicated_balance_value,
                                "frozen_balance": 0,
                            },
                        },
                    )
                elif path == "/api/v1/user/dedicated-balance":
                    if not self._authed():
                        self._unauthorized()
                        return
                    self._send(
                        200,
                        {
                            "code": 0,
                            "message": "success",
                            "data": {
                                "enabled": mock.dedicated_enabled_flag,
                                "balance": mock.dedicated_balance_value,
                                "week_start": "2026-11-16T00:00:00+08:00",
                                "week_end": "2026-11-23T00:00:00+08:00",
                                "groups": mock.dedicated_groups,
                                "spend_groups": ["Astra-专属余额"],
                            },
                        },
                    )
                elif path == "/api/v1/user/checkin":
                    if not self._authed():
                        self._unauthorized()
                        return
                    self._send(
                        200,
                        {
                            "code": 0,
                            "message": "success",
                            "data": mock._checkin_status_payload(),
                        },
                    )
                elif path == "/api/v1/lottery":
                    if not self._authed():
                        self._unauthorized()
                        return
                    self._send(
                        200,
                        {
                            "code": 0,
                            "message": "success",
                            "data": {
                                "available_tickets": 1,
                                "available_blind_boxes": 1,
                                "draws_today": 0,
                            },
                        },
                    )
                elif path == "/api/v1/lottery/blind-box":
                    if not self._authed():
                        self._unauthorized()
                        return
                    self._send(
                        200,
                        {
                            "code": 0,
                            "message": "success",
                            "data": {"available_blind_boxes": 1},
                        },
                    )
                else:
                    self._send(404, {"code": 404, "message": "404 page not found"})

            def do_POST(self):
                path = self.path.split("?")[0]
                # 先读掉请求体（keep-alive 下未读的 body 会残留在流里，
                # 使下一个请求行被拼上脏字节如 `{}GET` 而返回 501）
                body = self._read_json()
                if path == "/api/v1/auth/login":
                    if (
                        body.get("email") == mock.email
                        and body.get("password") == mock.password
                    ):
                        mock._rotate()
                        self._send(
                            200,
                            {
                                "code": 0,
                                "message": "success",
                                "data": {
                                    "access_token": mock.access_token,
                                    "refresh_token": mock.refresh_token,
                                    "expires_in": 3600,
                                    "token_type": "Bearer",
                                    "user": {"id": 1, "email": mock.email},
                                },
                            },
                        )
                    else:
                        self._send(
                            401,
                            {
                                "code": 401,
                                "message": "邮箱或密码错误",
                                "reason": "INVALID_CREDENTIALS",
                            },
                        )
                elif path == "/api/v1/auth/refresh":
                    if body.get("refresh_token") == mock.refresh_token:
                        mock._rotate()
                        self._send(
                            200,
                            {
                                "code": 0,
                                "message": "success",
                                "data": {
                                    "access_token": mock.access_token,
                                    "refresh_token": mock.refresh_token,
                                    "expires_in": 3600,
                                    "token_type": "Bearer",
                                },
                            },
                        )
                    else:
                        self._send(
                            401,
                            {
                                "code": 401,
                                "message": "invalid refresh token",
                                "reason": "REFRESH_TOKEN_INVALID",
                            },
                        )
                elif path == "/api/v1/user/checkin":
                    if not self._authed():
                        self._unauthorized()
                        return
                    if mock.claimed:
                        self._send(
                            400,
                            {
                                "code": 400,
                                "message": "今日已签到",
                                "reason": "CHECKIN_ALREADY_CLAIMED",
                            },
                        )
                    else:
                        mock.claimed = True
                        # 奖励真实入账，供「签到前后余额对比」展示验证
                        mock.balance_value += mock.checkin_amount
                        self._send(
                            200,
                            {
                                "code": 0,
                                "message": "success",
                                "data": {
                                    "amount": mock.checkin_amount,
                                    "status": {
                                        "claimed": True,
                                        "total_count": mock.total_count + 1,
                                        "total_amount": mock.total_amount
                                        + mock.checkin_amount,
                                    },
                                },
                            },
                        )
                elif path == "/api/v1/lottery/draw":
                    if not self._authed():
                        self._unauthorized()
                        return
                    self._send(
                        200,
                        {
                            "code": 0,
                            "message": "success",
                            "data": {
                                "prize_kind": "balance",
                                "prize_amount": 0.5,
                            },
                        },
                    )
                elif path == "/api/v1/lottery/blind-box/open":
                    if not self._authed():
                        self._unauthorized()
                        return
                    self._send(
                        200,
                        {
                            "code": 0,
                            "message": "success",
                            "data": {"prize_kind": "blind_box"},
                        },
                    )
                else:
                    self._send(404, {"code": 404, "message": "404 page not found"})

        return Handler


class NewApiMock(object):
    """new-api 家族最小模拟站点。

    - POST /api/user/login → {"success": true, "data": {"id": ..}} + session cookie；
    - 用户接口要求 ``new-api-user: <id>`` 请求头与 cookie 同源；
    - POST /api/user/check_in → 签到/已签到；GET /api/user/self → quota 余额。
    """

    def __init__(self):
        self.username = "newapi-user"
        self.password = "np-pass-123"
        self.user_id = 7
        self.session_value = "sess-abc-123"
        self.claimed = False
        self.quota = 6250000  # / 500000 = $12.50
        self.checkin_quota = 150000  # $0.30
        self._server = None
        self.base_url = ""

    def start(self, host="0.0.0.0", port=0):
        handler = self._build_handler()
        # 说明: 个别 Windows 环境下（安全/过滤驱动）会黑洞「绑定到 127.0.0.1 的监听」的
        # 入站连接（连接超时而非拒绝）；绑定 0.0.0.0 后经 127.0.0.1 访问不受影响，
        # 因此 mock 默认绑定任意地址、URL 固定用 127.0.0.1 访问。
        self._server = _NoReuseHTTPServer((host, port), handler)
        thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        thread.start()
        self.base_url = "http://127.0.0.1:{0}".format(self._server.server_address[1])
        return self.base_url

    def stop(self):
        pass

    def _build_handler(self):
        mock = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _send(self, status, payload, set_cookie=None):
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                if set_cookie:
                    self.send_header("Set-Cookie", set_cookie)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _read_json(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    return json.loads(raw.decode("utf-8") or "{}")
                except ValueError:
                    return {}

            def _authed(self):
                cookie = self.headers.get("Cookie") or ""
                header = self.headers.get("new-api-user") or ""
                return (
                    "session=" + mock.session_value in cookie
                    and header == str(mock.user_id)
                )

            def do_GET(self):
                path = self.path.split("?")[0]
                if path == "/api/user/self":
                    if not self._authed():
                        self._send(
                            200,
                            {"success": False, "message": "无权进行此操作，未登录"},
                        )
                        return
                    self._send(
                        200,
                        {
                            "success": True,
                            "message": "",
                            "data": {
                                "id": mock.user_id,
                                "username": mock.username,
                                "quota": mock.quota,
                            },
                        },
                    )
                else:
                    self._send(200, {"success": False, "message": "未知接口"})

            def do_POST(self):
                path = self.path.split("?")[0]
                # 先读掉请求体（keep-alive 协议下避免残留字节串台）
                body = self._read_json()
                if path == "/api/user/login":
                    if (
                        body.get("username") == mock.username
                        and body.get("password") == mock.password
                    ):
                        self._send(
                            200,
                            {
                                "success": True,
                                "message": "",
                                "data": {
                                    "id": mock.user_id,
                                    "username": mock.username,
                                    "quota": mock.quota,
                                },
                            },
                            set_cookie="session={0}; Path=/".format(
                                mock.session_value
                            ),
                        )
                    else:
                        self._send(
                            200,
                            {"success": False, "message": "用户名或密码错误"},
                        )
                elif path == "/api/user/check_in":
                    if not self._authed():
                        self._send(
                            200,
                            {"success": False, "message": "无权进行此操作，未登录"},
                        )
                        return
                    if mock.claimed:
                        self._send(
                            200,
                            {"success": False, "message": "今日已签到，请勿重复操作"},
                        )
                    else:
                        mock.claimed = True
                        mock.quota += mock.checkin_quota
                        self._send(
                            200,
                            {
                                "success": True,
                                "message": "签到成功",
                                "data": {"reward": mock.checkin_quota},
                            },
                        )
                else:
                    self._send(200, {"success": False, "message": "未知接口"})

        return Handler


class TeleAgentMock(object):
    """TeleAgent「积分福利社」最小模拟站点。

    - 所有接口要求请求头 ``X-Token`` 与 mock.token 一致，否则 401；
    - ``require_full_headers=True`` 时精简头（无 X-Nonce）一律 401，
      用于驱动适配器的「401 自动换全量头重试」逻辑；
    - 领取接口静默幂等：无论领没领过都返回 ``{"code":200,"data":[]}``；
    - 领取成功后积分余额即入账，供「前后余额对比」展示验证；
    - ``v2_broken=True`` 时 v2 状态接口返回 code 500，驱动 v3 兜底逻辑。
    """

    def __init__(self):
        self.token = "mock-x-token-abc123"
        self.points = 5            # daily_claimable_points
        self.days = 3              # total_claim_days
        self.total = 15            # total_claimed_points
        self.balance_value = 120   # current_points_balance
        self.claimed = False
        self.v2_broken = False
        self.require_full_headers = False
        self._server = None
        self.base_url = ""

    def start(self, host="0.0.0.0", port=0):
        handler = self._build_handler()
        # 说明: 个别 Windows 环境下（安全/过滤驱动）会黑洞「绑定到 127.0.0.1 的监听」的
        # 入站连接（连接超时而非拒绝）；绑定 0.0.0.0 后经 127.0.0.1 访问不受影响，
        # 因此 mock 默认绑定任意地址、URL 固定用 127.0.0.1 访问。
        self._server = _NoReuseHTTPServer((host, port), handler)
        thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        thread.start()
        self.base_url = "http://127.0.0.1:{0}".format(self._server.server_address[1])
        return self.base_url

    def stop(self):
        pass

    def _task_payload(self):
        return {
            "code": 200,
            "message": "ok",
            "data": {
                "daily_task": {
                    "visible": True,
                    "claimed_today": self.claimed,
                    "daily_claimable_points": self.points,
                    "daily_points": self.points,
                    "total_claim_days": self.days,
                    "total_claimed_points": self.total,
                }
            },
        }

    def _build_handler(self):
        mock = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _send(self, status, payload):
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _reject(self, message):
                self._send(401, {"code": 401, "message": message})

            def _check_auth(self):
                if self.headers.get("X-Token") != mock.token:
                    self._reject("token invalid")
                    return False
                if mock.require_full_headers and not self.headers.get("X-Nonce"):
                    self._reject("missing nonce")
                    return False
                return True

            def do_GET(self):
                path = self.path.split("?")[0]
                if not self._check_auth():
                    return
                if path.endswith("/companyStore/v2/checkDayTask"):
                    if mock.v2_broken:
                        self._send(200, {"code": 500, "message": "backend error"})
                    else:
                        self._send(200, mock._task_payload())
                elif path.endswith("/companyStore/v3/checkDayTask"):
                    self._send(200, mock._task_payload())
                elif path.endswith("/companyStore/checkTask"):
                    # 静默幂等：领取成功与已领取的响应完全一致
                    if not mock.claimed:
                        mock.claimed = True
                        mock.total += mock.points
                        mock.days += 1
                        mock.balance_value += mock.points  # 积分入账
                    self._send(200, {"code": 200, "message": "ok", "data": []})
                elif path.endswith("/companyStore/userCenter"):
                    self._send(
                        200,
                        {
                            "code": 200,
                            "message": "ok",
                            "data": {"current_points_balance": mock.balance_value},
                        },
                    )
                else:
                    self._send(404, {"code": 404, "message": "not found"})

        return Handler


class WebhookCaptureMock(object):
    """模拟企业微信 webhook：记录收到的 POST 并返回 errcode=0。"""

    def __init__(self):
        self.requests = []
        self._server = None
        self.base_url = ""

    def start(self, host="0.0.0.0", port=0):
        handler = self._build_handler()
        # 说明: 个别 Windows 环境下（安全/过滤驱动）会黑洞「绑定到 127.0.0.1 的监听」的
        # 入站连接（连接超时而非拒绝）；绑定 0.0.0.0 后经 127.0.0.1 访问不受影响，
        # 因此 mock 默认绑定任意地址、URL 固定用 127.0.0.1 访问。
        self._server = _NoReuseHTTPServer((host, port), handler)
        thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        thread.start()
        self.base_url = "http://127.0.0.1:{0}".format(self._server.server_address[1])
        return self.base_url

    def stop(self):
        pass

    def _build_handler(self):
        mock = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    payload = json.loads(raw.decode("utf-8") or "{}")
                except ValueError:
                    payload = {"_raw": raw.decode("utf-8", "replace")[:200]}
                mock.requests.append({"path": self.path, "json": payload})
                body = json.dumps({"errcode": 0, "errmsg": "ok"}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        return Handler


class SheApiMock(object):
    """SheApi（new-api 自定义前端分叉）最小模拟站点。

    - 登录/签到均强制图形验证码（无 captcha 参数返回「图形验证码不能为空」，
      错误答案返回「图形验证码错误或已过期」——与真实站点一致）；
    - 验证码图片用 PIL 画白底数字（供 ddddocr 真实识别，无 Pillow 时自动跳过）；
    - 登录成功 Set-Cookie 下发 refresh session（30 天语义）；
    - ``fail_first_n``：前 N 次签到验证码提交强制判错，用于驱动 OCR 重试逻辑。
    """

    def __init__(self):
        self.username = "sheapi-user"
        self.password = "sp-pass-123"
        self.user_id = 7518
        self.quota = 500000          # $1.00
        self.checkin_quota = 121350    # $0.2427（对齐实测）
        self.claimed = False
        self.checkin_count = 0
        self.total_quota = 0
        self.fail_first_n = 0
        self._submit_count = 0
        self._access_counter = 0
        self._session_value = "mock-refresh-sess-1"
        self._captchas = {}           # id -> code
        self._server = None
        self.base_url = ""

    def start(self, host="0.0.0.0", port=0):
        handler = self._build_handler()
        self._server = _NoReuseHTTPServer((host, port), handler)
        thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        thread.start()
        self.base_url = "http://127.0.0.1:{0}".format(
            self._server.server_address[1]
        )
        return self.base_url

    def stop(self):
        pass

    def _new_access_token(self):
        self._access_counter += 1
        return "mock-sheapi-access-{0}".format(self._access_counter)

    def _new_captcha(self):
        import base64
        import io
        import random

        code = "{0:04d}".format(random.randint(1000, 9999))
        try:
            from PIL import Image, ImageDraw, ImageFont

            image = Image.new("RGB", (120, 40), (245, 245, 245))
            draw = ImageDraw.Draw(image)
            # 用大号 truetype 字体（OCR 识别率高；PIL 默认 tiny 字体识别率低）
            font = None
            for candidate in (
                "C:\\Windows\\Fonts\\arial.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
            ):
                try:
                    font = ImageFont.truetype(candidate, 28)
                    break
                except Exception:  # noqa: BLE001 平台无该字体
                    continue
            for i, ch in enumerate(code):
                if font:
                    draw.text((10 + i * 28, 6), ch, fill=(20, 20, 20), font=font)
                else:
                    draw.text((10 + i * 28, 6), ch, fill=(20, 20, 20))
            buf = io.BytesIO()
            image.save(buf, format="PNG")
            image_b64 = "data:image/png;base64," + base64.b64encode(
                buf.getvalue()
            ).decode("ascii")
        except ImportError:
            # 无 Pillow 时退化为「答案即图片」的伪验证码（测试用注入路径）
            image_b64 = "data:image/png;base64," + base64.b64encode(
                code.encode("ascii")
            ).decode("ascii")
        import uuid

        captcha_id = str(uuid.uuid4())
        self._captchas[captcha_id] = code
        return captcha_id, image_b64

    def _build_handler(self):
        mock = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _send(self, status, payload, set_cookie=None):
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                if set_cookie:
                    self.send_header("Set-Cookie", set_cookie)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _read_json(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    return json.loads(raw.decode("utf-8") or "{}")
                except ValueError:
                    return {}

            def _bearer(self):
                auth = self.headers.get("Authorization") or ""
                expected = "Bearer " + ("mock-sheapi-access-{0}".format(mock._access_counter))
                return bool(mock._access_counter) and auth == expected

            def _cookie_ok(self):
                cookie = self.headers.get("Cookie") or ""
                return "sheapi_refresh=" + mock._session_value in cookie

            def do_GET(self):
                path, _, query = self.path.partition("?")
                params = {}
                for part in query.split("&"):
                    if "=" in part:
                        k, _, v = part.partition("=")
                        params[k] = v
                if path == "/api/captcha":
                    scene = params.get("scene", "login")
                    captcha_id, image_b64 = mock._new_captcha()
                    self._send(
                        200,
                        {
                            "success": True,
                            "data": {
                                "captcha_id": captcha_id,
                                "image": image_b64,
                                "expires_in": 300,
                                "scene": scene,
                            },
                        },
                    )
                elif path == "/api/user/checkin":
                    if not self._bearer():
                        self._send(
                            401,
                            {
                                "code": "AUTH_UNAUTHORIZED",
                                "message": "Unauthorized, invalid access token",
                                "success": False,
                            },
                        )
                        return
                    month = params.get("month", "")
                    self._send(
                        200,
                        {
                            "success": True,
                            "data": {
                                "enabled": True,
                                "max_quota": 250000,
                                "min_quota": 50000,
                                "stats": {
                                    "checked_in_today": mock.claimed,
                                    "checkin_count": mock.checkin_count,
                                    "records": [],
                                    "total_checkins": mock.checkin_count,
                                    "total_quota": mock.total_quota,
                                },
                            },
                        },
                    )
                elif path == "/api/user/self":
                    if not self._bearer():
                        self._send(
                            401,
                            {
                                "code": "AUTH_UNAUTHORIZED",
                                "message": "Unauthorized, invalid access token",
                                "success": False,
                            },
                        )
                        return
                    self._send(
                        200,
                        {
                            "success": True,
                            "data": {
                                "id": mock.user_id,
                                "username": mock.username,
                                "quota": mock.quota,
                                "used_quota": 0,
                            },
                        },
                    )
                else:
                    self._send(404, {"success": False, "message": "not found"})

            def do_POST(self):
                path, _, _query = self.path.partition("?")
                body = self._read_json()
                if path == "/api/user/login":
                    captcha_ok = (
                        body.get("captcha_id") in mock._captchas
                        and body.get("captcha_code")
                        == mock._captchas.get(body.get("captcha_id"))
                    )
                    if not body.get("captcha_id") or not body.get("captcha_code"):
                        self._send(
                            200,
                            {"success": False, "message": "图形验证码不能为空"},
                        )
                        return
                    if not captcha_ok:
                        self._send(
                            200,
                            {"success": False, "message": "图形验证码错误或已过期"},
                        )
                        return
                    if (
                        body.get("username") == mock.username
                        and body.get("password") == mock.password
                    ):
                        token = mock._new_access_token()
                        self._send(
                            200,
                            {
                                "success": True,
                                "message": "",
                                "data": {
                                    "access_token": token,
                                    "access_expires_at": 1795320671,
                                    "token_type": "Bearer",
                                    "session": {
                                        "sid": "s1",
                                        "expires_at": 1797909303,
                                    },
                                    "user": {
                                        "id": mock.user_id,
                                        "username": mock.username,
                                        "quota": mock.quota,
                                    },
                                },
                            },
                            set_cookie="sheapi_refresh={0}; Path=/; HttpOnly".format(
                                mock._session_value
                            ),
                        )
                    else:
                        self._send(
                            200,
                            {"success": False, "message": "用户名或密码错误"},
                        )
                elif path == "/api/user/auth/refresh":
                    if not self._cookie_ok():
                        self._send(
                            401,
                            {
                                "code": "AUTH_UNAUTHORIZED",
                                "message": "Unauthorized, invalid access token",
                                "success": False,
                            },
                        )
                        return
                    token = mock._new_access_token()
                    self._send(
                        200,
                        {
                            "success": True,
                            "data": {
                                "access_token": token,
                                "access_expires_at": 1795320671,
                                "token_type": "Bearer",
                                "session": {
                                    "sid": "s1",
                                    "expires_at": 1797909303,
                                },
                                "user": {
                                    "id": mock.user_id,
                                    "username": mock.username,
                                    "quota": mock.quota,
                                },
                            },
                        },
                    )
                elif path == "/api/user/checkin":
                    if not self._bearer():
                        self._send(
                            401,
                            {
                                "code": "AUTH_UNAUTHORIZED",
                                "message": "Unauthorized, invalid access token",
                                "success": False,
                            },
                        )
                        return
                    if not body.get("captcha_id") or not body.get("captcha_code"):
                        self._send(
                            200,
                            {"success": False, "message": "图形验证码不能为空"},
                        )
                        return
                    mock._submit_count += 1
                    captcha_ok = (
                        body.get("captcha_id") in mock._captchas
                        and body.get("captcha_code")
                        == mock._captchas.get(body.get("captcha_id"))
                    )
                    forced_fail = mock._submit_count <= mock.fail_first_n
                    if not captcha_ok or forced_fail:
                        self._send(
                            200,
                            {"success": False, "message": "图形验证码错误或已过期"},
                        )
                        return
                    if mock.claimed:
                        self._send(
                            200,
                            {"success": False, "message": "今日已签到，请勿重复签到"},
                        )
                        return
                    mock.claimed = True
                    mock.checkin_count += 1
                    mock.quota += mock.checkin_quota
                    mock.total_quota += mock.checkin_quota
                    self._send(
                        200,
                        {
                            "success": True,
                            "message": "",
                            "data": {"quota": mock.checkin_quota},
                        },
                    )
                else:
                    self._send(404, {"success": False, "message": "not found"})

        return Handler


class OpenMindsMock(object):
    """OpenMinds 公益站最小模拟站点。

    - 认证接口与 sub2api 标准一致（/api/v1/auth/login、/api/v1/auth/refresh、
      /api/v1/user/profile），refresh_token 轮换语义同 Sub2ApiMock；
    - 签到接口为站长自定义（/claim/api/status、/claim/api/daily），
      响应为裸 JSON（非 {code,data} 包装），与真实站点一致；
    - 领取后余额真实入账，供「签到前后余额对比」展示验证。
    """

    def __init__(self):
        self.email = "openminds@example.com"
        self.password = "om-pass-123456"
        self.access_token = ""
        self.refresh_token = "omrt-initial-refresh-token"
        self.claimed = False
        self.enabled = True
        self.target_usd = 124.73
        self.available = 124.73
        self.daily_amount = 124.73
        self.balance_value = 0.0
        self._counter = 0
        self._server = None
        self.base_url = ""

    def start(self, host="0.0.0.0", port=0):
        handler = self._build_handler()
        self._server = _NoReuseHTTPServer((host, port), handler)
        thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        thread.start()
        self.base_url = "http://127.0.0.1:{0}".format(self._server.server_address[1])
        return self.base_url

    def stop(self):
        pass

    def _rotate(self):
        self._counter += 1
        self.access_token = "mock-om-access-{0}".format(self._counter)
        self.refresh_token = "mock-om-refresh-{0}".format(self._counter)

    def _build_handler(self):
        mock = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _send(self, status, payload):
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _read_json(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    return json.loads(raw.decode("utf-8") or "{}")
                except ValueError:
                    return {}

            def _authed(self):
                auth = self.headers.get("Authorization", "")
                return bool(mock.access_token) and auth == "Bearer " + mock.access_token

            def _unauthorized(self):
                self._send(
                    401,
                    {"code": "UNAUTHORIZED", "message": "Authorization header is required"},
                )

            def do_GET(self):
                path = self.path.split("?")[0]
                if path == "/api/v1/settings/public":
                    self._send(
                        200,
                        {
                            "code": 0,
                            "message": "success",
                            "data": {
                                "site_name": "Mock OpenMinds",
                                "turnstile_enabled": False,
                                "tencent_captcha_enabled": False,
                            },
                        },
                    )
                elif path == "/api/v1/user/profile":
                    if not self._authed():
                        self._unauthorized()
                        return
                    self._send(
                        200,
                        {
                            "code": 0,
                            "message": "success",
                            "data": {
                                "id": 1,
                                "email": mock.email,
                                "balance": mock.balance_value,
                            },
                        },
                    )
                elif path == "/claim/api/status":
                    if not self._authed():
                        self._unauthorized()
                        return
                    self._send(
                        200,
                        {
                            "target_usd": mock.target_usd,
                            "available": 0.0 if mock.claimed else mock.available,
                            "claimed_today": mock.claimed,
                            "enabled": mock.enabled,
                            "balance": mock.balance_value,
                        },
                    )
                else:
                    self._send(404, {"code": 404, "message": "404 page not found"})

            def do_POST(self):
                path = self.path.split("?")[0]
                body = self._read_json()
                if path == "/api/v1/auth/login":
                    if (
                        body.get("email") == mock.email
                        and body.get("password") == mock.password
                    ):
                        mock._rotate()
                        self._send(
                            200,
                            {
                                "code": 0,
                                "message": "success",
                                "data": {
                                    "access_token": mock.access_token,
                                    "refresh_token": mock.refresh_token,
                                    "expires_in": 3600,
                                    "token_type": "Bearer",
                                },
                            },
                        )
                    else:
                        self._send(
                            401,
                            {
                                "code": 401,
                                "message": "邮箱或密码错误",
                                "reason": "INVALID_CREDENTIALS",
                            },
                        )
                elif path == "/api/v1/auth/refresh":
                    if body.get("refresh_token") == mock.refresh_token:
                        mock._rotate()
                        self._send(
                            200,
                            {
                                "code": 0,
                                "message": "success",
                                "data": {
                                    "access_token": mock.access_token,
                                    "refresh_token": mock.refresh_token,
                                    "expires_in": 3600,
                                    "token_type": "Bearer",
                                },
                            },
                        )
                    else:
                        self._send(
                            401,
                            {
                                "code": 401,
                                "message": "invalid refresh token",
                                "reason": "REFRESH_TOKEN_INVALID",
                            },
                        )
                elif path == "/claim/api/daily":
                    if not self._authed():
                        self._unauthorized()
                        return
                    if mock.claimed:
                        self._send(
                            400,
                            {"error": "今日已领取，请勿重复操作"},
                        )
                        return
                    mock.claimed = True
                    mock.balance_value += mock.daily_amount
                    self._send(
                        200,
                        {"amount": mock.daily_amount},
                    )
                else:
                    self._send(404, {"code": 404, "message": "404 page not found"})

        return Handler
