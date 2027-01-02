# Cua Computer Use 插件 · 项目记忆

## 项目记忆整理规则

项目记忆只放本项目专属决策与踩坑；可泛化的驱动/平台/QwenPaw 机制知识归小窝知识库《桌面自动化与CuaDriver移植》。流水归「改进历史」，待办归「待定工作」。

## 定位

QwenPaw 桌面自动化工具插件，提供 `cua_computer_use` 工具。基于开源 Cua Driver 原生运行时（非 QwenPaw 官方那个依赖 Tauri desktop 的 computer_use）。设计遵循 AX-first：无障碍树为主、截图为辅，语义动作优先、后台投递不抢焦点、fail-closed。全部文档与代码注释中文。

## 架构与通道

- **新 SDK 插件（v0.3.0 起）**：走 QwenPaw SDK 1.2（`plugin.json` 的 `sdk` 声明 tools/skills/logging），`PluginContext.register_tool(ToolSpec)` + `register_skills(SkillSpec)`，handler 签名 `(call: ToolContext, arguments) -> ToolResult`；`ToolContext.session_id` 提供会话标识。此前为旧 PluginApi。
- `plugin.py`：插件入口 + 工具实现 + 驱动调用映射 + skill 动态注册。
- 无 subprocess、无外部 Python：宿主进程内直接 `import cua_driver`（驱动装在 qwenpaw 环境）。
- 依赖：`cua-driver>=0.87.0` 写在 `plugin.json` 的 `dependencies`；桌面端自动装，CLI 下需预装（见「已知边界」）。只兼容最新，不向下兼容旧驱动。
- 驱动调用统一走 `call_tool(tool_name, arguments_json)` 通用接口（不构造类型化 Input 对象）。
- **driver 常驻**：`_DriverRuntime` 按 `session_id` 缓存独立 `CuaDriver` 实例（懒创建、出错重建、卸载时 `close()` 全部 shutdown）；失效重建加锁并按 driver 对象身份校验，避免误关并发新建实例。不再每次工具调用 create+shutdown——那是旧版 token 必 stale 的根因。
- **会话隔离的真实边界 = driver 实例**，不是具名 session（实测：具名 session 之间 token 可互相使用）。每会话一个实例 → token/snapshot 物理隔离。
- 高层动作 `find` / `act`：传元素名称/角色关键词，内部 `get_window_state` → 解析树 → 子串匹配 →（act）点击 + 复验；多个匹配用 `pick` 消歧，不猜。`menu` / `launch` / `layout` 分别按菜单路径、应用名与窗口框架一次完成并补窗口/复验。低层动作保留作逃逸口。
- 操作指引随插件包内 `skills/cua-computer-use/SKILL.md` 动态注册，系统提示只注入 skill 名称与一行描述，正文按需加载。
- `plugin.json` 声明 `qwenpaw_version` = `>=2.3.0, <2.99.0`（SDK 1.2 要求宿主 ≥2.3.0）。

## 字段与语义

