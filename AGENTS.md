# 罐头 · 3D MCP Hub — 项目开发与接手指南

> 本文档面向接手本仓库的开发者与本地 Agent（Antigravity / Codex）。  
> 仓库主线桌面客户端版本为 **`v0.3.7`**（仅发布安装版 `Setup.exe`，不再发布便携版 ZIP）。

## 1. 项目定位
「罐头 · 3D MCP Hub」是面向三维设计师的 Windows 桌面控制台与系统托盘工具，仓库同时收录线上官方静态站点源码（`website/`）：
- 实时监测本机三维软件的运行进程与 MCP 桥接在线状态（特别是 3ds Max 多实例命名管道切换）。
- 通过 Windows 注册表全盘扫描 + 磁盘兜底，自动识别任意盘符安装的 8 款主流三维软件及版本。
- 提供各软件 MCP 的**一键异步自动安装**（含实时日志）与 **Codex `config.toml` 一键接入/断开**（修改前自动备份）。
- 内置 **Skills 中心**，支持从线上 `https://cans.mcp.xiaozestudio.top/skills/catalog.json` 同步并安全安装 8 款三维软件的官方技能包。
- 通过 `swarm_bridge.py` / `swarm_view.py` 提供 Swarm 建模演示辅助工具；录屏由 `3dsmax-swarm-obs-record` Skill + OBS 完成（已移除内置 `ffmpeg` 录屏）。

## 2. 技术栈与运行环境
- **Python**：3.10+ / 3.11（Windows 桌面环境）
- **桌面依赖**：`pywebview`（Edge WebView2，当前打包验证版本 `6.2.1`）、`pystray`、`psutil`、`Pillow`
- **前端**：原生 HTML / CSS / Vanilla JS（无构建步骤）
- **打包工具**：`PyInstaller`（`--onedir`）+ Inno Setup 6（`ISCC.exe`）
- **其他常用工具**：`uv` / `uvx`、`Node.js`、`Git`
- **常用命令**：
  - 调试启动：`python app.py`
  - 单元测试：`python -m unittest discover -s . -p "test_*.py"`（当前 77 项，全部应通过）
  - 静态官网本地预览：`python -m http.server -d website 8080`
  - JS 语法检查：`node --check ui/app.js` 等

## 3. 目录结构
- `app.py`：桌面窗口入口、`pywebview` JS API 桥接、系统托盘、本地 HTTP 服务（含 `/api/app/version`）、`FindWindowW` + 异步 `PostMessageW(WM_SETICON)` 图标设置与启动异常日志（`%LOCALAPPDATA%\3D-MCP-Hub\startup-error.log`）。
- `hub_backend.py`：核心后端，包含注册表扫描（带缓存与强制刷新）、3ds Max 命名管道探测、旧版 `mcp_bridge.gup` 自动备份清理、`explorer.exe` + `.lnk` 安全启动三维软件（隔离 `RedirectionGuard`）、异步安装任务与 Codex `config.toml` 备份读写。
- `skills_store.py`：Skills 目录拉取、SHA-256 校验、防路径穿越安全解包与受管安装/升级/回滚。
- `updater.py`：客户端版本常量 `APP_VERSION`（当前 `0.3.7`）、`downloads/latest.json` 自动更新清单检查与 SHA-256 校验下载。
- `mcp_detect.py`：只读探测各软件 MCP 插件与服务端是否已安装。
- `event_log.py`：结构化实时事件日志缓冲与查询。
- `inno_diagnostics.py`：Inno Setup 安装日志解析与错误诊断。
- `swarm_bridge.py`、`swarm_view.py`：Swarm 建模演示桥接与独立预览视图。
- `build_skills.py`：构建并校验发布到 `ui/skills/` 的技能包与清单。
- `ui/`：桌面端界面（`index.html`、`styles.css`、`app.js`、`cans-mcp-nano3.png`、`favicon.ico`、`tip-qr.png`、`收钱​.jpg`）及内置离线兜底 `ui/skills/`。
- `website/`：线上 P0/P1 官方静态站源码（`/`、`/skills/`、`/community/`、`/help/`、`downloads/latest.json`、`assets/brands/blender_logo.svg`、`assets/icon/`）。不包含下载二进制、技能 zip、私有后端服务或本地旧原型数据。
- `Cans-3D-MCP-Hub.spec`：PyInstaller `--onedir` 打包配置。
- `Cans-3D-MCP-Hub.iss`：Inno Setup 6 安装包脚本（支持 `/DDistDir`、`/DOutputDir`、`/DIconFile` 参数覆盖，默认使用仓库相对路径）。
- `Launch-3D-MCP-Hub.vbs`、`cans-mcp.ico`：无控制台窗口启动脚本与统一 7 档清晰度吉祥物图标。
- `test_*.py`：`test_autoupdate_mcp9.py`、`test_event_log.py`、`test_max_hub.py`、`test_redirection_guard.py`、`test_skills_store.py`、`test_startup_icon_hang.py`、`test_swarm.py`。

## 4. UI 视觉规范
风格与 `https://cans.xiaozestudio.top/` 保持一致（新粗野主义 / 涂鸦贴纸风）：
- **品牌主色**：罐头橙 `--orange: #FC7C08`（悬停 `#E56A00` / `#FF912C`）、电光蓝 `--blue: #089CFC`
- **边框与阴影**：粗黑描边 `2px solid #111111` + 硬投影（`4px 4px 0 #111111` / `3px 3px 0 #111111`）
- **明暗主题**：浅色与深色（`html[data-theme="dark"]`）双主题，左侧固定导航栏 + 3 步线性总览流程。
- **品牌合规**：官方支持软件卡片仅对开放第三方兼容性标识授权的 **Blender** 使用未修改官方 `blender_logo.svg`；其余软件在未取得书面授权前保留文字/缩写标识与非官方合作声明。

