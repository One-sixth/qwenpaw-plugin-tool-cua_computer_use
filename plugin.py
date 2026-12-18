# -*- coding: utf-8 -*-
"""Cua Computer Use 插件入口（QwenPaw 新 SDK）。

通过开源 Cua Driver 原生运行时实现桌面自动化。设计要点：

* driver 进程内常驻单例（不再每次 create/shutdown），snapshot / element_token
  才能跨工具调用存活；每个 QwenPaw 会话对应驱动里的一个具名 session，
  会话之间 token 互不干扰。
* 低层动作（observe / click / type ...）原样映射到驱动工具，作逃逸口。
* 高层动作 find / act 把「观察 → 语义定位 → 执行 → 复验」包成一次调用，
  agent 不必手搓 element_token。
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from qwenpaw.plugins.sdk import (
    PluginContext,
    PromptSpec,
    ToolContext,
    ToolResult,
    ToolSpec,
)

logger = logging.getLogger("qwenpaw.plugins.cua_computer_use")

_PLUGIN_DIR = Path(os.path.dirname(os.path.abspath(__file__)))
_TOOL_NAME = "cua_computer_use"
_SESSION_PREFIX = "cua-"  # 驱动里的具名 session = 前缀 + 会话 id

_PROMPT_SECTION = """## 电脑操作（cua_computer_use）

用此工具操作原生桌面应用；网页任务用浏览器工具。工具签名是 `cua_computer_use(action, params)`：`action` 是动作名字符串，`params` 是对象。
本工具按会话隔离：同会话内观察拿到的 element_token 可跨调用使用，不同会话互不可见；每次观察会给新 snapshot_id，旧 token 会显式公告失效。

**推荐高层动作（不用手搓 token）：**

- `find`：`cua_computer_use("find", {query:"新建标签页", pid:..., window_id:...})` —— 只查找、返回匹配元素及 token，不执行。`query` 是元素名称/角色关键词（大小写不敏感、子串匹配）。
- `act`：`cua_computer_use("act", {action:"click", target:"新建标签页", pid:..., window_id:...})` —— **注意外层 action 固定写 "act"**，`params.action` 才是要执行的子动作（click/set_value/type 等，省略默认 click），`params.target` 是元素名称/角色关键词。内部自动刷新观察→定位→执行→复验，返回三段式结果。匹配多个元素时返回候选清单并报错，用 `pick`（候选序号，从 0 开始）消歧。set_value/type 用 `value` 传值。
- `find`/`act` 在同 pid 有多个窗口时必须带 `window_id`（先 list_windows 拿），否则报错让你指定。

**低层动作（逃逸口，需自己观察并传 element_token）：**

- 只读：`list_apps`、`list_windows`（都无需参数）、`observe`（不带 pid/window_id＝整屏截图；带则按窗口）、`get_window_state`（带 pid+window_id＝UI树+截图）、`get_accessibility_tree`（仅树）、`list_tools`、`get_guide`
- 输入：`click`、`double_click`、`right_click`、`drag`、`type`、`key`、`hotkey`、`scroll`、`set_value`、`clipboard_read`、`clipboard_write`
- 未封装的驱动工具可直接把工具名作为 action 传入（如 `get_guide` 需 params={"topic":"overview"}，`zoom` 需 window_id）。get_guide 手册用的是驱动原始工具名，可能与这里的 action 名不同。

**低层参数要点**：观察/点击用 `pid` + `window_id` + `element_token`（token 形如 "s0000000b:3"，来自上一次 get_window_state 的行号，不是纯数字）；树太大被 PARTIAL TREE 截断时用 `max_elements`/`max_depth`/`query` 收窄。`key` 需 `key` 字符串、`hotkey` 需 `keys` 数组、`set_value` 需 `value`。`clipboard_write` 用 `text` 传写入内容；`clipboard_read` 传 `include_text:true` 才返回文本（这两者都不需要 pid）。截图**一律转 webp**（同尺寸体积通常显著小于 PNG、取决于图像内容，避免 PNG 过大；返回 `[截图] <path>.webp`），不提供格式选择；`max_image_dimension` 可缩小长边（注意：缩放会使像素点击坐标需按比例换算）。

