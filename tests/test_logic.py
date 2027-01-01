# -*- coding: utf-8 -*-
"""逻辑层单元测试：不依赖真实桌面，用 fake driver 覆盖全部修复点。"""

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import plugin as P  # noqa: E402


# ---------------- 渲染 ----------------


def test_render_plain_string():
    assert P.render("hello\nworld") == "hello\nworld"


def test_render_clipboard_text_from_structured_json():
    # 回归：clipboard_read 文本在 structured_json.text，顶层只有摘要句
    data = {
        "text": "Clipboard read succeeded (4 type(s); text requested).",
        "structured_json": {"text": "真实剪贴板内容", "types": ["CF_TEXT"]},
    }
    out = P.render(data)
    assert "真实剪贴板内容" in out
    assert out.index("真实剪贴板内容") > out.index("Clipboard read")


def test_render_clipboard_structured_json_as_string():
    data = {
        "text": "summary",
        "structured_json": json.dumps({"text": "载荷文本"}),
    }
    assert "载荷文本" in P.render(data)


def test_render_screenshot_note():
    out = P.render({"text": "ok", "screenshot_path": r"D:\Temp\x.png"})
    assert out.endswith("[截图] " + r"D:\Temp\x.png")


def test_render_truncates_only_text():
    long = "x" * (P._MAX_TEXT_CHARS + 500)
    out = P.render({"text": long, "screenshot_path": "p.png"})
    assert "[内容已截断]" in out
    assert out.endswith("[截图] p.png")


def test_render_no_output():
    assert P.render({}) == "(无输出)"


# ---------------- list_tools 瘦身 ----------------


def test_slim_tools_drops_policy_json():
    raw = json.dumps({
        "tools": [{"name": "click"}, {"name": "observe"}, {"name": "click"}],
        "enforcement_adapters": [{"id": "desktop_input", "secret": "x" * 500}],
    })
    out = P._slim_tools(raw)
    assert "enforcement_adapters" not in out
    assert "secret" not in out
    assert "click" in out and "observe" in out
    assert out.count("- click") == 1  # 去重


def test_slim_tools_bad_json_falls_back():
    assert "not-json" in P._slim_tools("not-json")


# ---------------- session 管理 ----------------


def test_session_label_stable_and_isolated():
    a = P._DriverRuntime.session_label("session-A")
    a2 = P._DriverRuntime.session_label("session-A")
    b = P._DriverRuntime.session_label("session-B")
    assert a == a2
    assert a != b
    assert a.startswith(P._SESSION_PREFIX)


def test_runtime_acquire_reuses_per_session_driver():
    rt = P._DriverRuntime()
    created = []
    started = []

    class FakeDriver:
        async def start_session(self, inp):
            started.append(inp.session)

    def fake_create():
        d = FakeDriver()
        created.append(d)
        return d

    import cua_driver

    orig = cua_driver.CuaDriver.create
    cua_driver.CuaDriver.create = staticmethod(fake_create)
    try:
        asyncio.run(rt.acquire("s1"))
        asyncio.run(rt.acquire("s1"))
        asyncio.run(rt.acquire("s2"))
    finally:
        cua_driver.CuaDriver.create = orig
    assert len(created) == 2  # 每会话一个实例，同会话复用
    assert len(started) == 2  # 每实例 start_session 一次
    assert started[0] != started[1]


def test_runtime_drivers_are_isolated():
    rt = P._DriverRuntime()
    import cua_driver

    class FakeDriver:
        async def start_session(self, inp):
            pass

    orig = cua_driver.CuaDriver.create
    cua_driver.CuaDriver.create = staticmethod(lambda: FakeDriver())
    try:
        d1, _ = asyncio.run(rt.acquire("s1"))
        d2, _ = asyncio.run(rt.acquire("s2"))
    finally:
        cua_driver.CuaDriver.create = orig
    assert d1 is not d2  # 不同会话 → 不同 driver 实例（token 隔离边界）