- 工具 action 三族：**高层**（`find`/`act` 按元素名、`menu` 按菜单路径、`launch` 按应用名并自动定位新窗口、`layout` 按桌面坐标设窗口框架；自动观察→定位/补全→执行→复验）+ 低层只读（`list_apps`/`list_windows`/`observe`/`get_window_state`/`get_accessibility_tree`/`list_tools`）+ 低层输入（`click`/`double_click`/`right_click`/`drag`/`hover`（仅 desktop scope）/`type`/`key`/`hotkey`/`scroll`/`set_value`/`launch_app`/`kill_app`/`set_window_frame`/`bring_to_front`/`clipboard_*`）。
- `act` 参数：`action`（子动作，默认 click）、`target`（关键词）、`pid`/`window_id`、`pick`（多匹配消歧序号）、`value`（set_value/type 的值）；`find` 用 `query`。匹配按名称/角色子串、大小写不敏感；多匹配且无 `pick` → 报错列候选（fail-closed）。
- 逃逸口：未封装的驱动工具直接把工具名作为 action 传入，参数以 `list_tools` 实时清单为准；驱动工具面随版本精简（0.87.0 为 37 个），清单里没有 `call_tool` 这个名字。
- 观察入口：`observe` 不带 pid/window_id＝整屏截图；带则按窗口；`get_accessibility_tree` 带 pid/window_id＝仅无障碍树。`get_window_state` 要求 pid + window_id；dispatch 用 `list_windows` 自动补全，多窗口歧义时列候选报错（`AmbiguousWindow`），不瞎选。
- 驱动软错误以返回值 `is_error=True` 传递（不抛异常），handler 必须显式上报为 `ERROR [action]`，不能静默塞进返回。
- 返回格式**纯文本**：顶层 `text` 原样 + **结构化字段 `structured_json.text` 的真实载荷**（clipboard_read 的文本在这里，顶层只有摘要句）+ 末尾 `[截图] <path>` 附注；`list_tools` 只列工具名不吐授权策略大 JSON。text 超 12000 字符只裁 text 并标注。
- 截图路径带会话短标 + 自增序号（中间 PNG 转为 webp 后删除，返回 `cua_cu_<short>_<n>.webp`），避免并行/跨调用覆盖（旧版写死 `cua_cu_shot.png`）。
- 参数要点：输入动作多需 `pid`（部分要 window_id）；`key` 需 `key` 字符串、`hotkey` 传 `keys` 数组（严格校验后转 `press_key` 的 `key` + `modifiers`，修饰键仅 ctrl/shift/alt/win 及常见别名，拒绝纯修饰键与 `key`/`modifiers` 冲突）、`set_value` 需 `value`；`clipboard_read` 需 `include_text:true` 才返回文本。`hover` 仅 `scope:"desktop"` + `delivery_mode:"foreground"` 移动真实指针（坐标取 `get_desktop_state` 截图），默认 window-scope 在嵌入运行时不可用。观察参数与 0.87.0 `get_window_state` schema 逐字段对齐，已移除的 `capture_mode`/`max_dimension` 显式报错；截图默认 PNG→webp 保 `capture_id`，逃逸口 `screenshot_format:"jpeg"` 跳过转码且不铸 `capture_id`。

## 数据可得性与服务器

不适用（纯客户端桌面自动化）。驱动 wheel 覆盖 Windows(x64/arm64)、macOS 13+ universal2、Linux glibc(x86_64/aarch64)；musl 无预编译包。

## 行情订阅

不适用。

## 实用捷径

- 验证改动务必读**仓库**源码，不要读装机目录（`~/.qwenpaw/plugins/cua-computer-use/`）——热装可能早于改动，装机版是旧代码，曾因此误判修复无效。
- 卸载命令 `qwenpaw plugin uninstall cua-computer-use` 会交互询问 `Uninstall plugin ...? [y/N]`，需喂 `y`；安装走干净插件包，勿用整仓库目录热装。
- 观察大页面（浏览器）用 `query`/`max_elements` 收窄，否则驱动返回 PARTIAL TREE 警告。
- Electron/自绘界面（VS Code 等）无障碍树只暴露标题栏按钮，是应用自身限制，非工具故障；截图仍完整。

## 测试与锚点

- 实测锚点：`list_apps` 约 227~229 应用；`list_windows` 返回 Edge (msedge.exe, pid 2592, window_id 66792)；`observe` 整屏 2560x1600；零上下文子 agent 开箱可用性评分 5/5（v0.2.x）。驱动返回 text 长度锚点：输入回执/剪贴板 ~60–200、list_windows ~1.2k、get_window_state 完整树 18–24k（插件裁到 12000）、query 收窄 ~645、list_tools_json 原始 0.87.0 约 128 KB / 37 工具（插件已瘦身成工具名清单）。
- 实测环境：QwenPaw 2.3.x（CLI/standalone）、Python 3.13.13、cua-driver 0.87.0、插件 SDK 1.2.0。
- 测试套件（v0.3.0）：`tests/` 三层——`test_logic.py`（fake driver 纯逻辑）、`test_sdk_host.py`（PluginTestHost 真实加载）、`test_integration.py`（真实驱动：token 跨调用存活、跨实例隔离、剪贴板往返，无桌面自动跳过）。
- `PluginTestHost` 用法：`h=PluginTestHost(root); h._enter(); asyncio.run(h.load(ROOT)); ...; asyncio.run(h.close())`（无 `__enter__`，须手调 `_enter()`；`available_tools`/`build_prompt` 都是 async）。