**前台投递（默认允许抢焦点）**：输入动作一律先后台投递、不抢焦点；仅当驱动明确报 `background_unavailable`（后台输入被 Chrome/GTK/LibreOffice 等丢弃）时，**默认自动**用 `foreground` 重发一次（短暂抢焦点、发完自动恢复原焦点），并在结果里标注。无需询问用户——不传 `auto_foreground` 就是允许升级；只有显式传 `auto_foreground:false` 才禁用升级、直接报错把失败交回调用方。

**AX 边界**：find/act 匹配无障碍树里的元素名，树只暴露应用主动提供的结构、不等于屏幕所见；找不到时报错会列出可操作元素，可换关键词或用低层看截图按坐标点。

**实用技巧（实测）**：
- **控制返回长度**：完整 UI 树约 2 万字符、会被裁到 12000；用 `query:"关键词"` 能压到几百字符（省 97%），`max_elements:8` 也够定位单个元素。优先用高层 find/act——它们内部读完整树、只回匹配结果，天然不占上下文。
- **token 短命**：每次观察都会生成新 snapshot_id、旧 token 会显式公告 `Invalidated snapshots ... stale`。低层动作要在同一轮观察→点击；隔了别的调用就重新观察拿新 token。高层 act 每次自动刷新，无此问题。
- **低层 click 无复验**：只回 `Sent, effect not verified`，要再 `get_window_state` 确认；高层 act 自带复验三段式，更省心。
- **像素点击**：低层 click 可传 `x`/`y` + 窗口 `pid`/`window_id`（配 `capture_id` 更准），用窗口内坐标、不是屏幕绝对坐标；实测窗口内点击能后台投递、不抢焦点，desktop 裸坐标点任务栏未必生效。AX 树里没有的目标用这招。
- **填参数出错时**：报错会带「Next: ...」告诉你缺什么/怎么改（如补 window_id、调 max_elements），照着改即可，别盲目重试。
- **get_guide**：`params={"topic":"overview"|"drag"|"browser"|"permissions"|"batching"|"menus"}`，手册很长（6k~12k 字符），只在需要细节时查。
- **list_tools 已瘦身**为工具名清单（原始驱动工具定义约 235KB，不会吐给你）。
- **逃逸口工具**：`invoke_menu`（按菜单路径点，如 path=["Window","Arrange","Left"]，后台可用）、`run_steps`（多动作一次跑完+observe）、`verify_state`、`zoom` 可直接当 action 传，参数查 `get_guide`。