def test_runtime_invalidate_drops_one_session_and_shuts_down():
    rt = P._DriverRuntime()

    class D:
        def __init__(self):
            self.shutdown_calls = 0

        async def shutdown(self):
            self.shutdown_calls += 1

    d1, d2 = D(), D()
    rt._drivers["s1"] = d1
    rt._drivers["s2"] = d2
    rt._started.add(P._DriverRuntime.session_label("s1"))
    asyncio.run(rt.invalidate("s1"))
    assert "s1" not in rt._drivers and "s2" in rt._drivers
    assert P._DriverRuntime.session_label("s1") not in rt._started
    assert d1.shutdown_calls == 1  # 优雅停止被丢弃的实例
    assert d2.shutdown_calls == 0


# ---------------- 树解析与语义定位 ----------------


TREE = "\n".join([
    "window_id=66792 pid=2592 elements=6 snapshot_id=s00000042 ui_tree_revision=1",
    "element_token for row [N] = s00000042:N",
    '- Window "Edge"',
    '  - Pane "Edge"',
    '          - [3] Button "新建标签页" [id=view_28 actions=[invoke]]',
    '          - [9] Edit "地址和搜索栏" [value="abc" actions=[set_value,text]]',
    '          - [12] TabItem "chat-试用 computer_use" [selected=true actions=[select]]',
])


def test_parse_tree():
    sid, rows = P.parse_tree(TREE)
    assert sid == "s00000042"
    assert len(rows) == 3
    assert rows[0] == {"index": 3, "role": "Button", "name": "新建标签页", "token": "s00000042:3"}


def test_parse_tree_hex_snapshot_id():
    """回归：snapshot_id 进入十六进制字母段（s0000000a/b）不能被截断。"""
    tree = '\n'.join([
        'window_id=1 pid=1 snapshot_id=s0000000b',
        '  - [7] Button "新建标签页" [actions=[invoke]]',
    ])
    sid, rows = P.parse_tree(tree)
    assert sid == "s0000000b"
    assert rows[0]["token"] == "s0000000b:7"


def test_find_elements_by_name_and_role():
    _, rows = P.parse_tree(TREE)
    assert [r["index"] for r in P.find_elements(rows, "新建")] == [3]
    assert [r["index"] for r in P.find_elements(rows, "edit")] == [9]
    assert P.find_elements(rows, "不存在") == []


# ---------------- dispatch 映射 ----------------


class FakeDriver:
    """记录调用；返回可定制的 ToolResult-like dict。"""

    def __init__(self, *, windows=None, tool_result=None):
        self.calls = []
        self.windows = windows or [
            {"pid": 2592, "window_id": 66792, "app": "msedge", "title": "Edge"}
        ]
        self.tool_result = tool_result if tool_result is not None else {"text": "ok"}

    async def call_tool(self, tool, arguments_json):
        args = json.loads(arguments_json)
        self.calls.append((tool, args))
        if tool == "list_windows":
            return {"structured_json": json.dumps({"_legacy_windows": self.windows})}
        return self.tool_result

    async def list_tools_json(self):
        return json.dumps({"tools": [{"name": "click"}]})


def test_dispatch_click_maps_and_adds_count():
    d = FakeDriver()
    asyncio.run(P.dispatch(d, "label", "sess", "double_click", {"pid": 1, "element_token": "s1:3"}))
    tool, args = d.calls[-1]
    assert tool == "click"
    assert args["count"] == 2
    assert args["session"] == "label"


def test_dispatch_right_click_maps_button():
    d = FakeDriver()
    asyncio.run(P.dispatch(d, "label", "sess", "right_click", {"pid": 1, "element_token": "s1:3"}))
    tool, args = d.calls[-1]
    assert tool == "click" and args["button"] == "right"


def test_dispatch_type_maps_to_type_text():
    d = FakeDriver()
    asyncio.run(P.dispatch(d, "label", "sess", "type", {"pid": 1, "text": "hi"}))
    assert d.calls[-1][0] == "type_text"


def test_dispatch_key_maps_to_press_key():
    d = FakeDriver()
    asyncio.run(P.dispatch(d, "label", "sess", "key", {"pid": 1, "key": "Enter"}))
    assert d.calls[-1][0] == "press_key"

def test_dispatch_hotkey_maps_to_press_key_chord():
    """0.87.0 移除 hotkey 工具：keys 数组须转成 press_key 的 key + modifiers。"""
    d = FakeDriver()
    asyncio.run(P.dispatch(d, "label", "sess", "hotkey", {"pid": 1, "keys": ["ctrl", "shift", "t"]}))
    tool, args = d.calls[-1]
    assert tool == "press_key"
    assert args["key"] == "t" and args["modifiers"] == ["ctrl", "shift"]