## 工程约定

- 全中文文档（README/plugin.json 描述/随附 SKILL.md/代码注释）。
- 工具名 `cua_computer_use` 故意避开 QwenPaw 官方 `computer_use`，防止冲突。
- 操作指引由 SDK `register_skills(SkillSpec(directory="skills", enabled_by_default=True, channels=("all",)))` 注册，`plugin.json` 声明 `sdk.capabilities` 含 `"skills"`；不再使用 `register_prompt` 常驻段落。

## 已知边界

- **CLI 模式不能自动装插件依赖**：依赖门禁 `runtime_manifest()` 只认 Tauri 启动器注入的 5 个环境变量或 frozen 固定目录布局；CLI/standalone 两者皆无 → `DEPENDENCY_ENVIRONMENT_IDENTITY_CHANGED`。这是 2026-10-29 起的设计约束（非 2.3.1 新限制，GitHub 零 issue）。当前靠 qwenpaw 环境预装 cua-driver 满足门禁绕过；桌面端会自动装。
- QwenPaw 原生 computer_use 工具在 CLI 下不可见（host_reachable=False 致 register 提前 return），官方仅支持 Desktop，无 CLI 绕过——这是本项目改用 cua-driver 的起因。
- Linux Wayland 在已验证合成器上由 0.87.0 起默认开启原生 Wayland；未验证合成器仍需 `CUA_DRIVER_RS_ENABLE_WAYLAND=1` 才能枚举窗口。Wayland 下按窗口截图可能 `surface_identity_unproven`（树路径通常仍可读，语义动作仍受合成器与前台权限限制）。
- **具名 session 不隔离 token（实测推翻原假设）**：cua-driver 的 `start_session` 具名 session 之间 element_token 可互相使用；真正隔离边界是 driver 实例（不同实例 token stale）。故 v0.3.0 改为每会话一个独立 driver 实例。
- 驱动 `call_tool` 不显式 `start_session` 也能用（隐式 session），但插件仍给每个实例 `start_session(具名)` 以稳定 token——重复调用幂等、不破坏已有 snapshot。
- 驱动的 snapshot/token 绑定 pid + 实例，不绑定具名 session；跨实例 token 报 "stale / session ends with that call"。
- `StartSessionInput` 随驱动版本变动：0.87.0 仅接受 `session` / `cursor_badge`，旧版 `capture_scope` / `cursor_theme` / `cursor_motion` 已移除（传旧参数报 `TypeError`）；插件据此只兼容最新驱动。
- 0.87.0 MCP 工具面由 61 精简到 37：`hotkey` / `get_guide` / `zoom` / `verify_state` / `move_cursor` 已移除（组合键改走 `press_key`）；插件已适配映射与文档。嵌入式 SDK 运行时无光标叠加渲染器，`set_agent_cursor` / `get_agent_cursor_state` 与默认 window-scope `hover` 报 unavailable；`hover` 仅 `scope:"desktop"` + `delivery_mode:"foreground"` 可移动真实指针，故不列入推荐动作清单。

## 待定工作

- 若换机器/重装，需在对应 qwenpaw 环境预装 `cua-driver>=0.87.0`（CLI 模式）或切桌面端自动装。

## 改进历史

