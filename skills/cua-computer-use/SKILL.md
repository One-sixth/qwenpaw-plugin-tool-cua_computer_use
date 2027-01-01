---
name: cua-computer-use
description: "用 Cua Driver 操作已授权的桌面应用（AX 优先、默认后台投递、失败可自动升级前台、按会话隔离）。高层 find/act/menu/launch/layout 可按元素名、菜单路径或应用名语义操作、无需手搓 token；低层 observe/click/type/key/hotkey/set_value/clipboard_* 等作逃逸口。"
metadata:
  qwenpaw:
    emoji: "🖥️"
---

# 电脑操作（cua_computer_use）

用此工具操作原生桌面应用；网页任务用浏览器工具。工具签名是 `cua_computer_use(action, params)`：`action` 是动作名字符串，`params` 是对象。
本工具按会话隔离：同会话内观察拿到的 element_token 可跨调用使用，不同会话互不可见；每次观察会给新 snapshot_id，旧 token 会显式公告失效。

**优先用高层动作（一次调用完成，减少低层观察与手搓 token）：**

- `find`：`cua_computer_use("find", {query:"新建标签页", pid:..., window_id:...})` —— 只查找、返回匹配元素及 token，不执行。`query` 是元素名称/角色关键词（大小写不敏感、子串匹配）。
- `act`：`cua_computer_use("act", {action:"click", target:"新建标签页", pid:..., window_id:...})` —— **外层 action 固定写 "act"**，`params.action` 才是子动作（click/set_value/type 等，省略默认 click），`params.target` 是元素名称/角色关键词。内部自动刷新观察→定位→执行→复验，返回三段式结果。匹配多个元素时列候选并报错，用 `pick`（候选序号，从 0 开始）消歧。set_value/type 用 `value` 传值。
- `menu`：`cua_computer_use("menu", {path:["Window","Arrange","Left"], pid:..., window_id:...})` —— 按原生菜单路径逐层点，自动补全窗口并复验；后台可用，适合没有可见按钮的菜单操作。
- `launch`：`cua_computer_use("launch", {name:"记事本"})` —— 隐藏启动应用（不抢焦点），自动比对前后窗口并返回新窗口的 pid / window_id / 标题，省掉 list_apps → launch_app → list_windows 三步。
- `layout`：`cua_computer_use("layout", {x:0, y:0, width:1280, height:800, pid:..., window_id:...})` —— 按桌面坐标设置窗口框架并校验。
- `find`/`act`/`menu`/`layout` 在同 pid 有多个窗口时必须带 `window_id`（先 list_windows 拿），否则报错让你指定。

**低层动作（逃逸口，需自己观察并传 element_token 或坐标）：**

- 只读：`list_apps`、`list_windows`（都无需参数）、`observe`（不带 pid/window_id＝整屏截图；带则按窗口）、`get_window_state`（带 pid+window_id＝UI树+截图）、`get_accessibility_tree`（仅树）、`list_tools`
- 输入：`click`、`double_click`、`right_click`、`drag`、`type`、`key`、`hotkey`、`scroll`、`set_value`、`launch_app`、`kill_app`、`set_window_frame`、`bring_to_front`
- 剪贴板：`clipboard_read`、`clipboard_write`（不需要 pid）
- 未封装的驱动工具可直接把工具名作为 action 传入（如 `action="run_steps"`, `params={"steps":[...]}`）。**先用 `list_tools` 查当前驱动的实际工具清单**，不要照抄旧手册——驱动工具面会随版本精简。

**低层参数要点**：观察/点击用 `pid` + `window_id` + `element_token`（token 形如 "s0000000b:3"，来自上一次 get_window_state 的行号，不是纯数字）；树太大被 PARTIAL TREE 截断时用 `max_elements`/`max_depth`/`query` 收窄。`key` 需 `key` 字符串、`hotkey` 传 `keys` 数组（插件自动转成驱动 `press_key` 的 key + modifiers，修饰键仅 ctrl/shift/alt/win 及常见别名）、`set_value` 需 `value`。`clipboard_write` 用 `text`；`clipboard_read` 传 `include_text:true` 才返回文本。观察截图默认 PNG→webp（驱动写 PNG 时铸造 `capture_id`，插件只改编码不改尺寸，保留坐标绑定；返回 `[截图] <path>.webp`）；`max_image_dimension` 可缩小长边（缩放后像素坐标按比例换算）。逃逸口 `screenshot_format:"jpeg"` + `screenshot_quality`（1-95）会跳过转码，但驱动对 JPEG **不铸 `capture_id`**，按坐标点击需要精确绑定时别用；旧参数 `capture_mode`/`max_dimension` 已随 0.87.0 移除，传了会显式报错。