def test_high_level_menu_resolves_window_and_verifies():
    d = FakeDriver()
    out = asyncio.run(P.high_level_ext(d, "label", "sess", "menu", {"path": ["File", "Save"]}))
    assert d.calls[0][0] == "list_windows"
    assert d.calls[1][0] == "invoke_menu"
    assert d.calls[1][1]["path"] == ["File", "Save"]
    assert d.calls[1][1]["pid"] == 2592 and d.calls[1][1]["window_id"] == 66792
    assert d.calls[2][0] == "get_window_state"
    assert "已按菜单路径" in out


def test_high_level_launch_reports_new_window():
    class LaunchDriver(FakeDriver):
        async def call_tool(self, tool, arguments_json):
            res = await super().call_tool(tool, arguments_json)
            if tool == "launch_app":
                self.windows = self.windows + [
                    {"pid": 777, "window_id": 888, "app": "notepad", "title": "记事本"}
                ]
                return self.tool_result
            return res

    d = LaunchDriver()
    out = asyncio.run(P.high_level_ext(d, "label", "sess", "launch", {"name": "记事本"}))
    assert ("launch_app", {"name": "记事本", "session": "label"}) in d.calls
    assert "pid 777" in out and "window_id: 888" in out


def test_high_level_layout_requires_dimensions():
    d = FakeDriver()
    with pytest.raises(ValueError, match="layout 需要 params.width"):
        asyncio.run(P.high_level_ext(d, "label", "sess", "layout", {
            "x": 0, "y": 0, "pid": 2592, "window_id": 66792,
        }))


def test_dispatch_window_completion():
    d = FakeDriver()
    asyncio.run(P.dispatch(d, "label", "sess", "get_window_state", {"pid": 2592}))
    tool, args = d.calls[-1]
    assert tool == "get_window_state"
    assert args["window_id"] == 66792


def test_dispatch_ambiguous_window_raises():
    d = FakeDriver(windows=[
        {"pid": 2592, "window_id": 1, "app": "a", "title": "A"},
        {"pid": 2592, "window_id": 2, "app": "b", "title": "B"},
    ])
    with pytest.raises(P.AmbiguousWindow) as ei:
        asyncio.run(P.dispatch(d, "label", "sess", "get_window_state", {"pid": 2592}))
    assert "window_id: 1" in str(ei.value) and "window_id: 2" in str(ei.value)


def test_dispatch_observe_no_target_uses_desktop():
    d = FakeDriver()
    asyncio.run(P.dispatch(d, "label", "sess", "observe", {}))
    assert d.calls[-1][0] == "get_desktop_state"


def test_dispatch_observe_with_target_uses_window():
    d = FakeDriver()
    asyncio.run(P.dispatch(d, "label", "sess", "observe", {"pid": 2592, "window_id": 66792}))
    assert d.calls[-1][0] == "get_window_state"


def test_dispatch_screenshot_paths_unique(monkeypatch):
    d = FakeDriver(tool_result={"text": "ok"})
    monkeypatch.setattr(P.os.path, "exists", lambda p: True)
    a = asyncio.run(P.dispatch(d, "label", "s1", "get_window_state", {"pid": 1, "window_id": 2}))
    b = asyncio.run(P.dispatch(d, "label", "s1", "get_window_state", {"pid": 1, "window_id": 2}))
    assert a["screenshot_path"] != b["screenshot_path"]


# ---------------- 高层 act/find ----------------


def test_high_level_find():
    d = FakeDriver(tool_result={"text": TREE})
    out = asyncio.run(P.high_level(d, "label", "sess", "find", {
        "pid": 2592, "window_id": 66792, "query": "新建",
    }))
    assert "新建标签页" in out and "s00000042:3" in out


def test_high_level_act_clicks_matched_token():
    d = FakeDriver(tool_result={"text": TREE})
    out = asyncio.run(P.high_level(d, "label", "sess", "act", {
        "pid": 2592, "window_id": 66792, "target": "新建标签页", "action": "click",
    }))
    click_calls = [(t, a) for t, a in d.calls if t == "click"]
    assert click_calls and click_calls[-1][1]["element_token"] == "s00000042:3"
    assert "复验" in out