- 从 ZCode/trycua 逆向调研起步 → 确认 cua-driver 纯 Rust 独立、MIT、不需 Node/Tauri（见「已知边界」起因）。
- 多次迭代打磨：改名去 ZCode 品牌、去外部 Python 依赖、平台描述补全、依赖缺失文案、skill 改常驻系统提示词、四路交叉复审修 4 项 MAJOR、子 agent 实体验证挖出并修 2 个 BLOCKER（观察参数不一致、JSON 腰斩）、返回改纯文本、补 qwenpaw 版本约束。细节见小窝知识库《桌面自动化与CuaDriver移植》与当天主题笔记（出处锚）。
- v0.3.0：全面试用发现并修复 7 处不顺手（2 条 P0：token 跨调用必 stale、clipboard_read 文本丢失），迁移新 SDK 1.2、新增高层 find/act、driver 改按会话独立实例常驻。实测推翻原假设：具名 session 不隔离 token、隔离边界是 driver 实例（据此改方案，用户拍板）。
- 多轮零上下文盲测反馈（均 4/5 以上）暴露的提示词缺口已补进 `SKILL.md`/README：act 两层 action 写法、clipboard/element_token/hotkey 参数形态、多窗口带 window_id、树截断参数、get_guide topic、逃逸口工具（invoke_menu/run_steps/verify_state/zoom，后三者属 0.86 时期、0.87.0 已移除）。局限（设计边界，非 bug）：find/act 依赖 AX 元素名、浏览器里元素不存在就瘫；Chrome 后台按键被拒需前台。
- 前台投递决策（用户拍板）：默认后台投递、仅 `background_unavailable` 时自动升级 foreground 并标注，显式 `auto_foreground:false` 才禁用；不用 question_modal 征询（那是第三方插件不可用，UI 无选择会比静默失败更糟）。详见知识库《桌面自动化与CuaDriver移植》「前台投递与抢焦点」。
- 截图默认 webp（用户拍板）：驱动默认写 PNG（可选 JPEG 逃逸口），插件把 PNG 用 Pillow 转 webp（只改编码不改尺寸→像素坐标不变、保 capture_id）、清掉 text 里残留 png 行；JPEG 逃逸口跳过转码且不铸 capture_id；Pillow 失败软降级保留 PNG。机制见「字段与语义」，可泛化教训见知识库。
- 四路无上下文对抗复审（代码逻辑/测试真实性/文档对齐/运行时边界）→ 修复 → 回验 → 定点回验闭环，全部 High 修复生效：幽灵元素（正则锚定）、误 invalidate+泄漏（校验错误不销毁会话、async shutdown、acquire 加锁）、get_guide 误升级（只认结构化错误且限定输入工具）、pick 序号错配、app_name 真实路径等。所有可泛化教训已蒸馏进知识库《桌面自动化与CuaDriver移植》。
- 适配 cua-driver 0.87.0 的 `StartSessionInput` 参数移除，提高最低依赖到最新并只兼容最新；可泛化 API 变更经验见知识库《桌面自动化与CuaDriver移植》。
- 操作指引从常驻系统提示词改为插件动态注册 skill（SDK 1.2 `SkillSpec`）：新增 `skills/cua-computer-use/SKILL.md`、删除工作区遗留旧 `computer-use` skill；可泛化机制见知识库《桌面自动化与CuaDriver移植》「操作指引注入」。
- 适配 0.87.0 工具面（61→37）：hotkey 转 press_key 的 key+modifiers、逃逸口文档换现役工具；新增高层 menu/launch/layout 与 hover 等低层映射，实测嵌入式运行时无光标叠加渲染器故不列光标工具；截图保持 PNG→webp 保 capture_id。
- 四路无上下文复审 v0.3.1~v0.3.3 与干净 zip 安装 → 修复并回验：invoke_menu 前台升级、观察参数对齐 0.87.0 与 JPEG 逃逸口落地、hotkey 严格校验、launch 开窗竞态与参数补全、runtime 并发失效身份校验、文档与 skill 口径统一；细节见 `plugin.py`、`tests/`。

## 约定

- 项目身份对外用通用词，不挂 ZCode/智谱/Tauri 品牌；出处写知识库，不写进插件公开文档。
- 修改后先 validate + 本地实测，热装前确认仓库源码而非装机旧版。
