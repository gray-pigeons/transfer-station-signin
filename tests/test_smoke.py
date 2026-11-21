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
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tests.mock_server import NewApiMock, Sub2ApiMock  # noqa: E402

import main as main_module  # noqa: E402
from core.runner import run  # noqa: E402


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
        assert result.balance == "$12.50", "余额应被解析: {0}".format(result.balance)

        # 第二次运行：今日已签到
        results = run(cfg, state_path=state_path)
        assert results[0].ok and "今日已签到" in results[0].message, results[0].message
        assert "累计 5 天" in results[0].message, results[0].message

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
        assert result.balance == "$12.80", "余额应为 ($12.50+$0.30): {0}".format(result.balance)

        # 第二次运行 → 已签到提示仍视为成功
        results = run(cfg, state_path=fresh_state_dir())
        assert results[0].ok and "已" in results[0].message, results[0].message
        return "newapi 适配器全流程 OK"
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
