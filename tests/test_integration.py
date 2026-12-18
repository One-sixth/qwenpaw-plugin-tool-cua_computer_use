# -*- coding: utf-8 -*-
"""真实驱动集成测试（需要桌面会话，无桌面时自动跳过）。

覆盖旧插件必失败、新插件必须成功的核心场景：
1. 常驻 driver：观察拿 token → 下一次独立调用仍可用（跨调用不 stale）。
2. 会话隔离：不同 driver 实例的 token 互不可见（真实隔离边界）。
3. clipboard_read include_text 往返。
"""

import asyncio
import json
import os
import re

import pytest


def _desktop_available() -> bool:
    if os.name != "nt":
        return False
    try:
        from cua_driver import CuaDriver

        d = CuaDriver.create()
        asyncio.run(d.shutdown())
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _desktop_available(),
    reason="无可用的桌面会话 / cua-driver",
)


@pytest.fixture(scope="module")
def drivers():
    from cua_driver import CuaDriver

    d1, d2 = CuaDriver.create(), CuaDriver.create()
    yield d1, d2
    asyncio.run(d1.shutdown())
    asyncio.run(d2.shutdown())


def _find_browser_window(driver):
    data = asyncio.run(driver.call_tool("list_windows", json.dumps({})))
    raw = getattr(data, "structured_json", None) or getattr(data, "structuredJson", None)
    if isinstance(raw, str):
        raw = json.loads(raw)
    wins = (raw or {}).get("windows") or (raw or {}).get("_legacy_windows") or []
    for w in wins:
        name = str(w.get("app_name") or w.get("app") or "").lower()
        if "edge" in name or "chrome" in name:
            return w["pid"], w["window_id"]
    pytest.skip("没有可用的浏览器窗口做集成测试")


def _read_token(driver, pid, wid):
    read = asyncio.run(driver.call_tool("get_window_state", json.dumps({
        "pid": pid, "window_id": wid, "include_screenshot": False,
        "max_elements": 300,
    })))
    m = re.search(r"snapshot_id=(s\d+)", read.text)
    row = re.search(r"\[(\d+)\]", read.text)
    if not (m and row):
        pytest.skip("窗口树无可用元素行")
    return m.group(1) + ":" + row.group(1)


def test_token_survives_across_calls(drivers):
    """核心回归：观察拿 token 后，下一次独立调用仍能点（旧版会 stale）。"""
    d1, _ = drivers
    pid, wid = _find_browser_window(d1)
    token = _read_token(d1, pid, wid)
    click = asyncio.run(d1.call_tool("click", json.dumps({
        "pid": pid, "window_id": wid, "element_token": token,
    })))
    assert not click.is_error, f"token stale across calls: {click.text[:300]}"


def test_session_isolation(drivers):
    """不同 driver 实例的 token 互不可见（真实隔离边界）。"""
    d1, d2 = drivers
    pid, wid = _find_browser_window(d1)
    token = _read_token(d1, pid, wid)
    # 用另一个实例的 driver 去点 d1 的 token
    click = asyncio.run(d2.call_tool("click", json.dumps({
        "pid": pid, "window_id": wid, "element_token": token,
    })))
    assert click.is_error, "cross-driver token should be rejected (stale)"


def test_clipboard_roundtrip(drivers):
    d1, _ = drivers
    write = asyncio.run(d1.call_tool("clipboard_write", json.dumps({
        "text": "CUA_CU_ITEST_2026",
    })))
    if getattr(write, "is_error", False):
        pytest.skip(f"系统剪贴板被占用/拒绝访问，非插件缺陷: {write.text[:120]}")
    read = asyncio.run(d1.call_tool("clipboard_read", json.dumps({
        "include_text": True,
    })))
    raw = read.structured_json
    if isinstance(raw, str):
        raw = json.loads(raw)
    assert (raw or {}).get("text") == "CUA_CU_ITEST_2026"
