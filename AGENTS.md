# 罐头 · 3D MCP Hub — 项目交接与开发指南

> 本文档面向接手本项目的本地 Agent（Antigravity / Codex）。项目位于 `C:\Users\YUANZE\Documents\3D-MCP-Hub`。

## 1. 项目定位
「罐头 · 3D MCP Hub」是面向三维设计师的 Windows 桌面控制台与系统托盘工具，用于：
- 实时监测本机三维软件的运行进程与 MCP 桥接在线状态（特别是 3ds Max 多实例命名管道切换）。
- 通过 Windows 注册表全盘扫描 + 磁盘兜底，自动识别任意盘符安装的 8 款主流三维软件及版本。
- 提供各软件 MCP 的**一键异步自动安装**（含实时日志弹窗）与 **Codex `config.toml` 一键接入/断开**（修改前自动备份）。

## 2. 技术栈与本机运行环境（DESKTOP-ME7U89R）
- **Python**: `3.10.11`（`C:\Users\YUANZE\AppData\Local\Programs\Python\Python310\python.exe`）
- **桌面框架**: `pywebview`（Edge WebView2）+ `pystray`（系统托盘）+ `psutil`（进程扫描）+ `Pillow`
- **前端**: 原生 HTML / CSS / Vanilla JS（无构建步骤，直接由 `pywebview` 加载 `ui/index.html`）
- **其他本机运行时**: `uv` / `uvx`（`C:\Users\YUANZE\.local\bin\`）、`Node v24.13.1`、`Git`
- **启动方式**:
  - 调试运行：`python app.py`
  - 日常启动：双击桌面快捷方式 `C:\Users\YUANZE\Desktop\罐头 3D MCP Hub.lnk`（通过 `Launch-3D-MCP-Hub.vbs` + `pythonw.exe` 无黑框启动）

## 3. 目录结构
- `app.py`: 桌面窗口入口、`pywebview` JS API 桥接类（暴露给前端 `window.pywebview.api.*`）、系统托盘菜单与窗口最小化驻留逻辑。
- `hub_backend.py`: 核心后端，包含：
  - `_scan_windows_registry()`: 扫描 `HKLM/HKCU Uninstall`、`WOW6432Node\Uninstall`、`HKLM\...\App Paths`，校验 `.exe` 真实存在、过滤 `InstallShield` 卸载器、按目录去重，带 30s 缓存（支持强制刷新）。
  - 进程探测、TCP 端口与 3ds Max 命名管道（`%LOCALAPPDATA%\3dsmax-mcp\instances\pid-*.json`）状态探测。
  - `auto_install_mcp(app_id)` 与异步安装任务队列/实时日志读取。
  - Codex 配置文件（`C:\Users\YUANZE\.codex\config.toml`）的读写与自动备份（备份在 `C:\Users\YUANZE\.codex\backups\`）。
- `ui/index.html`、`ui/styles.css`、`ui/app.js`: 前端控制台界面、卡片渲染、3ds Max 实例切换、一键安装日志弹窗与明暗主题切换。
- `Launch-3D-MCP-Hub.vbs`、`cans-mcp.ico`: 无控制台窗口启动脚本与托盘/桌面图标。

## 4. UI 视觉规范（必须保持与「罐头」主页一致）
风格对齐 `https://cans.xiaozestudio.top/`（新粗野主义 / 涂鸦贴纸风）：
- **品牌主色**: 罐头橙 `--orange: #FC7C08`（悬停 `#E56A00` / `#FF912C`）、电光蓝 `--blue: #089CFC`
- **边框与阴影**: 粗黑描边 `2px solid #111111` + 硬投影（`4px 4px 0 #111111` / `3px 3px 0 #111111`）
- **明暗主题**:
  - 浅色背景：`#FAF9F7`
  - 深色模式：`html[data-theme="dark"]`（bg `#111215`、surface `#17191E`、card `#1C1E24`）
- **顶栏**: 64px 毛玻璃悬浮顶栏，保留明暗切换与强制刷新按钮。

## 5. 已接入的 8 款三维软件 MCP（均为 MIT 协议）
| 软件 | 开源仓库 | 启动 / 协议 | 自动安装能力 |
| --- | --- | --- | --- |
| **3ds Max** | `cl0nazepamm/3dsmax-mcp` (v2.2.0) | 原生 C++ GUP 命名管道，支持 `MCP_MAX_PID` / `MCP_MAX_PIPE` 锁定实例 | 全自动（下载静默安装 v2.2.0，覆盖 2023–2027，并写入 Codex） |
| **Blender** | `ahujasid/mcp-for-blender` | `uvx mcp-for-blender`，TCP `:9876` | 全自动（`uvx mcp-for-blender install-addon` + 写入 Codex） |
| **Cinema 4D** | `kumoproductions/mcp-cinema4d` | `npx -y @kumoproductions/mcp-cinema4d`，TCP `:18710` | 半自动（克隆插件到 `%LOCALAPPDATA%\3D-MCP-Hub\plugins\mcp-cinema4d`、预热 npx + 写入 Codex，需将插件放入 C4D `plugins`） |
| **Houdini** | `JTCHE/houdini-mcp` | `uvx --from houdini-mcp-server houdinimcp-bridge`，TCP `:9877` | 全自动（`uv tool install` + `houdinimcp-install --yes` + 写入 Codex） |
| **Rhino 8** | `jingcheng-chen/rhinomcp` | `uvx rhinomcp@latest`，TCP `:1999` | 半自动（安装服务端 + 写入 Codex，需在 Rhino 内 `PackageManager` 装 `RhinoMCP` 并执行 `mcpstart`） |
| **Unreal Engine** | `chongdashu/unreal-mcp` | TCP `:55557` | 半自动（克隆仓库到 `%LOCALAPPDATA%\3D-MCP-Hub\repos\unreal-mcp` 并 `uv sync` + 写入 Codex，需拷 `UnrealMCP` 到工程 `Plugins/`） |
| **SketchUp** | `mhyrr/sketchup-mcp` | `uvx sketchup-mcp`，TCP `:9876` | 全自动（装服务端 + 拉取 Ruby 扩展拷入 `%APPDATA%\SketchUp\SketchUp *\SketchUp\Plugins\` + 写入 Codex） |
| **Maya** | `science-animated/maya-mcp` | `commandPort :9877` | 全自动（装服务端 + 写入 `userSetup.py` 自启 `:9877` + 写入 Codex） |

## 6. 接手注意事项
1. **保护 Codex 已有配置**: 修改 `C:\Users\YUANZE\.codex\config.toml` 时务必保留用户原有的 `[mcp_servers.node_repl]` 和 `[mcp_servers.memory]` 等条目，且每次修改 Codex MCP 后需要重启一次 Codex 客户端才能生效。
2. **端口冲突提示**: Blender 与 SketchUp 的默认 TCP 端口均为 `:9876`，如果两者同时开着 MCP 需要错开端口。
3. **本机当前已识别软件（2026-12-28 实测）**: 3ds Max（2023/2024/2025/2027，v2.2.0 已装且已写入 Codex）、Blender 4.2（已检测到本机已有 1 个 Blender MCP 插件）、Cinema 4D（2023/2025）、Houdini（19.5.303/20.0.547）、Rhino 8、UE 5.7、SketchUp 2025；Maya 未安装。