TREE_MULTI = "\n".join([
    "window_id=1 pid=1 snapshot_id=s00000099",
    '  - [3] Button "新建标签页" [actions=[invoke]]',
    '  - [5] Button "新建文件夹" [actions=[invoke]]',
])


def test_high_level_act_ambiguity_fail_closed():
    d = FakeDriver(tool_result={"text": TREE_MULTI})
    with pytest.raises(ValueError) as ei:
        asyncio.run(P.high_level(d, "label", "sess", "act", {
            "pid": 1, "window_id": 1, "target": "新建", "action": "click",
        }))
    assert "匹配到" in str(ei.value)


def test_high_level_act_pick_resolves_ambiguity():
    d = FakeDriver(tool_result={"text": TREE_MULTI})
    asyncio.run(P.high_level(d, "label", "sess", "act", {
        "pid": 1, "window_id": 1, "target": "新建", "action": "click", "pick": 0,
    }))
    assert any(t == "click" for t, _ in d.calls)


def test_high_level_no_query_raises():
    d = FakeDriver()
    with pytest.raises(ValueError):
        asyncio.run(P.high_level(d, "label", "sess", "find", {}))


# ---------------- 自动抢焦点（方案一）----------------


class SequenceDriver:
    """按调用顺序返回不同结果，并记录每次参数。"""

    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    async def call_tool(self, tool, arguments_json):
        args = json.loads(arguments_json)
        self.calls.append((tool, args))
        return self.results[min(len(self.calls) - 1, len(self.results) - 1)]


BG_UNAVAILABLE = {
    "text": "background_unavailable: target ignores posted input",
    "error_code": "background_unavailable",
    "is_error": True,
}
FOREGROUND_OK = {"text": "Sent via foreground", "is_error": False}


def test_call_input_no_auto_foreground_no_retry():
    d = SequenceDriver([BG_UNAVAILABLE, FOREGROUND_OK])
    out = asyncio.run(P._call_input(d, "click", {"pid": 1}, False))
    assert len(d.calls) == 1
    assert "delivery_mode" not in d.calls[0][1]
    assert out.get("is_error") is True


def test_call_input_auto_foreground_retries_once():
    d = SequenceDriver([BG_UNAVAILABLE, FOREGROUND_OK])
    out = asyncio.run(P._call_input(d, "click", {"pid": 1}, True))
    assert len(d.calls) == 2
    assert d.calls[0][1].get("delivery_mode") is None  # 首选仍 background
    assert d.calls[1][1]["delivery_mode"] == "foreground"
    assert out.get("is_error") is False
    assert "前台投递" in out["text"]


def test_call_input_no_retry_on_other_error():
    d = SequenceDriver([{"text": "other error", "error_code": "x", "is_error": True}])
    out = asyncio.run(P._call_input(d, "click", {"pid": 1}, True))
    assert len(d.calls) == 1  # 非 background_unavailable 不升级
    assert out.get("is_error") is True


def test_call_input_not_foreground_when_first_ok():
    d = SequenceDriver([FOREGROUND_OK])
    asyncio.run(P._call_input(d, "click", {"pid": 1}, True))
    assert len(d.calls) == 1


def test_dispatch_strips_auto_foreground_from_driver_args():
    d = FakeDriver()
    asyncio.run(P.dispatch(d, "label", "sess", "click", {
        "pid": 1, "element_token": "s1:3", "auto_foreground": True,
    }))
    tool, args = d.calls[-1]
    assert tool == "click"
    assert "auto_foreground" not in args  # 不传给驱动


def test_is_background_unavailable_detection():
    # 只认结构化 error_code/error + is_error=True；绝不扫描正文（get_guide 正文含该词）
    assert P._is_background_unavailable({"error_code": "background_unavailable", "is_error": True}) is True
    assert P._is_background_unavailable({"error": "background_unavailable", "is_error": True}) is True
    assert P._is_background_unavailable({"error_code": "background_unavailable"}) is False  # 无 is_error
    assert P._is_background_unavailable({"text": "got background_unavailable error", "is_error": True}) is False  # 正文不算
    assert P._is_background_unavailable({"error_code": "other", "is_error": True}) is False
    assert P._is_background_unavailable("not a dict") is False