**原则**：AX 优先，按元素语义动作；键盘兜底，坐标最后手段。动作"已受理≠已生效"，靠再观察确认；报错先观察再决定，不盲目重试同一输入。敏感界面（密码/验证码/系统弹窗）请用户自行处理。"""


# --------------------------------------------------------------------------
# 驱动 runtime 管理：每会话一个独立 driver 实例（token 隔离的真实边界）
#
# 实测：cua_driver 的具名 session 并不隔离 element_token（另一 session 能
# 用本 session 的 token 点击成功）；真正的隔离边界是 driver 实例——不同
# 实例的 snapshot/token 互不可见。故按 session_id 缓存独立实例。
# --------------------------------------------------------------------------


class _DriverRuntime:
    """按会话缓存 CuaDriver 实例：懒创建、可重建、可整体关闭。"""

    def __init__(self) -> None:
        # session_id -> driver 实例
        self._drivers: dict[str, Any] = {}
        self._started: set[str] = set()
        self._lock = __import__("asyncio").Lock()  # 防止并发 acquire 重复建实例

    @staticmethod
    def session_label(session_id: str) -> str:
        # 会话 id 可能很长/含特殊字符，驱动 session 标签取的短且安全。
        import hashlib

        digest = hashlib.sha1(session_id.encode("utf-8")).hexdigest()[:16]
        return f"{_SESSION_PREFIX}{digest}"

    async def acquire(self, session_id: str) -> tuple[Any, str]:
        """返回该会话专属的 (driver, session_label)，确保就绪。"""
        from cua_driver import CuaDriver, StartSessionInput

        label = self.session_label(session_id)
        async with self._lock:
            driver = self._drivers.get(session_id)
            if driver is None:
                # 每会话独立实例：token / snapshot 与其他会话物理隔离。
                driver = CuaDriver.create()
                self._drivers[session_id] = driver
            if label not in self._started:
                await driver.start_session(
                    StartSessionInput(
                        session=label,
                        capture_scope=None,
                        cursor_theme=None,
                        cursor_motion=None,
                        cursor_badge=None,
                    )
                )
                self._started.add(label)
            return driver, label

    async def invalidate(self, session_id: str) -> None:
        """该会话驱动报错后丢弃实例（snapshot/token 一起失效），下次重建。

        优雅停止实例再丢弃，避免原生 driver 资源泄漏。
        """
        driver = self._drivers.pop(session_id, None)
        self._started.discard(self.session_label(session_id))
        if driver is not None:
            try:
                await driver.shutdown()
            except Exception:  # noqa: BLE001
                logger.exception("失效会话 %s 的 cua-driver 关闭失败", session_id)

    def close_session(self, session_id: str) -> Any:
        """取出并移除某会话的 driver，供调用方 shutdown。"""
        return self._drivers.pop(session_id, None)

    async def close(self) -> None:
        for sid in list(self._drivers):
            driver = self.close_session(sid)
            if driver is not None:
                try:
                    await driver.shutdown()
                except Exception:  # noqa: BLE001
                    logger.exception("关闭会话 %s 的 cua-driver 失败", sid)
        self._drivers.clear()
        self._started.clear()


_RUNTIME = _DriverRuntime()


# --------------------------------------------------------------------------
# 渲染：把驱动 ToolResult 转成可读纯文本
# --------------------------------------------------------------------------

_MAX_TEXT_CHARS = 12000


def _asdict(obj: Any) -> Any:
    """把 SDK / 驱动对象转成可 JSON 序列化的普通数据。"""
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    if isinstance(obj, bytes):
        import base64

        return base64.b64encode(obj).decode("ascii")
    if isinstance(obj, (list, tuple)):
        return [_asdict(x) for x in obj]
    if isinstance(obj, dict):
        return {str(k): _asdict(v) for k, v in obj.items()}
    if hasattr(obj, "__dict__"):
        return {
            k: _asdict(v)
            for k, v in vars(obj).items()
            if not k.startswith("_")
        }
    attrs = [a for a in dir(obj) if not a.startswith("_")]
    data: dict[str, Any] = {}
    for a in attrs:
        try:
            v = getattr(obj, a)
        except Exception:  # noqa: BLE001
            continue
        if not callable(v):
            data[a] = _asdict(v)
    return data if data else str(obj)


def _clip(text: str) -> str:
    return (
        text[:_MAX_TEXT_CHARS] + "\n... [内容已截断]"
        if len(text) > _MAX_TEXT_CHARS
        else text
    )


def render(data: Any) -> str:
    """渲染驱动结果：顶层 text 原样 + 结构化字段里的真实文本 + 截图路径。

    驱动把 clipboard_read 等内容放在 structured_json.text，顶层 text 只是摘要句，
    所以这里要显式透出结构化文本，否则内容读不到。
    """
    if not isinstance(data, dict):
        return _clip(str(data))

    parts: list[str] = []
    top = str(data.get("text", "")).strip()
    if top and top != "(无输出)":
        parts.append(_clip(top))

    # 结构化文本：clipboard_read 等动作的真正载荷在这里。
    structured = data.get("structured_json") or data.get("structuredJson")
    if isinstance(structured, str):
        try:
            structured = json.loads(structured)
        except json.JSONDecodeError:
            structured = None
    if isinstance(structured, dict):
        stext = structured.get("text")
        if isinstance(stext, str) and stext and stext != top:
            parts.append(_clip(stext))

    sp = data.get("screenshot_path")
    if sp:
        parts.append(f"[截图] {sp}")
    return "\n".join(parts) if parts else "(无输出)"


# --------------------------------------------------------------------------
# 低层 dispatch：动作 → 驱动工具
# --------------------------------------------------------------------------

_OBSERVE_ACTIONS = (
    "observe",
    "get_app_state",
    "get_desktop_state",
    "get_window_state",
    "get_accessibility_tree",
)
_OBS_KEYS = (
    "pid", "window_id", "session", "query", "capture_mode", "display_only",
    "include_accessibility_tree", "include_screenshot", "max_depth",
    "max_elements", "max_dimension", "max_image_dimension",
)
_INPUT_TOOLS = {
    "click": "click", "double_click": "click", "right_click": "click",
    "drag": "drag", "type": "type_text", "type_text": "type_text",
    "key": "press_key", "press_key": "press_key", "hotkey": "hotkey",
    "scroll": "scroll", "set_value": "set_value",
    "list_apps": "list_apps", "list_windows": "list_windows",
    "clipboard_read": "clipboard_read", "clipboard_write": "clipboard_write",
}


def _next_shot_path(session_id: str) -> str:
    """截图带会话短标 + 自增序号，避免并行/跨调用覆盖。"""
    import itertools

    if not hasattr(_next_shot_path, "_counter"):
        _next_shot_path._counter = itertools.count(1)  # type: ignore[attr-defined]
    n = next(_next_shot_path._counter)  # type: ignore[attr-defined]
    short = _DriverRuntime.session_label(session_id).replace(_SESSION_PREFIX, "")
    return os.path.join(tempfile.gettempdir(), f"cua_cu_{short}_{n}.png")


def _convert_shot(png_path: str) -> str:
    """把驱动写出的 PNG 强制转成 webp（只改编码、不改尺寸，像素坐标不变）。

    驱动原生只写 PNG；插件一律转 webp（同尺寸体积通常显著更小，取决于图像内容），
    不提供格式选择。仅当 Pillow 不可用/转码失败时软降级保留 PNG，
    避免截图功能整体失效。
    """
    if not os.path.exists(png_path):
        return png_path
    try:
        from PIL import Image

        out = os.path.splitext(png_path)[0] + ".webp"
        with Image.open(png_path) as im:
            im.convert("RGB").save(out, "WEBP", quality=85)
        if os.path.exists(out):
            os.remove(png_path)
            return out
    except Exception as exc:  # noqa: BLE001
        logger.warning("截图转 webp 失败，保留 PNG: %s", exc)
    return png_path


# 驱动在 text 末尾自带 "screenshot written to ...png" 行；转 webp 后该 png
# 已删除，留着会与我们的 [截图] xxx.webp 附注矛盾，故去掉。
_SHOT_LINE_RE = re.compile(r"^.*screenshot written to .*\.png\s*$", re.MULTILINE | re.IGNORECASE)


def _attach_shot(data: dict[str, Any], png_path: str) -> dict[str, Any]:
    """转 webp → 设置 screenshot_path → 清掉 text 里过时的 png 路径行。"""
    if not isinstance(data, dict) or not os.path.exists(png_path):
        return data
    final = _convert_shot(png_path)
    data["screenshot_path"] = final
    if "text" in data and isinstance(data["text"], str):
        data["text"] = _SHOT_LINE_RE.sub("", data["text"]).rstrip()
    return data


async def _call(driver: Any, tool: str, args: dict[str, Any]) -> Any:
    return _asdict(await driver.call_tool(tool, json.dumps(args, ensure_ascii=False)))


def _is_background_unavailable(data: Any) -> bool:
    """识别驱动的结构化 background_unavailable 拒绝（后台投递被应用丢弃）。

    只认结构化 error_code/error 字段且必须 is_error=True——绝不扫描 text 正文：
    get_guide 等只读手册正文里就含 "background_unavailable" 字样，误判会给
    不接受 delivery_mode 的只读工具重发非法参数。
    """
    if not isinstance(data, dict) or not data.get("is_error"):
        return False
    code = str(data.get("error_code") or data.get("error") or "")
    return "background_unavailable" in code.lower()


# 只有真正的输入工具才接受 delivery_mode；只读/逃逸口工具永不升级。
_FOREGROUND_CAPABLE = {
    "click", "double_click", "right_click", "drag", "type", "type_text",
    "key", "press_key", "hotkey", "scroll", "set_value",
}


async def _call_input(
    driver: Any, tool: str, args: dict[str, Any], auto_foreground: bool
) -> Any:
    """输入动作的统一调用：默认后台投递；仅当 auto_foreground 开启且
    驱动明确报 background_unavailable 时，用 foreground 重发一次。

    foreground = 短暂抢焦点 + SendInput，发完驱动自动恢复原焦点；不做
    预判式抢焦点（那是官方明确禁止的 bug）。其他错误一律不升级。
    """
    data = await _call(driver, tool, args)
    if (
        not auto_foreground
        or tool not in _FOREGROUND_CAPABLE
        or not _is_background_unavailable(data)
    ):
        return data
    retry = dict(args)
    retry["delivery_mode"] = "foreground"
    retried = await _call(driver, tool, retry)
    if isinstance(retried, dict):
        if retried.get("is_error"):
            note = "[已尝试自动升级为前台投递，但前台重试仍失败]"
        else:
            note = "[已自动升级为前台投递：后台被应用丢弃，短暂抢焦点后已恢复]"
        retried["text"] = (str(retried.get("text", "")) + "\n" + note).strip()
    return retried


async def _resolve_window(driver: Any, label: str, p: dict[str, Any]) -> tuple[int, int]:
    """补全 pid/window_id；多窗口歧义时返回候选清单（由调用方转成文本）。"""
    pid, window_id = p.get("pid"), p.get("window_id")
    if pid and window_id:
        return pid, window_id
    listing = await _call(driver, "list_windows", {"session": label})
    raw = listing.get("structured_json") or listing.get("structuredJson")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            raw = None
    windows: list[dict[str, Any]] = []
    if isinstance(raw, dict):
        # 优先用 windows（含 app_name），_legacy_windows 无 app 字段会让歧义
        # 清单里应用名恒为 '?'。
        windows = raw.get("windows") or raw.get("_legacy_windows") or []
    # 过滤出同时有 pid/window_id 的候选项
    cand = [
        w for w in windows
        if w.get("pid") and w.get("window_id")
        and (not pid or w.get("pid") == pid)
        and (not window_id or w.get("window_id") == window_id)
    ]
    if not cand:
        raise ValueError("找不到匹配的窗口，请先用 list_windows 查看候选")
    if len(cand) > 1:
        # 用特殊返回让上层列出候选而不是瞎选
        lines = ["检测到多个匹配窗口，请明确指定 pid + window_id："]
        for w in cand[:20]:
            lines.append(
                f"- {w.get('app_name') or w.get('app') or '?'} (pid {w.get('pid')}) "
                f"\"{w.get('title','?')}\" [window_id: {w.get('window_id')}]"
            )
        raise AmbiguousWindow("\n".join(lines))
    return cand[0]["pid"], cand[0]["window_id"]


class AmbiguousWindow(Exception):
    """窗口歧义：消息里已列出候选，直接回给 agent。"""


async def dispatch(
    driver: Any, label: str, session_id: str, action: str, p: dict[str, Any]
) -> Any:
    args = dict(p)
    args["session"] = label

    if action == "list_tools":
        return _slim_tools(await driver.list_tools_json())

    if action in _OBSERVE_ACTIONS:
        by_window = action not in ("observe", "get_desktop_state", "get_app_state")
        if action == "observe" and (p.get("pid") or p.get("window_id")):
            by_window = True
        if by_window:
            pid, window_id = await _resolve_window(driver, label, p)
            obs = {
                k: v for k, v in args.items()
                if k in _OBS_KEYS and k != "session"
            }
            obs["session"] = label
            obs["pid"], obs["window_id"] = pid, window_id
            obs.setdefault("max_elements", 400)
            if action == "get_accessibility_tree":
                obs["include_screenshot"] = False
            path = _next_shot_path(session_id)
            if obs.get("include_screenshot", True):
                obs["screenshot_out_file"] = path
            data = await _call(driver, "get_window_state", obs)
            return _attach_shot(data, path)
        # 整屏桌面观察
        obs = {
            k: v for k, v in args.items()
            if k in ("session", "max_image_dimension", "screenshot_out_file")
        }
        obs["session"] = label
        path = obs.get("screenshot_out_file") or _next_shot_path(session_id)
        obs["screenshot_out_file"] = path
        data = await _call(driver, "get_desktop_state", obs)
        return _attach_shot(data, path)

    if action == "double_click":
        args["count"] = 2
    elif action == "right_click":
        args["button"] = "right"
    tool = _INPUT_TOOLS.get(action, action)
    # auto_foreground 是插件级意图，不传给驱动；由 _call_input 决定是否升级
    auto_foreground = bool(args.pop("auto_foreground", True))
    return await _call_input(driver, tool, args, auto_foreground)


def _slim_tools(raw: Any) -> str:
    """list_tools 只列工具名，不吐内部授权策略大 JSON。"""
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return str(raw)[:_MAX_TEXT_CHARS]
    else:
        data = raw
    names: list[str] = []
    if isinstance(data, dict):
        tools = data.get("tools") or data.get("tools_info") or []
        for t in tools:
            name = t.get("name") if isinstance(t, dict) else str(t)
            if name:
                names.append(str(name))
    if not names and isinstance(data, list):
        names = [str(t.get("name", t)) if isinstance(t, dict) else str(t) for t in data]
    return "可用驱动工具：\n" + "\n".join(f"- {n}" for n in sorted(set(names)))


# --------------------------------------------------------------------------
# 高层动作：find / act —— 语义定位，自动 token 生命周期
# --------------------------------------------------------------------------

# 元素行形如 "          - [3] Button \"名字\" [actions=...]"——必须锚定行首
# 空白 + "- " + [N]，否则驱动说明行 "(row [1] is \"s00000001:1\")" 会被
# 误解析成 role=is 的幽灵元素，导致按名称定位时静默点错控件。
_ROW_RE = re.compile(r"^\s*-\s*\[(\d+)\]\s+(\w+)\s+\"([^\"]*)\"")
# snapshot_id 是十六进制递增（s00000007 → s0000000a → s0000000b），
# 只匹配 \d+ 会在进入字母段后把 id 截断，导致 element_token 无效。
_SNAPSHOT_RE = re.compile(r"snapshot_id=(s[0-9a-fA-F]+)")


def parse_tree(text: str) -> tuple[str, list[dict[str, Any]]]:
    """从 get_window_state 的文本里解析 snapshot_id 与元素行。"""
    m = _SNAPSHOT_RE.search(text)
    sid = m.group(1) if m else ""
    rows: list[dict[str, Any]] = []
    for line in text.splitlines():
        rm = _ROW_RE.search(line)
        if not rm:
            continue
        rows.append({
            "index": int(rm.group(1)),
            "role": rm.group(2),
            "name": rm.group(3),
            "token": f"{sid}:{rm.group(1)}" if sid else "",
        })
    return sid, rows


def find_elements(rows: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    """按名称/角色关键词匹配元素（大小写不敏感，子串匹配）。"""
    q = query.lower()
    return [
        r for r in rows
        if q in r["name"].lower() or q in r["role"].lower()
    ]


async def _observe_for_session(
    driver: Any, label: str, session_id: str, p: dict[str, Any]
) -> dict[str, Any]:
    return await dispatch(driver, label, session_id, "get_window_state", p)


async def high_level(
    driver: Any, label: str, session_id: str, action: str, p: dict[str, Any]
) -> str:
    """find / act 的实现：内部观察 → 语义定位 →（act 才）执行 → 复验。"""
    query = p.get("query") or p.get("target") or ""
    if not query:
        raise ValueError(f"{action} 需要 query（find）或 target（act）关键词")
    obs_p = {k: p[k] for k in ("pid", "window_id") if k in p}
    obs_p["include_screenshot"] = False
    obs_p["max_elements"] = p.get("max_elements", 500)
    obs = await _observe_for_session(driver, label, session_id, obs_p)
    text = str(obs.get("text", ""))
    sid, rows = parse_tree(text)
    matches = find_elements(rows, query)
    if not matches:
        # 增强错误信息（方案 A）：列出可操作的相近元素，引导自救，不猜坐标
        actionable = [
            r for r in rows
            if r["role"] in ("Button", "Edit", "TabItem", "CheckBox", "Hyperlink", "MenuItem", "ComboBox")
            and r["name"]
        ][:30]
        preview = "\n".join(
            f"[{r['index']}] {r['role']} \"{r['name']}\"" for r in actionable
        ) or "(树里没有可操作元素)"
        raise ValueError(
            f"没找到匹配「{query}」的元素。AX 无障碍树只暴露应用主动提供的界面结构，"
            "不等于屏幕所见；浏览器里活动标签外的元素、被折叠的按钮都不在树里。\n"
            f"当前窗口的可操作元素（前 30）：\n{preview}\n"
            "建议：用 find 换更短/更精确的关键词（如「标签」「地址」），"
            "或改用低层 get_window_state 看截图后按坐标点击。"
        )
    # 候选清单明确打印 pick 序号（0 起）；树行号 [N] 只是定位参考，不能当 pick 传。
    listing = "\n".join(
        f"- pick={i} [树行 {r['index']}] {r['role']} \"{r['name']}\" token={r['token']}"
        for i, r in enumerate(matches[:20])
    )
    if action == "find":
        return f"匹配「{query}」的元素（snapshot={sid}）：\n{listing}"

    # act：多个匹配 → 要求消歧（fail-closed）
    if len(matches) > 1 and p.get("pick") is None:
        raise ValueError(
            f"「{query}」匹配到 {len(matches)} 个元素，请指定 pick（上面 pick= 后的候选序号，从 0 开始）或换更精确的关键词：\n{listing}"
        )
    pick = p.get("pick")
    if pick is not None:
        if not isinstance(pick, int) or isinstance(pick, bool) or not (0 <= pick < len(matches)):
            raise ValueError(f"pick 必须是 0~{len(matches) - 1} 的整数，收到 {pick!r}")
    target = matches[pick] if pick is not None else matches[0]
    sub_action = p.get("action", "click")
    click_args = {
        "pid": p.get("pid"), "window_id": p.get("window_id"),
        "element_token": target["token"], "session": label,
    }
    if sub_action in ("set_value", "type", "type_text") and "value" in p:
        click_args["value" if sub_action == "set_value" else "text"] = p["value"]
    tool = _INPUT_TOOLS.get(sub_action, sub_action)
    result = await _call_input(driver, tool, click_args, bool(p.get("auto_foreground", True)))
    rendered = render(result)
    # 复验：重新观察一次（只取树）
    verify = await _observe_for_session(driver, label, session_id, obs_p)
    return (
        f"已对 [{target['index']}] {target['role']} \"{target['name']}\" 执行 {sub_action}。\n"
        f"执行结果：{rendered}\n"
        f"复验：{str(verify.get('text',''))[:600]}"
    )


# --------------------------------------------------------------------------
# 工具 handler
# --------------------------------------------------------------------------


async def _handler(call: ToolContext, arguments: dict[str, Any]) -> ToolResult:
    action = arguments.get("action", "")
    params = arguments.get("params") or {}
    if not isinstance(params, dict):
        return ToolResult.text("ERROR: params 必须是对象", is_error=True)

    try:
        from cua_driver import CuaDriver  # noqa: F401  # 提前触发缺依赖报错
    except ImportError as exc:
        return ToolResult.text(
            f"ERROR: cua-driver 依赖不可用：{exc}。用宿主环境 pip install cua-driver",
            is_error=True,
        )

    session_id = call.session_id or "default"
    try:
        driver, label = await _RUNTIME.acquire(session_id)
        if action in ("find", "act"):
            out = await high_level(driver, label, session_id, action, params)
            return ToolResult.text(out)
        data = await dispatch(driver, label, session_id, action, params)
    except AmbiguousWindow as exc:
        return ToolResult.text(f"ERROR [{action}]: {exc}", is_error=True)
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        # 纯输入/校验错误（如 find 没给 query、pick 越界）——不销毁会话实例，
        # 否则一次打错字就丢掉该会话全部 token，还泄漏原生 driver。
        return ToolResult.text(
            f"ERROR [{action}]: {type(exc).__name__}: {exc}", is_error=True
        )
    except Exception as exc:  # noqa: BLE001
        # 驱动侧异常才可能意味着 runtime/session 失效：丢弃以便下次重建
        await _RUNTIME.invalidate(session_id)
        return ToolResult.text(
            f"ERROR [{action}]: {type(exc).__name__}: {exc}", is_error=True
        )

    if isinstance(data, dict) and data.get("is_error"):
        detail = data.get("text") or data.get("error") or data.get("error_code") or "驱动返回错误"
        msg = f"ERROR [{action}]: {detail}"
        # 驱动对未知工具只说 "Unknown tool: xxx"；补一份插件可用动作清单，
        # 同时保留"未封装驱动工具可用原名透传"的能力（不提前白名单拦截）。
        if "unknown tool" in str(detail).lower():
            msg += (
                "\n可用插件动作：高层 find/act；只读 list_apps/list_windows/observe/"
                "get_window_state/get_accessibility_tree/list_tools/get_guide；"
                "输入 click/double_click/right_click/drag/type/key/hotkey/scroll/set_value；"
                "剪贴板 clipboard_read/clipboard_write。其它未封装的驱动工具可用原名直接作 action 传入。"
            )
        return ToolResult.text(msg, is_error=True)
    return ToolResult.text(render(data))


# --------------------------------------------------------------------------
# 新 SDK 注册
# --------------------------------------------------------------------------


def _action_schema(extra: dict[str, Any] | None = None) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "description": "动作名"},
            "params": {
                "type": "object",
                "description": "动作参数",
                "additionalProperties": True,
            },
        },
        "required": ["action"],
    }
    if extra:
        schema["properties"].update(extra)
    return schema


class CuaComputerUsePlugin:
    def register(self, context: PluginContext) -> None:
        context.register_tool(
            ToolSpec(
                name=_TOOL_NAME,
                description=(
                    "用 Cua Driver 操作已授权的桌面应用（AX 优先、默认后台投递、失败可自动升级前台、按会话隔离）。"
                    "高层动作 act/find 可按元素名称语义操作、无需手搓 token；"
                    "低层动作 observe/click/type/key/hotkey/set_value/clipboard_* 等作逃逸口。"
                ),
                input_schema=_action_schema(),
                handler=_handler,
                tool_type="internal",
                icon="screen",
                enabled=True,
            )
        )
        context.register_prompt(
            PromptSpec(name="cua-computer-use-usage", text=_PROMPT_SECTION, priority=100)
        )

        async def cleanup() -> None:
            await _RUNTIME.close()

        context.on_activate(
            lambda ctx: ctx.resources.defer(cleanup, "cua-driver runtime")
        )


plugin = CuaComputerUsePlugin()