**前台投递（默认允许抢焦点）**：输入与菜单动作（含高层 `menu` 的 `invoke_menu`）一律先后台投递、不抢焦点；仅当驱动明确报 `background_unavailable`（后台输入被 Chrome/GTK/LibreOffice 等丢弃，或菜单项只能打开菜单才可达）时，**默认自动**用 `foreground` 重发一次（短暂抢焦点、发完自动恢复原焦点），并在结果里标注。无需询问用户——不传 `auto_foreground` 就是允许升级；只有显式传 `auto_foreground:false` 才禁用升级、直接报错把失败交回调用方。

**AX 边界**：find/act 匹配无障碍树里的元素名，树只暴露应用主动提供的结构、不等于屏幕所见，插件默认的 markdown 树**不含元素坐标/bounds**；找不到时报错会列出可操作元素，可换关键词或用低层看截图按坐标点。

**平台说明**：Linux Wayland 在已验证合成器上由 0.87.0 起默认开启原生 Wayland；未验证合成器仍需 `CUA_DRIVER_RS_ENABLE_WAYLAND=1` 才能枚举窗口，按窗口截图可能 `surface_identity_unproven`（树路径通常仍可读，语义动作仍受合成器与前台权限限制）。

**实用技巧（实测）**：
- **控制返回长度**：完整 UI 树约 2 万字符、会被裁到 12000；用 `query:"关键词"` 能压到几百字符（省 97%），`max_elements:8` 也够定位单个元素。优先用高层动作——它们内部读完整树、只回匹配结果，天然不占上下文。
- **token 短命**：每次观察都会生成新 snapshot_id、旧 token 会显式公告 `Invalidated snapshots ... stale`。低层动作要在同一轮观察→点击；隔了别的调用就重新观察拿新 token。高层 act 每次自动刷新，无此问题。
- **低层 click 无复验**：只回 `Sent, effect not verified`，要再 `get_window_state` 确认；高层 act / menu 自带复验，更省心。
- **像素点击**：低层 click 可传 `x`/`y` + 窗口 `pid`/`window_id`（配 `capture_id` 更准），用窗口内坐标、不是屏幕绝对坐标；实测窗口内点击能后台投递、不抢焦点，desktop 裸坐标点任务栏未必生效。AX 树里没有的目标用这招。
- **填参数出错时**：报错会带「Next: ...」告诉你缺什么/怎么改（如补 window_id、调 max_elements），照着改即可，别盲目重试。
- **list_tools 已瘦身**为工具名清单（0.87.0 原始驱动工具定义约 128 KB、37 工具，不会吐给你）。
- **其它可用逃逸口**：`invoke_menu`（菜单路径，优先用高层 menu）、`run_steps`（多动作一次跑完+observe）、`launch_app`、`kill_app`、`set_window_frame`（优先用高层 layout）、`bring_to_front`；参数用 `list_tools` 核对。`hover` 只有 `scope:"desktop"` + `delivery_mode:"foreground"` 才移动真实指针（坐标取 `get_desktop_state` 截图）；默认 window-scope 只动绘制的光标，在嵌入式 SDK 运行时无叠加渲染器会报 unavailable。光标叠加类工具（`set_agent_cursor` / `get_agent_cursor_state`）同样需要叠加渲染器，嵌入式 SDK 运行时不可用。

**原则**：AX 优先，高层优先，按元素语义动作；键盘兜底，坐标最后手段。动作"已受理≠已生效"，靠再观察确认；报错先观察再决定，不盲目重试同一输入。敏感界面（密码/验证码/系统弹窗）请用户自行处理。