def test_readonly_tool_never_upgrades_even_with_keyword_in_text():
    """回归：get_guide 正文含 background_unavailable 也不该被塞 delivery_mode。"""
    d = SequenceDriver([{"text": "guide mentions background_unavailable", "is_error": False}])
    out = asyncio.run(P._call_input(d, "get_guide", {"topic": "overview"}, True))
    assert len(d.calls) == 1
    assert "delivery_mode" not in d.calls[0]


def test_foreground_retry_failure_not_claimed_recovered():
    """回归：前台重试仍失败时不谎称已恢复。"""
    d = SequenceDriver([BG_UNAVAILABLE, {"text": "still failing", "error_code": "x", "is_error": True}])
    out = asyncio.run(P._call_input(d, "click", {"pid": 1}, True))
    assert len(d.calls) == 2
    assert "仍失败" in out["text"]
    assert "已恢复" not in out["text"]


# ---------------- AX 边界：增强错误信息（方案二 A）----------------


def test_high_level_not_found_lists_actionable_elements():
    d = FakeDriver(tool_result={"text": TREE})
    with pytest.raises(ValueError) as ei:
        asyncio.run(P.high_level(d, "label", "sess", "act", {
            "pid": 2592, "window_id": 66792, "target": "完全不存在的东西",
        }))
    msg = str(ei.value)
    assert "AX 无障碍树" in msg
    assert "新建标签页" in msg  # 列出了可操作元素
    assert "按坐标点击" in msg  # 引导自救


# ---------------- 默认允许抢焦点（用户拍板：不用弹窗问，默认升级）----------------


class DefaultDriver:
    """第一次 background_unavailable、第二次成功；记录所有调用参数。"""

    def __init__(self):
        self.calls = []
        self.n = 0

    async def call_tool(self, tool, arguments_json):
        args = json.loads(arguments_json)
        self.calls.append(args)
        self.n += 1
        if self.n == 1:
            return BG_UNAVAILABLE
        return FOREGROUND_OK


def test_dispatch_defaults_to_auto_foreground():
    """不传 auto_foreground 时默认升级（无弹窗，直接前台重试）。"""
    d = DefaultDriver()
    out = asyncio.run(P.dispatch(d, "label", "sess", "click", {
        "pid": 1, "element_token": "s1:3",
    }))
    assert len(d.calls) == 2
    assert d.calls[0].get("delivery_mode") is None
    assert d.calls[1]["delivery_mode"] == "foreground"
    assert "前台投递" in str(out.get("text", ""))


def test_dispatch_explicit_false_disables_upgrade():
    """显式 auto_foreground:false 才禁用升级。"""
    d = DefaultDriver()
    out = asyncio.run(P.dispatch(d, "label", "sess", "click", {
        "pid": 1, "element_token": "s1:3", "auto_foreground": False,
    }))
    assert len(d.calls) == 1
    assert "delivery_mode" not in d.calls[0]
    assert out.get("is_error") is True


def test_high_level_act_defaults_to_auto_foreground():
    """act 不传开关也默认升级。"""
    d = DefaultDriver()
    # high_level 内部先观察，观察返回的是 BG_UNAVAILABLE 会导致解析异常，
    # 这里用一个专门的 driver：观察正常、点击第一次失败第二次成功
    class ActDriver(DefaultDriver):
        async def call_tool(self, tool, arguments_json):
            args = json.loads(arguments_json)
            if tool == "get_window_state":
                return {"text": TREE}
            return await super().call_tool(tool, arguments_json)

    d = ActDriver()
    out = asyncio.run(P.high_level(d, "label", "sess", "act", {
        "pid": 2592, "window_id": 66792, "target": "新建标签页",
    }))
    clicks = [c for c in d.calls if "element_token" in c and "delivery_mode" in c]
    assert any(c["delivery_mode"] == "foreground" for c in clicks)


# ---------------- 截图转码（webp 默认）----------------


def _make_test_png(tmp_path):
    from PIL import Image

    p = str(tmp_path / "shot.png")
    Image.new("RGB", (640, 400), (120, 80, 200)).save(p, "PNG")
    return p


def test_convert_shot_to_webp_keeps_size_and_deletes_png(tmp_path):
    """强制 webp：尺寸不变、删原 PNG、路径后缀 .webp。"""
    from PIL import Image
    import os

    p = _make_test_png(tmp_path)
    out = P._convert_shot(p)
    assert out.endswith(".webp")
    assert os.path.exists(out) and not os.path.exists(p)
    with Image.open(out) as im:
        assert im.size == (640, 400)  # 尺寸不变（像素坐标才不会错位）
        assert im.format == "WEBP"


