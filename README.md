# 罐头 · 3D MCP Hub

面向三维设计师的 Windows 桌面控制台与官方静态站点仓库。当前桌面客户端版本：**`v0.3.8`**（仅发布安装版 `Setup.exe`）。

- **官方主页**：https://cans.mcp.xiaozestudio.top/
- **Skills 中心**：https://cans.mcp.xiaozestudio.top/skills/
- **社区投稿**：https://cans.mcp.xiaozestudio.top/community/
- **帮助中心**：https://cans.mcp.xiaozestudio.top/help/
- **开发与接手指南**：[`AGENTS.md`](./AGENTS.md)

## 核心能力（v0.3.8）
- **左侧导航栏重设计（浅色 / 深色双主题）**：工作区（总览控制台 / Skills 中心 / 全栈三维矩阵 / Codex 配置）与工具（实时日志），底部集成状态、更新、帮助与打赏弹窗。
- **3 步线性总览流程**：`① 配置环境` → `② 启动并连接软件` → `③ 打开 Codex 开聊`，支持 8 款三维软件切换、单实例自动连接与首句测试词复制。
- **8 款主流三维软件 MCP 矩阵**（含各上游实际许可说明）：
  - Autodesk 3ds Max (`cl0nazepamm/3dsmax-mcp`, MIT) — 支持命名管道多实例精准切换与旧版 `mcp_bridge.gup` 自动备份清理
  - Blender (`ahujasid/mcp-for-blender`, GPL-3.0-or-later)
  - Cinema 4D (`kumoproductions/mcp-cinema4d`, MIT；主要面向 C4D 2026，2026.4+ 另内置官方 MCP)
  - Houdini (`JTCHE/houdini-mcp`, MIT)
  - Rhino 8 (`jingcheng-chen/rhinomcp`, MIT)
  - Unreal Engine (`chongdashu/unreal-mcp`, 上游根目录未声明许可)
  - SketchUp (`mhyrr/sketchup-mcp`, pyproject 标注 MIT)
  - Maya (`science-animated/maya-mcp`, MIT)
  > 端口提示：Blender 与 SketchUp 默认共用 TCP `:9876`，Houdini 与 Maya 默认共用 TCP `:9877`，并行使用时请错开端口。
- **内置 Skills 中心**：在线同步自托管的 8 款三维软件 Skills 目录（离线回退内置 `3dsmax` 技能包），安装目标支持 Codex / 通用 Agents，不修改 Codex `config.toml`。
- **Swarm 建模演示桥接**：通过 `swarm_bridge.py` / `swarm_view.py` 独立收纳在总览「辅助工具」中（支持开启 / 预览 / 关闭）；录屏由对应 Skill + OBS 完成。
- **自动更新与稳定性修复**：
  - 读取 `downloads/latest.json` 并执行 SHA-256 校验的自动更新。
  - 彻底修复 Windows Error 448（`ERROR_UNTRUSTED_MOUNT_POINT` / `RedirectionGuard`）：通过 `explorer.exe` + `.lnk` 启动三维软件与安装后重启，并清理 PyInstaller 环境变量。
  - 修复 `pywebview 6.2.1` 后台 `shown` 线程导致的启动卡死问题：改为 `FindWindowW` + 异步 `PostMessageW(WM_SETICON)`，并记录 `%LOCALAPPDATA%\3D-MCP-Hub\startup-error.log`。
  - 实时日志面板（`event_log.py`）与只读 MCP 已安装状态探测（`mcp_detect.py`）。

## 仓库结构
- `app.py`：桌面窗口入口、`pywebview` API 桥接、系统托盘、本地 HTTP 服务与异步窗口图标设置
- `hub_backend.py`：注册表全盘扫描、进程/管道探测、一键异步安装、安全启动（防 Error 448）与 Codex `config.toml` 备份读写
- `skills_store.py`：Skills 目录同步、SHA-256 校验、安全解包与受管安装
- `updater.py`：客户端自动更新清单拉取、版本比较与安装包校验
- `mcp_detect.py`：只读探测各软件 MCP 是否已安装
- `event_log.py`：结构化实时事件日志
- `inno_diagnostics.py`：Inno Setup 安装日志诊断
- `swarm_bridge.py`、`swarm_view.py`：Swarm 建模演示桥接与视图
- `build_skills.py`：构建并校验发布到 `ui/skills/` 的技能包清单
- `ui/`：桌面端原生 HTML / CSS / JS 界面与内置离线兜底 `ui/skills/`（保留 `cans-3dsmax-skills-0.2.0-{full,lite}.zip`）
- `website/`：线上 P0/P1 官方静态网站源码（`/`、`/skills/`、`/community/`、`/help/`、`downloads/latest.json`、图标与合规品牌素材）
- `Cans-3D-MCP-Hub.spec`、`Cans-3D-MCP-Hub.iss`、`Launch-3D-MCP-Hub.vbs`、`cans-mcp.ico`：打包与启动配置
- `test_*.py`：81 项单元测试（涵盖更新、事件日志、3ds Max、Error 448 防护、Skills 存储、启动图标防卡死、Swarm 与 MCP 安装修复）

## 本地运行与测试
```powershell
# 安装依赖（建议使用独立虚拟环境）
pip install pywebview pystray psutil Pillow pyinstaller

# 启动桌面控制台
python app.py

# 运行全部 81 项单元测试
python -m unittest discover -s . -p "test_*.py"

# 本地预览官方静态站点
python -m http.server -d website 8080
```

## 打包说明
```powershell
# 1. PyInstaller 打包到 dist\Cans-3D-MCP-Hub\
python -m PyInstaller --noconfirm --clean Cans-3D-MCP-Hub.spec

# 2. Inno Setup 编译安装版 Setup.exe（默认读取 dist\Cans-3D-MCP-Hub\ 并输出到 release\）
ISCC.exe Cans-3D-MCP-Hub.iss
# 可选覆盖路径参数：/DDistDir=... /DOutputDir=... /DIconFile=...
```
每次发版前必须核对产物版本资源，并完成至少 10 秒的实机冒烟测试（进程存活、窗口响应正常、`/api/app/version` 返回 200）。
