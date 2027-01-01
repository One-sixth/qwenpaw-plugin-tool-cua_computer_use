# -*- coding: utf-8 -*-
"""SDK 真实加载测试：用 PluginTestHost 按新 SDK 契约加载本插件。"""

import asyncio
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture(scope="module")
def host():
    from qwenpaw.plugins.testing import PluginTestHost

    h = PluginTestHost(ROOT / "_sdk_test_root")
    h._enter()
    asyncio.run(h.load(ROOT))
    yield h
    asyncio.run(h.close())


def test_tool_registered(host):
    tools = asyncio.run(host.available_tools())
    assert "cua_computer_use" in tools


def test_skill_registered(host):
    """操作指引由插件动态注册为 skill，不常驻系统提示词。"""
    files = asyncio.run(host.skill_files(workspace_id="test"))
    assert "cua-computer-use/SKILL.md" in files
    text = asyncio.run(host.read_skill("cua-computer-use/SKILL.md", workspace_id="test"))
    assert "cua_computer_use" in text
    assert "act" in text and "find" in text
    prompt = asyncio.run(host.build_prompt(workspace_id="w", session_id="s"))
    assert "推荐高层动作" not in prompt


def test_tool_missing_action_rejected_by_schema(host):
    # action 是必填，SDK 在 handler 之前校验
    from qwenpaw.plugins.errors import ToolInputError

    with pytest.raises(ToolInputError):
        asyncio.run(host.call_tool("cua_computer_use", {}))


def test_tool_bad_params_rejected_by_schema(host):
    # SDK 在 handler 之前做 schema 校验，params 必须是对象
    from qwenpaw.plugins.errors import ToolInputError

    with pytest.raises(ToolInputError):
        asyncio.run(host.call_tool("cua_computer_use", {
            "action": "click", "params": "not-dict",
        }))


def test_clipboard_read_returns_text(host):
    """真实驱动：写入测试串后能读回（回归 include_text + 渲染层透出）。"""
    write = asyncio.run(host.call_tool("cua_computer_use", {
        "action": "clipboard_write", "params": {"text": "CUA_CU_SDKTEST_2026"},
    }))
    if write.is_error:
        pytest.skip(f"系统剪贴板被占用/拒绝访问，非插件缺陷: {str(write)[:120]}")
    result = asyncio.run(host.call_tool("cua_computer_use", {
        "action": "clipboard_read", "params": {"include_text": True},
    }))
    text = str(result)
    assert "CUA_CU_SDKTEST_2026" in text, f"clipboard text lost: {text[:400]}"


def test_list_windows_real(host):
    result = asyncio.run(host.call_tool("cua_computer_use", {"action": "list_windows"}))
    text = str(result)
    assert "pid" in text and "window_id" in text


def test_unknown_action_error_lists_available_actions(host):
    """盲测反馈：Unknown tool 太干巴，报错应列出可用动作。"""
    result = asyncio.run(host.call_tool("cua_computer_use", {
        "action": "foobar_action_xyz", "params": {},
    }))
    assert result.is_error
    text = str(result)
    assert "可用插件动作" in text
    assert "find" in text and "act" in text