## 5. 已接入的 8 款三维软件 MCP
| 软件 | 开源仓库 | 上游许可 | 启动 / 协议 | 自动安装能力 |
| --- | --- | --- | --- | --- |
| **3ds Max** | `cl0nazepamm/3dsmax-mcp` (v2.2.0) | MIT | 原生 C++ GUP 命名管道，支持 `MCP_MAX_PID` / `MCP_MAX_PIPE` 锁定实例 | 全自动（下载静默安装，覆盖 2023–2027，并写入 Codex） |
| **Blender** | `ahujasid/mcp-for-blender` | GPL-3.0-or-later | `uvx mcp-for-blender`，TCP `:9876` | 全自动（安装插件 + 写入 Codex） |
| **Cinema 4D** | `kumoproductions/mcp-cinema4d` | MIT | `npx -y @kumoproductions/mcp-cinema4d`，TCP `:18710` | 半自动（克隆插件、无阻塞预热 npm 包 + 写入 Codex；面向 C4D 2026，2026.4+ 勿与官方内置 MCP 同开） |
| **Houdini** | `JTCHE/houdini-mcp` | MIT | `uvx --from houdini-mcp-server houdinimcp-bridge`，TCP `:9877` | 全自动（`uv tool install` + `houdinimcp-install --yes` + 写入 Codex） |
| **Rhino 8** | `jingcheng-chen/rhinomcp` | MIT | `uvx rhinomcp@latest`，TCP `:1999` | 半自动（安装服务端 + 写入 Codex，需在 Rhino 内装 `RhinoMCP` 并执行 `mcpstart`） |
| **Unreal Engine** | `chongdashu/unreal-mcp` | 未声明（根目录无 LICENSE） | `uv --directory .../Python run unreal_mcp_server.py`，TCP `:55557` | 半自动（须先克隆仓库并 `uv sync` 后再接入 Codex，并拷 `UnrealMCP` 到工程 `Plugins/`） |
| **SketchUp** | `mhyrr/sketchup-mcp` | MIT（pyproject） | `uvx sketchup-mcp`，TCP `:9876` | 全自动（装服务端 + 拷贝 Ruby 扩展 + 写入 Codex） |
| **Maya** | `science-animated/maya-mcp` | MIT | `commandPort :9877` | 全自动（装服务端 + 拉取部署 `maya_mcp_handlers.py` 与 `executeDeferred` 自启 `userSetup.py` + 写入 Codex） |

> 提示：Blender 与 SketchUp 默认 TCP 端口均为 `:9876`，Houdini 与 Maya 默认 TCP 端口均为 `:9877`，同时开启 MCP 时需错开端口。

## 6. 五条强制工程红线（严禁回退）
1. **PyInstaller 与 Inno Setup 的 `dist` 路径同步 + 仅发安装版**：  
   若在独立构建目录运行 PyInstaller，输出可能落在 `src\dist\Cans-3D-MCP-Hub\` 而 Inno 读取外层 `dist\Cans-3D-MCP-Hub\`。每次执行 `ISCC.exe` 前必须确认 `DistDir` 指向**最新构建**的目录，并校验输出二进制版本资源。以后只发安装版 `Setup.exe`，不再发布便携版 ZIP。
2. **禁止在 `pywebview` 的 `shown` 回调里碰 WinForms 或调用同步 `SendMessageW`**：  
   `pywebview 6.2.1` 会在后台线程触发 `shown` 回调，跨线程读取 `native.Handle` / 修改 `native.Icon` 或同步调用 `SendMessageW` 会死锁 UI 线程和 GIL（`v0.3.6` 的 `AppHangB1`）。必须保持 `FindWindowW` + 异步 `PostMessageW(WM_SETICON)`、启动错误日志 `%LOCALAPPDATA%\3D-MCP-Hub\startup-error.log` 与 `test_startup_icon_hang.py`。**每次发版前必须做 10 秒实机冒烟测试**（进程存活、`Responding=True`、`hung=False`、`/api/app/version` 返回 200）。
3. **保留 Windows Error 448（`RedirectionGuard`）修复**：  
   Inno Setup 6.7.1 默认启用 `RedirectionGuard`。严禁将 `[Run]` 或客户端启动三维软件改回直接 `CreateProcess` / `subprocess.Popen`；必须保持经由 `explorer.exe` + `.lnk` 启动并清理 PyInstaller 环境变量（由 `test_redirection_guard.py` 守护）。
4. **保留打赏图片文件名中的零宽空格**：  
   `ui/收钱​.jpg` 文件名包含不可见字符 `U+200B`，严禁重命名或规范化文件名，否则 `ui/index.html` 中的打赏弹窗会找不到图片。
5. **保护用户环境、场景与公开仓库安全**：  
   - 未经用户明确确认，严禁修改用户的 Codex `config.toml`（且修改时必须保留原有 `[mcp_servers.*]` 条目并提前备份）。
   - 严禁清空、覆盖或修改用户已打开/已保存的 3ds Max 场景（自动化或录屏必须另起空白实例）。
   - 严禁向本公开仓库提交任何私钥、密码、盐值、Token、服务器地址或内部管理文档；严禁把整个工程目录直接上传到线上静态站点。

## 7. 当前已知待办说明
- **内置离线兜底 Skills 目录**：`ui/skills/catalog.json` 目前仍保留 `3dsmax` `0.2.0`（full + lite），联网时客户端会自动同步线上 `0.3.0 / 96` 项及全部 8 款三维软件技能包。`test_skills_store.py` 当前依赖该内置 `0.2.0` 包结构进行回归验证；如需升级内置兜底包到 `0.3.0`，需同步调整打包脚本与对应单元测试。