def test_convert_shot_missing_file_noop(tmp_path):
    assert P._convert_shot(str(tmp_path / "none.png")).endswith("none.png")


def test_dispatch_converts_to_webp(monkeypatch):
    """观察动作返回路径经转码；截图格式参数不再存在。"""
    d = FakeDriver(tool_result={"text": "ok"})
    called = []
    monkeypatch.setattr(P.os.path, "exists", lambda p: True)
    monkeypatch.setattr(P, "_convert_shot", lambda p: (called.append(p), p + ".webp")[1])
    out = asyncio.run(P.dispatch(d, "label", "s1", "get_window_state", {
        "pid": 1, "window_id": 2,
    }))
    assert len(called) == 1
    assert out["screenshot_path"].endswith(".webp")
    tool, args = d.calls[-1]
    assert "screenshot_format" not in args  # 参数已移除


def test_dispatch_observe_converts_to_webp(monkeypatch):
    d = FakeDriver(tool_result={"text": "ok"})
    called = []
    monkeypatch.setattr(P.os.path, "exists", lambda p: True)
    monkeypatch.setattr(P, "_convert_shot", lambda p: (called.append(p), p + ".webp")[1])
    asyncio.run(P.dispatch(d, "label", "s1", "observe", {}))
    assert len(called) == 1  # 桌面观察也转 webp



def test_attach_shot_removes_stale_png_line_from_text(monkeypatch):
    """驱动 text 里的 'screenshot written to ...png' 行应被清掉，只留 webp 附注。"""
    monkeypatch.setattr(P.os.path, "exists", lambda p: True)
    monkeypatch.setattr(P, "_convert_shot", lambda p: p + ".webp")
    data = {
        "text": "window info\nscreenshot written to \\\\?\\D:\\Temp\\shot.png",
        "screenshot_path": "",
    }
    out = P._attach_shot(data, "D:/Temp/shot.png")
    assert "screenshot written to" not in out["text"]
    assert "D:\\Temp\\shot.png" not in out["text"]
    assert out["screenshot_path"].endswith(".webp")


# ---------------- 复审修复的回归测试 ----------------


def test_parse_tree_no_ghost_from_explanatory_line():
    """回归：驱动说明行 '(row [1] is "s00000001:1")' 不能解析成幽灵元素。"""
    raw = "\n".join([
        "window_id=1 pid=1 snapshot_id=s0000000b",
        'element_token for row [N] = s0000000b:N (row [1] is "s0000000b:1")',
        '  - [0] Button "最小化" [actions=[invoke]]',
        '  - [1] Button "还原" [actions=[invoke]]',
    ])
    sid, rows = P.parse_tree(raw)
    assert sid == "s0000000b"
    assert len(rows) == 2
    assert all(r["role"] == "Button" for r in rows)
    assert not any(r["role"] == "is" for r in rows)


def test_act_pick_out_of_range_readable_error():
    """回归：按展示的树行号传 pick 不应 IndexError，应给可读错误。"""
    d = FakeDriver(tool_result={"text": TREE_MULTI})
    with pytest.raises(ValueError, match="pick 必须是"):
        asyncio.run(P.high_level(d, "l", "s", "act", {
            "pid": 1, "window_id": 1, "target": "新建", "pick": 3,
        }))


def test_high_level_listing_shows_pick_index():
    """回归：候选清单应打印 pick=0/1 供消歧。"""
    d = FakeDriver(tool_result={"text": TREE_MULTI})
    with pytest.raises(ValueError) as ei:
        asyncio.run(P.high_level(d, "l", "s", "act", {
            "pid": 1, "window_id": 1, "target": "新建",
        }))
    assert "pick=0" in str(ei.value) and "pick=1" in str(ei.value)


def test_resolve_window_ambiguity_uses_app_name():
    """回归：多窗口歧义清单应显示 app_name，不是 '?'。"""
    d = FakeDriver(windows=[
        {"pid": 1, "window_id": 10, "app_name": "msedge.exe", "title": "A"},
        {"pid": 1, "window_id": 20, "app_name": "msedge.exe", "title": "B"},
    ])
    with pytest.raises(P.AmbiguousWindow) as ei:
        asyncio.run(P._resolve_window(d, "l", {"pid": 1}))
    assert "msedge.exe" in str(ei.value) and "?" not in str(ei.value)


