# -*- coding: utf-8 -*-
"""端到端冒烟测试：使用本地 mock 站点验证 sub2api 适配器全流程。

运行::

    python tests/test_smoke.py

覆盖场景:
1. 账号密码登录（站点未开启验证码）→ 签到成功 → 余额正确；
2. 重复执行 → 「今日已签到」；
3. refresh_token 模式 → 自动续期且轮换后的 token 被持久化到 state.json；
4. 第二次运行直接复用 state 里轮换后的 refresh_token（验证持久化生效）；
5. 错误密码 → 登录失败且有清晰报错；
6. dry-run → 只登录不签到；
7. main.py 命令行入口端到端。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tests.mock_server import (  # noqa: E402
    NewApiMock,
    OpenMindsMock,
    SheApiMock,
    Sub2ApiMock,
    TeleAgentMock,
    WebhookCaptureMock,
)

import main as main_module  # noqa: E402
from core.runner import run  # noqa: E402
from notifier import send_all  # noqa: E402


def make_config(base_url, account, site_extra=None):
    site = {
        "type": "sub2api",
        "name": "Mock 公益站",
        "base_url": base_url,
        "accounts": [account],
    }
    site.update(site_extra or {})
    return {"sites": [site], "request": {"timeout": 10, "retries": 1}}


def fresh_state_dir():
    directory = tempfile.mkdtemp(prefix="tss_smoke_")
    return os.path.join(directory, "state.json")


def test_password_flow():
    mock = Sub2ApiMock()
    base_url = mock.start()
    try:
        state_path = fresh_state_dir()
        cfg = make_config(
            base_url,
            {"email": mock.email, "password": mock.password},
        )
        results = run(cfg, state_path=state_path)
        assert len(results) == 1, "应有 1 个结果"
        result = results[0]
        assert result.ok, "密码模式首次执行应成功: {0}".format(result.message)
        assert "签到成功" in result.message, result.message
        assert result.reward == "$0.30", "奖励金额应被解析: {0}".format(result.reward)
        assert result.balance == "$12.50 → $12.80", "余额应展示前后对比: {0}".format(result.balance)

        # 第二次运行：今日已签到，余额无变化只展示单一值
        results = run(cfg, state_path=state_path)
        assert results[0].ok and "今日已签到" in results[0].message, results[0].message
        assert "累计 5 天" in results[0].message, results[0].message
        assert results[0].balance == "$12.80", results[0].balance

        # state 中应保存了登录返回的 token
        with open(state_path, "r", encoding="utf-8") as handle:
            state = json.load(handle)
        assert state, "state.json 应已写入"
        return "密码模式全流程 OK"
    finally:
        mock.stop()


def test_refresh_flow():
    mock = Sub2ApiMock()
    base_url = mock.start()
    try:
        state_path = fresh_state_dir()
        cfg = make_config(
            base_url,
            {"email": mock.email, "refresh_token": "srt-initial-refresh-token"},
        )
        results = run(cfg, state_path=state_path)
        assert results[0].ok, "refresh 模式首次执行应成功: {0}".format(results[0].message)
        assert "签到成功" in results[0].message, results[0].message

        with open(state_path, "r", encoding="utf-8") as handle:
            state = json.load(handle)
        entry = list(state.values())[0]
        assert entry["refresh_token"] == "mock-refresh-1", entry
        assert entry["access_token"].startswith("mock-access-"), entry

        # 第二次运行：直接复用 state 中轮换后的 refresh_token（配置里的初始值已失效）
        results = run(cfg, state_path=state_path)
        assert results[0].ok and "今日已签到" in results[0].message, results[0].message

        with open(state_path, "r", encoding="utf-8") as handle:
            state = json.load(handle)
        entry = list(state.values())[0]
        assert entry["refresh_token"] == "mock-refresh-2", "应完成第二次轮换: {0}".format(entry)
        return "refresh_token 轮换与持久化 OK"
    finally:
        mock.stop()


def test_bad_password():
    mock = Sub2ApiMock()
    base_url = mock.start()
    try:
        cfg = make_config(
            base_url, {"email": mock.email, "password": "wrong-password"}
        )
        results = run(cfg, state_path=fresh_state_dir())
        result = results[0]
        assert not result.ok, "错误密码应失败"
        assert "登录失败" in result.message, result.message
        return "错误密码报错清晰 OK"
    finally:
        mock.stop()


def test_turnstile_site_rejects_password():
    mock = Sub2ApiMock()
    mock.turnstile_enabled = True
    base_url = mock.start()
    try:
        cfg = make_config(
            base_url, {"email": mock.email, "password": mock.password}
        )
        results = run(cfg, state_path=fresh_state_dir())
        result = results[0]
        assert not result.ok, "开启验证码的站点密码登录应失败"
        assert "人机验证" in result.message and "refresh_token" in result.message, result.message
        return "验证码站点引导提示 OK"
    finally:
        mock.stop()


def test_dry_run():
    mock = Sub2ApiMock()
    base_url = mock.start()
    try:
        cfg = make_config(
            base_url, {"email": mock.email, "password": mock.password}
        )
        results = run(cfg, dry_run=True, state_path=fresh_state_dir())
        result = results[0]
        assert result.ok and "dry-run" in result.message, result.message
        assert not mock.claimed, "dry-run 不应真的签到"
        return "dry-run OK"
    finally:
        mock.stop()


def test_main_entry():
    mock = Sub2ApiMock()
    base_url = mock.start()
    try:
        config_dir = os.path.dirname(fresh_state_dir())
        config_path = os.path.join(config_dir, "config.json")
        state_path = os.path.join(config_dir, "state.json")
        with open(config_path, "w", encoding="utf-8") as handle:
            json.dump(
                make_config(
                    base_url, {"email": mock.email, "password": mock.password}
                ),
                handle,
                ensure_ascii=False,
            )
        code = main_module.main(["--config", config_path, "--state", state_path])
        assert code == 0, "main 应返回 0，实际 {0}".format(code)
        return "main.py 入口 OK"
    finally:
        mock.stop()


def test_newapi_flow():
    mock = NewApiMock()
    base_url = mock.start()
    try:
        cfg = {
            "sites": [
                {
                    "type": "newapi",
                    "name": "Mock NewAPI 站",
                    "base_url": base_url,
                    "accounts": [
                        {"username": mock.username, "password": mock.password}
                    ],
                }
            ],
            "request": {"timeout": 10, "retries": 1},
        }
        results = run(cfg, state_path=fresh_state_dir())
        result = results[0]
        assert result.ok, "newapi 首次执行应成功: {0}".format(result.message)
        assert "签到成功" in result.message, result.message
        assert result.reward == "$0.30", "奖励应换算为美元: {0}".format(result.reward)
        assert result.balance == "$12.50 → $12.80", "余额应展示前后对比: {0}".format(result.balance)

        # 第二次运行 → 已签到提示仍视为成功
        results = run(cfg, state_path=fresh_state_dir())
        assert results[0].ok and "已" in results[0].message, results[0].message
        return "newapi 适配器全流程 OK"
    finally:
        mock.stop()


def make_teleagent_config(api_base, account, site_extra=None):
    site = {
        "type": "teleagent",
        "name": "Mock TeleAgent",
        "base_url": "https://agent.teleai.com.cn",
        "api_base": api_base,
        "verify_delays": [0.05, 0.1],
        "accounts": [account],
    }
    site.update(site_extra or {})
    return {"sites": [site], "request": {"timeout": 10, "retries": 1}}


def test_teleagent_flow():
    mock = TeleAgentMock()
    api_base = mock.start()
    try:
        cfg = make_teleagent_config(api_base, {"name": "主号", "token": mock.token})
        results = run(cfg, state_path=fresh_state_dir())
        result = results[0]
        assert result.ok, "teleagent 首次执行应成功: {0}".format(result.message)
        assert "本次 +5 积分" in result.message, result.message
        assert "本期已领 4 天" in result.message, result.message
        assert result.reward == "+5 积分", result.reward
        assert result.balance == "120 积分 → 125 积分", result.balance

        # 第二次运行：领取接口静默幂等，靠状态判定为已领
        results = run(cfg, state_path=fresh_state_dir())
        result = results[0]
        assert result.ok and "今日已领过" in result.message, result.message
        assert "累计 20 积分" in result.message, result.message
        return "teleagent 全流程 + 静默幂等判定 OK"
    finally:
        mock.stop()


def test_teleagent_invalid_token():
    mock = TeleAgentMock()
    api_base = mock.start()
    try:
        cfg = make_teleagent_config(
            api_base, {"name": "主号", "token": "totally-wrong-token"}
        )
        results = run(cfg, state_path=fresh_state_dir())
        result = results[0]
        assert not result.ok, "错误 token 应失败"
        assert "X-Token" in result.message, result.message
        return "teleagent 无效 token 报错清晰 OK"
    finally:
        mock.stop()


def test_teleagent_v2_fallback():
    mock = TeleAgentMock()
    mock.v2_broken = True
    api_base = mock.start()
    try:
        cfg = make_teleagent_config(api_base, {"name": "主号", "token": mock.token})
        results = run(cfg, state_path=fresh_state_dir())
        result = results[0]
        assert result.ok, "v2 异常时应兑底 v3: {0}".format(result.message)
        assert "本次 +5 积分" in result.message, result.message
        return "teleagent v2兑底v3 OK"
    finally:
        mock.stop()


def test_teleagent_full_headers():
    mock = TeleAgentMock()
    mock.require_full_headers = True
    api_base = mock.start()
    try:
        cfg = make_teleagent_config(api_base, {"name": "主号", "token": mock.token})
        results = run(cfg, state_path=fresh_state_dir())
        result = results[0]
        assert result.ok, "精简头被拒时应自动换全量头: {0}".format(result.message)
        assert "本次 +5 积分" in result.message, result.message
        return "teleagent 全量头自适应 OK"
    finally:
        mock.stop()


def test_notify_panel_first_fallback():
    # 本地无青龙 notify → 面板优先策略应自动回退企业微信，且不重复推送
    hook = WebhookCaptureMock()
    url = hook.start()
    try:
        cfg = {
            "notify": {"mode": "panel_first", "wecom_webhooks": [url]}
        }
        results = send_all(cfg, "测试标题", "测试内容")
        channel_ok = [ch for ch, ok, _ in results if ok]
        assert channel_ok and channel_ok[0].startswith("企业微信"), results
        assert not any(ok for ch, ok, _ in results if "青龙" in ch), results
        assert len(hook.requests) == 1, "panel_first 不应重复推送, {0}".format(
            len(hook.requests)
        )
        payload = hook.requests[0]["json"]
        assert payload["msgtype"] == "markdown", payload
        assert "测试标题" in payload["markdown"]["content"], payload
        return "通知面板优先回退 OK"
    finally:
        hook.stop()


def test_sub2api_dedicated_balance():
    """星驰分支专属余额：主+专属余额显示与分组明细推送。"""
    mock = Sub2ApiMock()
    base_url = mock.start()
    try:
        cfg = make_config(
            base_url,
            {"email": mock.email, "password": mock.password},
            site_extra={"dedicated_balance": True},
        )
        results = run(cfg, state_path=fresh_state_dir())
        result = results[0]
        assert result.ok, result.message
        assert result.balance == (
            "主 $12.50 · 专属 $5.00 → 主 $12.80 · 专属 $5.00"
        ), result.balance
        joined_extra = "\n".join(result.extra)
        assert "专属余额[GPT公益]" in joined_extra, result.extra
        assert "本周消耗 $14.39" in joined_extra, result.extra
        assert "距下一档还需 $14985.61" in joined_extra, result.extra
        return "专属余额显示与分组明细 OK"
    finally:
        mock.stop()


def test_teleagent_token_env():
    """TELEAGENT_TOKEN 环境变量账号源：多账号/备注/去重。"""
    mock = TeleAgentMock()
    api_base = mock.start()
    env_name = "TSS_TEST_TELE_TOKEN"
    old = os.environ.get(env_name)
    try:
        # 备注一#token1 、小号# 同一个 token1（应去重）、无备注 token2 前缀提取
        os.environ[env_name] = (
            "主号#{0}\n小号#{0} & x-token={1}".format(mock.token, mock.token)
        )
        cfg = {
            "sites": [
                {
                    "type": "teleagent",
                    "name": "Mock TeleAgent",
                    "token_env": env_name,
                    "accounts": [],
                    "verify_delays": [0.05, 0.1],
                }
            ],
            "request": {"timeout": 10, "retries": 1},
        }
        # token_env 展开的 base_url 默认值依赖 config 层；直接补上
        cfg["sites"][0]["base_url"] = "https://agent.teleai.com.cn"
        cfg["sites"][0]["api_base"] = api_base
        results = run(cfg, state_path=fresh_state_dir())
        assert len(results) == 1, "两个相同 token 应去重为 1: {0}".format(
            [r.account for r in results]
        )
        assert results[0].ok, results[0].message
        assert results[0].account == "主***", "备注应作为账号名: {0}".format(results[0].account)
        return "环境变量账号源(备注/去重/前缀提取) OK"
    finally:
        if old is None:
            os.environ.pop(env_name, None)
        else:
            os.environ[env_name] = old
        mock.stop()


def make_openminds_config(base_url, account, site_extra=None):
    site = {
        "type": "openminds",
        "name": "Mock OpenMinds",
        "base_url": base_url,
        "accounts": [account],
    }
    site.update(site_extra or {})
    return {"sites": [site], "request": {"timeout": 10, "retries": 1}}


def test_openminds_flow():
    """openminds 全流程：密码登录→自定义签到接口→余额；第二次运行「今日已领取」。"""
    mock = OpenMindsMock()
    base_url = mock.start()
    try:
        state_path = fresh_state_dir()
        cfg = make_openminds_config(
            base_url, {"email": mock.email, "password": mock.password}
        )
        results = run(cfg, state_path=state_path)
        result = results[0]
        assert result.ok, "openminds 首次执行应成功: {0}".format(result.message)
        assert "领取成功" in result.message, result.message
        assert result.reward == "${0:.2f}".format(mock.daily_amount), (
            "奖励金额应被解析: {0}".format(result.reward)
        )
        assert result.balance == ("${0:.2f} → ${1:.2f}").format(
            0.0, mock.daily_amount
        ), "余额应展示前后对比: {0}".format(result.balance)

        # 第二次运行：今日已领取
        results = run(cfg, state_path=state_path)
        result = results[0]
        assert result.ok and "今日已领取" in result.message, result.message
        assert "每日额度" in result.message, result.message
        return "openminds 全流程（自定义签到接口） OK"
    finally:
        mock.stop()


def test_openminds_refresh_flow():
    """openminds refresh_token 模式：自动续期且轮换后的 token 被持久化。"""
    mock = OpenMindsMock()
    base_url = mock.start()
    try:
        state_path = fresh_state_dir()
        cfg = make_openminds_config(
            base_url,
            {"email": mock.email, "refresh_token": "omrt-initial-refresh-token"},
        )
        results = run(cfg, state_path=state_path)
        assert results[0].ok, "refresh 模式首次执行应成功: {0}".format(
            results[0].message
        )

        with open(state_path, "r", encoding="utf-8") as handle:
            state = json.load(handle)
        entry = list(state.values())[0]
        assert entry["refresh_token"] == "mock-om-refresh-1", entry
        assert entry["access_token"].startswith("mock-om-access-"), entry

        # 第二次运行：直接复用 state 中轮换后的 refresh_token
        results = run(cfg, state_path=state_path)
        assert results[0].ok and "今日已领取" in results[0].message, (
            results[0].message
        )
        return "openminds refresh_token 轮换与持久化 OK"
    finally:
        mock.stop()


def _clean_child_env():
    """构造子进程环境：去掉配置类变量，强制 UTF-8 输出。"""
    env = dict(os.environ)
    env.pop("TSS_CONFIG_JSON", None)
    env.pop("TSS_CONFIG", None)
    env.pop("TSS_LOG", None)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def test_standalone_teleagent_run():
    """直接运行 sites/teleagent.py（模拟青龙把任务指到适配器文件）也能完成签到。"""
    mock = TeleAgentMock()
    api_base = mock.start()
    try:
        env = _clean_child_env()
        env["TSS_STATE"] = fresh_state_dir()
        env["TSS_CONFIG_JSON"] = json.dumps(
            {
                "sites": [
                    {
                        "type": "teleagent",
                        "name": "Mock TeleAgent",
                        "api_base": api_base,
                        "token_env": "TSS_STANDALONE_TOKEN",
                        "accounts": [],
                        "verify_delays": [0.05, 0.1],
                    }
                ],
                "request": {"timeout": 10, "retries": 1},
            }
        )
        env["TSS_STANDALONE_TOKEN"] = "主号#{0}".format(mock.token)
        script = os.path.join(ROOT, "sites", "teleagent.py")
        proc = subprocess.run(
            [sys.executable, script],
            env=env,
            capture_output=True,
            encoding="utf-8",
            timeout=90,
            cwd=ROOT,
        )
        assert proc.returncode == 0, "stdout={0} stderr={1}".format(
            proc.stdout, proc.stderr
        )
        assert "签到成功" in proc.stdout, proc.stdout + proc.stderr
        assert "本次 +5 积分" in proc.stdout, proc.stdout
        return "独立运行 sites/teleagent.py OK"
    finally:
        mock.stop()


def test_standalone_sub2api_run():
    """直接运行 sites/sub2api.py 同样可用（复用 main.py 流程只跑该类型）。"""
    mock = Sub2ApiMock()
    base_url = mock.start()
    try:
        env = _clean_child_env()
        env["TSS_STATE"] = fresh_state_dir()
        env["TSS_CONFIG_JSON"] = json.dumps(
            make_config(base_url, {"email": mock.email, "password": mock.password})
        )
        script = os.path.join(ROOT, "sites", "sub2api.py")
        proc = subprocess.run(
            [sys.executable, script],
            env=env,
            capture_output=True,
            encoding="utf-8",
            timeout=90,
            cwd=ROOT,
        )
        assert proc.returncode == 0, "stdout={0} stderr={1}".format(
            proc.stdout, proc.stderr
        )
        assert "签到成功" in proc.stdout, proc.stdout + proc.stderr
        return "独立运行 sites/sub2api.py OK"
    finally:
        mock.stop()


def test_minimal_config_builder():
    """极简模式配置构造：None 值不写入、通知默认 panel_first。"""
    from sites import _standalone

    cfg = _standalone.build_minimal_config(
        "teleagent", "TELEAGENT_TOKEN", {"api_base": None}
    )
    site = cfg["sites"][0]
    assert site["type"] == "teleagent" and site["token_env"] == "TELEAGENT_TOKEN"
    assert "api_base" not in site, "None 值不应写入: {0}".format(site)
    assert cfg["notify"]["mode"] == "panel_first", cfg

    cfg2 = _standalone.build_minimal_config(
        "teleagent", "TELEAGENT_TOKEN", {"api_base": "http://mock.local"}
    )
    assert cfg2["sites"][0]["api_base"] == "http://mock.local"
    return "极简模式配置构造 OK"


def _write_fake_qinglong_notify(directory, variant):
    """生成模拟青龙 notify.py 的临时文件，返回 (路径, 调用记录文件路径)。

    variant=async_send_notify: 新版青龙形态（async sendNotify）；
    variant=sync_send:          仅有同步 send() 的形态；
    两种均把收到的 (title, content) 追加写入 calls 文件供断言。
    """
    calls_path = os.path.join(directory, "fake_notify_calls.txt")
    if variant == "async_send_notify":
        source = (
            "import io\n\n"
            "CALLS = {0!r}\n\n"
            "async def sendNotify(title, content, env=None):\n"
            "    with io.open(CALLS, 'a', encoding='utf-8') as fh:\n"
            "        fh.write(title + '|' + content[:40] + chr(10))\n"
        ).format(calls_path)
    else:
        source = (
            "import io\n\n"
            "CALLS = {0!r}\n\n"
            "def send(title, content, env=None):\n"
            "    with io.open(CALLS, 'a', encoding='utf-8') as fh:\n"
            "        fh.write(title + '|' + content[:40] + chr(10))\n"
        ).format(calls_path)
    notify_path = os.path.join(directory, "notify.py")
    with open(notify_path, "w", encoding="utf-8") as handle:
        handle.write(source)
    return notify_path, calls_path


def test_qinglong_notify_variants():
    """青龙 notify 两种形态（async sendNotify / 同步 send）都能被调用并完成推送。"""
    old_override = os.environ.get("TSS_QINGLONG_NOTIFY_PATH")
    for variant in ("async_send_notify", "sync_send"):
        directory = tempfile.mkdtemp(prefix="tss_ql_notify_")
        notify_path, calls_path = _write_fake_qinglong_notify(directory, variant)
        try:
            os.environ["TSS_QINGLONG_NOTIFY_PATH"] = notify_path
            cfg = {"notify": {"mode": "panel_first"}}
            results = send_all(cfg, "测试标题-{0}".format(variant), "测试内容")
            ok_channels = [ch for ch, ok, _ in results if ok]
            assert ok_channels and "青龙面板通知" in ok_channels[0], (
                "{0}: {1}".format(variant, results)
            )
            with open(calls_path, "r", encoding="utf-8") as handle:
                calls = handle.read()
            assert "测试标题-{0}".format(variant) in calls, calls
        finally:
            if old_override is None:
                os.environ.pop("TSS_QINGLONG_NOTIFY_PATH", None)
            else:
                os.environ["TSS_QINGLONG_NOTIFY_PATH"] = old_override
    return "青龙通知 async/sync 两形态调用 OK"


def test_notify_timeout_fallback():
    """面板通知挂死（notify.py 无超时网络黑洞）时：限时放弃并回退企业微信。"""
    import time as _time

    from notifier import qinglong as ql_module

    directory = tempfile.mkdtemp(prefix="tss_ql_hang_")
    notify_path = os.path.join(directory, "notify.py")
    # 模拟挂死的青龙 notify.py：send 里 sleep 6 秒（超过测试设置的超时 1 秒）
    with open(notify_path, "w", encoding="utf-8") as handle:
        handle.write(
            "import time\n\n"
            "def sendNotify(title, content, env=None):\n"
            "    time.sleep(6)\n"
        )
    old_path = os.environ.get("TSS_QINGLONG_NOTIFY_PATH")
    old_timeout = os.environ.get("TSS_NOTIFY_TIMEOUT")
    hook = WebhookCaptureMock()
    hook_url = hook.start()
    try:
        os.environ["TSS_QINGLONG_NOTIFY_PATH"] = notify_path
        os.environ["TSS_NOTIFY_TIMEOUT"] = "1"
        cfg = {"notify": {"mode": "panel_first", "wecom_webhooks": [hook_url]}}
        started = _time.time()
        results = send_all(cfg, "挂死测试标题", "挂死测试内容")
        elapsed = _time.time() - started
        ok_channels = [ch for ch, ok, _ in results if ok]
        # 面板超时失败（不计入 ok），回退企业微信成功
        assert ok_channels and ok_channels[0].startswith("企业微信"), results
        assert not any(ok for ch, ok, _ in results if "青龙" in ch), results
        assert len(hook.requests) == 1, hook.requests
        assert elapsed < 5, "不应被挂死的面板通知阻塞: {0:.1f}s".format(elapsed)
        # 恢复池子供后续用例（worker 线程 sleep 6s 后自然释放）
        return "面板通知超时保护+回退 OK（{0:.1f}s 内完成）".format(elapsed)
    finally:
        if old_path is None:
            os.environ.pop("TSS_QINGLONG_NOTIFY_PATH", None)
        else:
            os.environ["TSS_QINGLONG_NOTIFY_PATH"] = old_path
        if old_timeout is None:
            os.environ.pop("TSS_NOTIFY_TIMEOUT", None)
        else:
            os.environ["TSS_NOTIFY_TIMEOUT"] = old_timeout
        hook.stop()


def test_standalone_helper_guard():
    """_standalone.py 是内部辅助模块：直接运行应无害退出（退出码 0）。"""
    env = _clean_child_env()
    env.pop("TSS_CONFIG_JSON", None)
    env.pop("TSS_CONFIG", None)
    script = os.path.join(ROOT, "sites", "_standalone.py")
    proc = subprocess.run(
        [sys.executable, script],
        env=env,
        capture_output=True,
        encoding="utf-8",
        timeout=60,
        cwd=ROOT,
    )
    assert proc.returncode == 0, "stdout={0} stderr={1}".format(
        proc.stdout, proc.stderr
    )
    assert "内部辅助模块" in proc.stdout, proc.stdout
    return "_standalone.py 误注册运行无害退出 OK"


def _sheapi_deps_ready():
    """sheapi 测试依赖 ddddocr（真 OCR）与 Pillow（画验证码图），缺任一则跳过。"""
    try:
        import ddddocr  # noqa: F401
        import PIL  # noqa: F401
        return True
    except ImportError:
        return False


def make_sheapi_config(base_url, account, site_extra=None):
    site = {
        "type": "sheapi",
        "name": "Mock SheApi 站",
        "base_url": base_url,
        "accounts": [account],
    }
    site.update(site_extra or {})
    return {"sites": [site], "request": {"timeout": 10, "retries": 1}}


def test_sheapi_flow():
    """sheapi 全流程：密码登录(OCR验证码)→签到→余额；第二次运行免登录直接签到。"""
    if not _sheapi_deps_ready():
        return "跳过（缺 ddddocr/Pillow 依赖，不影响其它用例）"
    mock = SheApiMock()
    base_url = mock.start()
    try:
        state_path = fresh_state_dir()
        cfg = make_sheapi_config(
            base_url, {"username": mock.username, "password": mock.password}
        )
        results = run(cfg, state_path=state_path)
        result = results[0]
        assert result.ok, "sheapi 首次执行应成功: {0}".format(result.message)
        assert "签到成功" in result.message, result.message
        assert result.reward == "$0.24", "签到奖励应换算美元: {0}".format(result.reward)
        assert result.balance == "$1.00 → $1.24", (
            "余额应展示前后对比（含签到奖励）: {0}".format(result.balance)
        )

        # 第二次运行：走 state 里的 refresh cookie 续期，不再验证码登录
        results = run(cfg, state_path=state_path)
        result = results[0]
        assert result.ok and "今日已签到" in result.message, result.message
        assert "累计 1 天" in result.message, result.message
        return "sheapi 全流程（登录+OCR签到+refresh续期） OK"
    finally:
        mock.stop()


def test_sheapi_captcha_retry():
    """签到验证码识别错误/判错时自动重拉重试（fail_first_n=2 仍能签到成功）。"""
    if not _sheapi_deps_ready():
        return "跳过（缺 ddddocr/Pillow 依赖，不影响其它用例）"
    mock = SheApiMock()
    mock.fail_first_n = 2
    base_url = mock.start()
    try:
        cfg = make_sheapi_config(
            base_url,
            {"username": mock.username, "password": mock.password},
            site_extra={"captcha_retries": 3},
        )
        results = run(cfg, state_path=fresh_state_dir())
        result = results[0]
        assert result.ok and "签到成功" in result.message, result.message
        assert mock.claimed, "重试后应真实签到"
        return "sheapi 验证码重试逻辑 OK"
    finally:
        mock.stop()


def test_sheapi_bad_password():
    """错误密码 → 登录失败报错清晰（不误报成功）。"""
    if not _sheapi_deps_ready():
        return "跳过（缺 ddddocr/Pillow 依赖，不影响其它用例）"
    mock = SheApiMock()
    base_url = mock.start()
    try:
        cfg = make_sheapi_config(
            base_url, {"username": mock.username, "password": "wrong-pass"}
        )
        results = run(cfg, state_path=fresh_state_dir())
        result = results[0]
        assert not result.ok, "错误密码应失败"
        assert "登录失败" in result.message, result.message
        return "sheapi 错误密码报错清晰 OK"
    finally:
        mock.stop()


def main():
    cases = [
        ("密码模式全流程", test_password_flow),
        ("refresh_token 模式", test_refresh_flow),
        ("错误密码", test_bad_password),
        ("验证码站点提示", test_turnstile_site_rejects_password),
        ("dry-run", test_dry_run),
        ("main 入口", test_main_entry),
        ("newapi 适配器", test_newapi_flow),
        ("teleagent 签到全流程", test_teleagent_flow),
        ("teleagent 无效token", test_teleagent_invalid_token),
        ("teleagent v2兑底v3", test_teleagent_v2_fallback),
        ("teleagent 全量头自适应", test_teleagent_full_headers),
        ("通知面板优先回退", test_notify_panel_first_fallback),
        ("专属余额推送", test_sub2api_dedicated_balance),
        ("环境变量账号源", test_teleagent_token_env),
        ("独立运行 teleagent.py", test_standalone_teleagent_run),
        ("独立运行 sub2api.py", test_standalone_sub2api_run),
        ("极简模式配置构造", test_minimal_config_builder),
        ("青龙通知两形态", test_qinglong_notify_variants),
        ("面板通知超时回退", test_notify_timeout_fallback),
        ("辅助模块误注册防护", test_standalone_helper_guard),
        ("sheapi 全流程", test_sheapi_flow),
        ("sheapi 验证码重试", test_sheapi_captcha_retry),
        ("sheapi 错误密码", test_sheapi_bad_password),
        ("openminds 全流程", test_openminds_flow),
        ("openminds refresh_token 模式", test_openminds_refresh_flow),
    ]
    failures = []
    for name, func in cases:
        try:
            detail = func()
            print("[PASS] {0}: {1}".format(name, detail))
        except AssertionError as exc:
            failures.append(name)
            print("[FAIL] {0}: {1}".format(name, exc))
        except Exception as exc:  # noqa: BLE001
            failures.append(name)
            print("[FAIL] {0}: 异常 {1!r}".format(name, exc))
    print("")
    if failures:
        print("冒烟测试未通过: {0}".format(", ".join(failures)))
        return 1
    print("全部 {0} 个场景冒烟测试通过。".format(len(cases)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
