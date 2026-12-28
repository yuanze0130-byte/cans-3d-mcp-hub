# 罐头 · 3D MCP Hub

面向三维设计师的 Windows 桌面端 MCP 实时控制台与系统托盘工具，支持全盘自动识别本机三维软件、监测运行进程与 MCP 桥接状态，并提供一键安装 MCP 与写入 Codex `config.toml` 配置。

## 核心功能
- **Windows 注册表全盘扫描**：扫描 `Uninstall` 与 `App Paths`（辅以磁盘探测），自动识别任意盘符安装的三维软件版本。
- **3ds Max 多实例精准切换**：实时探测 `%LOCALAPPDATA%\3dsmax-mcp\instances\pid-*.json` 命名管道，支持一键锁定目标实例。
- **8 款主流三维软件 MCP 矩阵**（均为 MIT 协议）：
  - Autodesk 3ds Max (`cl0nazepamm/3dsmax-mcp`)
  - Blender (`ahujasid/mcp-for-blender`)
  - Cinema 4D (`kumoproductions/mcp-cinema4d`)
  - Houdini (`JTCHE/houdini-mcp`)
  - Rhino 8 (`jingcheng-chen/rhinomcp`)
  - Unreal Engine (`chongdashu/unreal-mcp`)
  - SketchUp (`mhyrr/sketchup-mcp`)
  - Maya (`science-animated/maya-mcp`)
- **一键异步安装 + 实时日志弹窗**：后台执行安装并流式输出日志，自动备份并更新 Codex `config.toml`。

## 快速运行
```bash
pip install pywebview pystray psutil Pillow
python app.py
```

更多架构与交接说明见 [`AGENTS.md`](./AGENTS.md)。