def test_resolve_window_prefers_windows_with_app_name():
    """回归：真实 list_windows 同时含 windows(有 app_name) 与 _legacy_windows(无)，
    须优先用 windows，否则歧义清单应用名恒为 '?'。"""
    class D:
        async def call_tool(self, tool, arguments_json):
            return {"structured_json": json.dumps({
                "windows": [
                    {"pid": 1, "window_id": 10, "app_name": "msedge.exe", "title": "A"},
                    {"pid": 1, "window_id": 20, "app_name": "msedge.exe", "title": "B"},
                ],
                "_legacy_windows": [
                    {"pid": 1, "window_id": 10, "title": "A"},
                    {"pid": 1, "window_id": 20, "title": "B"},
                ],
            })}

    with pytest.raises(P.AmbiguousWindow) as ei:
        asyncio.run(P._resolve_window(D(), "l", {"pid": 1}))
    assert "msedge.exe" in str(ei.value) and "?" not in str(ei.value)


# ---------------- 0.87.0 工具面适配与复审回归 ----------------


def test_menu_auto_foreground_on_background_unavailable():
    """invoke_menu 报 background_unavailable 时须自动升级 foreground 重发。"""
    class MenuDriver(FakeDriver):
        def __init__(self):
            super().__init__()
            self.menu_calls = []

        async def call_tool(self, tool, arguments_json):
            args = json.loads(arguments_json)
            if tool == "invoke_menu":
                self.menu_calls.append(args)
                if len(self.menu_calls) == 1:
                    return {
                        "is_error": True,
                        "error_code": "background_unavailable",
                        "text": "menu item requires opening a menu",
                    }
                return {"text": "menu invoked"}
            return await super().call_tool(tool, arguments_json)

    d = MenuDriver()
    out = asyncio.run(P.high_level_ext(d, "label", "sess", "menu", {"path": ["File", "Save"]}))
    assert len(d.menu_calls) == 2
    assert d.menu_calls[0].get("delivery_mode") is None
    assert d.menu_calls[1]["delivery_mode"] == "foreground"
    assert "已自动升级为前台投递" in out


def test_obs_rejects_0_87_removed_params():
    """0.87.0 已移除的观察参数须显式报错，不静默丢弃也不直透驱动。"""
    for key in ("capture_mode", "max_dimension"):
        with pytest.raises(ValueError, match=key):
            asyncio.run(P.dispatch(FakeDriver(), "label", "sess", "get_window_state", {
                "pid": 1, "window_id": 2, key: "old",
            }))


def test_obs_png_path_keeps_capture_id_and_converts_to_webp():
    """默认 PNG 观察路径：转 webp、删原 PNG、保留 capture_id 坐标绑定。"""
    from PIL import Image

    class ShotDriver(FakeDriver):
        def __init__(self):
            super().__init__()
            self.shot_path = None

        async def call_tool(self, tool, arguments_json):
            args = json.loads(arguments_json)
            res = await super().call_tool(tool, arguments_json)
            if tool == "get_window_state":
                path = args["screenshot_out_file"]
                self.shot_path = path
                Image.new("RGB", (2, 2), "blue").save(path, "PNG")
                return {"text": f"tree\ncapture_id=cap123\nscreenshot written to {path}"}
            return res

    d = ShotDriver()
    data = asyncio.run(P.dispatch(d, "label", "sess", "get_window_state", {"pid": 1, "window_id": 2}))
    assert data["screenshot_path"].endswith(".webp")
    assert P.os.path.exists(data["screenshot_path"])
    assert not P.os.path.exists(d.shot_path)
    text = P.render(data)
    assert "capture_id=cap123" in text
    assert "screenshot written to" not in data["text"]
    assert ".png" not in data["text"]


