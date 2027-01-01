# Cua Computer Use

基于开源 [Cua Driver](https://github.com/trycua/cua) 原生运行时的桌面自动化工具插件，让 QwenPaw 的智能体能够观察并操作你授权的桌面应用。

设计遵循 **AX 优先（Accessibility first）** 方法论：以无障碍树为主、截图为辅，语义动作优先，输入默认后台投递、不抢你的焦点，每一步都 fail-closed。

## 特点

- **无需外部 Python、无需 Tauri 桌面端**：驱动是独立的原生包，由插件依赖自动安装到 QwenPaw 宿主环境，直接 import 使用
- **新 SDK 插件**：走 QwenPaw SDK 1.2（声明式 `ToolSpec` / `SkillSpec`），工具调用带 `session_id`；操作指引是插件随附的 skill，随插件装卸自动安装/清理
- **按会话隔离**：每个会话一个独立 driver 实例——同会话内观察拿到的 `element_token` 可跨调用复用，不同会话的 token/snapshot 互不可见（这是驱动的真实隔离边界；具名 session 本身不隔离 token）
- **高层动作**：`find` / `act` 按元素名称或角色定位，自动完成"观察 → 定位 → 执行 → 复验"；`menu` / `launch` / `layout` 按菜单路径、应用名或窗口框架一次完成，不必手搓 token
- **后台输入优先**：默认不激活窗口、不移动你的鼠标；仅当后台投递被应用丢弃时才短暂抢焦点（发完自动恢复），可用 `auto_foreground:false` 禁用
- **观察截图默认 webp**：驱动默认写 PNG（另支持可选 JPEG），插件把 PNG 转 webp（同尺寸体积通常显著更小、取决于图像内容，避免 PNG 过大被截断）并保留 `capture_id` 坐标绑定；显式 `screenshot_format:"jpeg"` 逃逸口跳过转码、不铸 `capture_id`。PNG 路径如 `cua_cu_<hash>_1.webp`
- **动作后复验**：驱动只保证"已下发"，结果靠重新观察确认，避免误判成功

## 安装

插件安装时，QwenPaw 会自动安装 `cua-driver>=0.87.0` 与 `Pillow>=10.0.0` 依赖。安装后如提示依赖未满足，重装插件或重启宿主即可。注意：CLI/standalone 模式没有桌面启动器的环境身份，无法自动安装依赖，需预先在 qwenpaw 环境装好这两个包；桌面端会自动装。

宿主要求：QwenPaw `>=2.3.0, <2.99.0`，插件 SDK `1.2`。

支持平台（取决于 cua-driver 的预编译 wheel）：

| 平台 | 要求 |
|------|------|
| Windows | x64 / arm64 |
| macOS | 13+（universal2） |
| Linux | glibc（x86_64 / aarch64）；musl 发行版无预编译包 |

Linux 注意：0.87.0 起在已验证合成器上默认开启原生 Wayland；未验证合成器仍需 `CUA_DRIVER_RS_ENABLE_WAYLAND=1` 才能枚举窗口。Wayland 下按窗口截图可能不可用（`surface_identity_unproven`），树路径通常仍可读并尝试语义动作，但仍受合成器与前台权限限制。X11 会话无此限制。

浏览器控制台、Docker 等无桌面会话的环境无法使用本工具。

## 用法

在对话中直接调用 `cua_computer_use` 工具。参数是 `action` + `params`（对象）。

**推荐高层动作**（不用手搓 token）：

```
cua_computer_use("find", {query:"新建标签页", pid:2592, window_id:66792})   # 找元素，返回 token
cua_computer_use("act",  {action:"click", target:"新建标签页", pid:2592, window_id:66792})  # 定位→点击→复验
cua_computer_use("act",  {action:"set_value", target:"地址和搜索栏", value:"https://...", pid:..., window_id:...})
```

**其它高层动作**（同样一次调用完成，减少低层操作）：

```
cua_computer_use("menu",   {path:["Window","Arrange","Left"], pid:..., window_id:...})  # 菜单路径一键点 + 复验
cua_computer_use("launch", {name:"记事本"})                                              # 隐藏启动并自动返回新窗口
cua_computer_use("layout", {x:0, y:0, width:1280, height:800, pid:..., window_id:...})  # 设置窗口框架并校验
```

**注意**：外层 `action` 固定写 `"act"`（或 `"find"`）；`act` 的 `params.action` 才是要执行的子动作（click/set_value/type 等，省略默认 click）——这是两层 action，别混淆。`target` / `query` 传元素名称或角色关键词，大小写不敏感、子串匹配；同 pid 有多个窗口时必须带 `window_id`（先 `list_windows` 拿）。匹配到多个元素时 `act` 会列出候选并报错，用 `pick`（候选序号，从 0 开始）消歧——不猜测、不静默选第一个。

**低层动作**（逃逸口，需自己观察并传 `element_token`）：

典型循环是「观察 → 动作 → 再观察」：

```
list_apps                          # 发现应用
list_windows  {pid: 1234}          # 找目标窗口
get_window_state {pid:..., window_id:...}  # 读 UI 树 + 截图，拿 element_token
click         {pid:..., window_id:..., element_token:"s00000001:3"}  # 语义点击
get_window_state {...}             # 确认结果
```

| 类别 | 动作 |
|------|------|
| 只读 | `list_apps`、`list_windows`、`observe`（整屏截图；带 pid/window_id 则按窗口）、`get_window_state`（指定窗口 UI树+截图）、`get_accessibility_tree`（仅树）、`list_tools` |
| 输入 | `click`、`double_click`、`right_click`、`drag`、`type`、`key`、`hotkey`、`scroll`、`set_value`、`launch_app`、`kill_app`、`set_window_frame`、`bring_to_front`、`clipboard_read`、`clipboard_write` |
| 逃逸口 | 未封装的驱动工具直接把工具名作为 `action` 传入（如 `action="run_steps", params={"steps":[...]}`）；先用 `list_tools` 查当前驱动的实际工具清单 |

参数要点：输入动作多数需要 `pid`（部分还要 `window_id`）；`key` 需 `key` 字符串、`hotkey` 需 `keys` 数组（插件自动转成驱动 `press_key` 的 key + modifiers，修饰键仅 ctrl/shift/alt/win 及常见别名）、`set_value` 需 `value`；`clipboard_write` 用 `text`、`clipboard_read` 传 `include_text:true` 才返回文本。观察截图默认 PNG→webp（驱动 PNG 铸造 `capture_id`，插件只改编码不改尺寸以保留坐标绑定）；观察动作可传 `max_image_dimension`（缩小长边；注意缩放后像素点击坐标需按比例换算）。逃逸口 `screenshot_format:"jpeg"` + `screenshot_quality`（1-95）跳过转码、不铸 `capture_id`；旧参数 `capture_mode` / `max_dimension` 已随 0.87.0 移除，传了会显式报错。`hover` 仅 `scope:"desktop"` + `delivery_mode:"foreground"` 可移动真实指针（坐标取 `get_desktop_state` 截图），默认 window-scope 在嵌入式运行时不可用。

**前台投递（默认允许抢焦点）**：输入与菜单动作（含 `act`、高层 `menu` 的 `invoke_menu`）一律先后台投递、不抢焦点；仅当驱动明确报 `background_unavailable`（后台输入被 Chrome/GTK/LibreOffice 等应用丢弃，或菜单项只能打开菜单才可达）时，**默认自动**用 `foreground` 重发一次——短暂抢焦点、发完驱动自动恢复原焦点，并在结果中标注。无需询问用户；只有显式传 `auto_foreground:false` 才禁用升级、直接把失败交回调用方。这是贴合驱动官方设计的"失败后升级"，不做预判式抢焦点。

**AX 边界**：`find`/`act` 按无障碍树里的元素名匹配，而树只暴露应用主动提供的界面结构、不等于屏幕所见（浏览器里非活动标签、被折叠按钮都不在树里）。匹配不到时报错会列出可操作元素，可换关键词或改用低层 `get_window_state` 看截图后按坐标点击。

**进阶技巧**（也已写进插件随附的 skill，按需加载）：
- 完整 UI 树约 2 万字符、会被裁到 12000；用 `query:"关键词"` 可压到几百字符，高层 find/act 内部读完整树、只回匹配结果。
- element_token 每次观察都会换 snapshot_id、旧 token 会显式公告失效；低层动作要在同一轮观察→点击，隔了调用就重新观察。高层 act 自动刷新无此问题。
- 低层 click 只回 `Sent, effect not verified`，需再观察确认；高层 act 自带复验。
- AX 树里没有的目标可用像素点击：低层 click 传 `x`/`y` + `pid`/`window_id`（配 `capture_id` 更准），用窗口内坐标；实测可后台投递、不抢焦点。
- 报错带 `Next: ...` 时照着改（补 window_id、调 max_elements 等），别盲目重试。
- `list_tools` 已瘦身成工具名清单（0.87.0 原始工具定义约 128 KB、37 个工具，不会吐出）；驱动工具面随版本精简，逃逸口以 `list_tools` 实时清单为准。
- 其它逃逸口工具可直接当 action 传：`invoke_menu`（优先用高层 `menu`）、`run_steps`（多动作一次跑完）、`launch_app`、`kill_app`、`set_window_frame`（优先用高层 `layout`）、`bring_to_front`。`hover` 仅 `scope:"desktop"` + `delivery_mode:"foreground"` 移动真实指针，默认 window-scope 与光标叠加类工具（`set_agent_cursor` / `get_agent_cursor_state`）需要叠加渲染器，嵌入式 SDK 运行时不可用。

操作指引通过 SDK `SkillSpec` 注册插件包内 `skills/cua-computer-use/SKILL.md`，随插件装卸自动安装/清理；系统提示词只出现 skill 名称与一行描述，正文按需加载，不常驻占用提示词。

## 安全说明

- 操作前请确保目标窗口可见、你愿意授权该应用被自动化
- 系统权限弹窗、密码/验证码输入框、人机验证等敏感界面请自行处理
- 若你刚操作过鼠标键盘，稍等片刻再让智能体动作，避免争夺同一个界面
- 不要把桌面自动化权限授予来源不明的程序

## 目录结构

```
qwenpaw-plugin-tool-cua_computer_use/
├── plugin.json   # 清单（SDK 1.2 声明 + cua-driver 依赖）
├── plugin.py     # 入口 + 工具实现 + skill 动态注册
├── skills/cua-computer-use/SKILL.md  # 随插件注册的操作指引（按需加载）
├── tests/        # 单元 / SDK 宿主 / 真实驱动集成测试
├── README.md     # 本文档
└── MEMORY.md     # 项目记忆
```

## 测试

```bash
python -m pytest tests/ -q
```

- `test_logic.py`：纯逻辑层（fake driver），覆盖渲染、session 管理、树解析、dispatch 映射、高层动作
- `test_sdk_host.py`：`PluginTestHost` 真实加载插件，验证工具/skill 注册与主要动作
- `test_integration.py`：真实驱动集成（需桌面会话），验证 token 跨调用存活、跨实例隔离、剪贴板往返；无桌面自动跳过