def test_obs_jpeg_escape_hatch_skips_webp_and_capture_id(tmp_path, monkeypatch):
    """显式 JPEG 逃逸口：透传参数、跳过转码，驱动不铸 capture_id。"""
    def forbid_convert(_path):
        raise AssertionError("JPEG 逃逸口不应触发 webp 转码")

    monkeypatch.setattr(P, "_convert_shot", forbid_convert)

    class JpegDriver(FakeDriver):
        async def call_tool(self, tool, arguments_json):
            args = json.loads(arguments_json)
            res = await super().call_tool(tool, arguments_json)
            if tool == "get_window_state":
                Path(args["screenshot_out_file"]).write_bytes(b"jpeg-bytes")
                return {"text": f"tree\nscreenshot written to {args['screenshot_out_file']}"}
            return res

    d = JpegDriver()
    data = asyncio.run(P.dispatch(d, "label", "sess", "get_window_state", {
        "pid": 1, "window_id": 2, "screenshot_format": "jpeg", "screenshot_quality": 70,
    }))
    tool, args = d.calls[-1]
    assert tool == "get_window_state"
    assert args["screenshot_format"] == "jpeg" and args["screenshot_quality"] == 70
    assert data["screenshot_path"].endswith(".jpg")
    assert "capture_id" not in P.render(data)


def test_hotkey_validation_and_alias_normalization():
    """hotkey 冲突/空键/纯修饰键显式报错；别名归一、修饰键去重且不泄漏 keys。"""
    d = FakeDriver()
    with pytest.raises(ValueError, match="不能同时传"):
        asyncio.run(P.dispatch(d, "label", "sess", "hotkey", {
            "pid": 1, "keys": ["ctrl", "t"], "modifiers": ["alt"],
        }))
    with pytest.raises(ValueError, match="不能只传修饰键"):
        asyncio.run(P.dispatch(d, "label", "sess", "hotkey", {"pid": 1, "keys": ["ctrl", "shift"]}))
    with pytest.raises(ValueError, match="非空字符串数组"):
        asyncio.run(P.dispatch(d, "label", "sess", "hotkey", {"pid": 1, "keys": []}))
    asyncio.run(P.dispatch(d, "label", "sess", "hotkey", {
        "pid": 1, "keys": ["Control", "CMD", "control", "T"],
    }))
    tool, args = d.calls[-1]
    assert tool == "press_key"
    assert args["key"] == "t" and args["modifiers"] == ["ctrl", "win"]
    assert "keys" not in args


def test_runtime_invalidate_identity_guard_and_close(monkeypatch):
    """身份校验：旧 driver 失效不误关新实例；close 关闭全部实例。"""
    from types import SimpleNamespace

    rt = P._DriverRuntime()

    class D:
        def __init__(self):
            self.shutdown_calls = 0

        async def shutdown(self):
            self.shutdown_calls += 1

    old, new, other = D(), D(), D()
    rt._drivers["s1"] = new
    rt._drivers["s2"] = other
    asyncio.run(rt.invalidate("s1", old))
    assert rt._drivers["s1"] is new and new.shutdown_calls == 0
    asyncio.run(rt.close())
    assert not rt._drivers and not rt._started
    assert new.shutdown_calls == 1 and other.shutdown_calls == 1

    # _handler 路由与失效策略：驱动异常带实例身份 invalidate，输入校验错误不 invalidate
    inv = []

    class CrashingDriver(FakeDriver):
        async def call_tool(self, tool, arguments_json):
            if tool == "invoke_menu":
                raise RuntimeError("driver crashed")
            return await super().call_tool(tool, arguments_json)

    crash = CrashingDriver()
    monkeypatch.setattr(P._RUNTIME, "acquire", lambda sid: asyncio.sleep(0, result=(crash, "label")))
    async def fake_invalidate(sid, driver=None):
        inv.append((sid, driver))
    monkeypatch.setattr(P._RUNTIME, "invalidate", fake_invalidate)
    ctx = SimpleNamespace(session_id="sess")
    res = asyncio.run(P._handler(ctx, {"action": "menu", "params": {"path": ["File"]}}))
    assert res.is_error and "RuntimeError" in str(res)
    assert inv == [("sess", crash)]
    res2 = asyncio.run(P._handler(ctx, {"action": "layout", "params": {"x": 0}}))
    assert res2.is_error and "layout 需要" in str(res2)
    assert len(inv) == 1
    res3 = asyncio.run(P._handler(SimpleNamespace(session_id=""), {"action": "list_windows"}))
    assert res3.is_error and "session_id" in str(res3)
