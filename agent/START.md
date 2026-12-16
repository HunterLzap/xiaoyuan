# 当前工作入口

更新：2026-12-16。本文只维护当前状态快照与操作边界；历史演进与原始实跑记录见 [progress](docs/progress.md)。

## 1. 版本与环境位置

| 对象 | 当前状态 | 说明 |
| --- | --- | --- |
| 代码基线（`main` 工作树） | Mac 开发（双推 Gitee + GitHub，阶段 2A/2B 目标版本 `v0.2.0` 待提交与 CI 干跑） | 已完成“一源多薄壳”重构：Android 收敛为全屏 WebView 工作台 + 原生 16k/24k 语音与锁屏保活（净删 ~8,100+ 行）；桌面端落地 Tauri v2 (Rust) 薄壳 `desktop_tauri/` + 极简无头 `desktop_node/sidecar.py`（CI 已切至 Tauri v2 + `upload` 干跑开关），待提交推送、云端部署与 Actions 干跑/打 `v0.2.0` 发版 |
| 云端生产 | `47.112.16.195`（`https://ryan406.online/xiaoyuan/`） | `/opt/xiaodan/current` 挂载 `/opt/xiaodan/shared/{.env,data,logs,models}`，通过 `deploy/release_from_git.sh` 从只读镜像仓原子更新（已上线 `v0.1.6` 客户端分发与口令门禁，`v0.1.7` 后端与前端待推云发布） |
| Windows 端 | `E:\xiaodan`（`main` 跟踪 `origin/main`） | 保留本机 `.env`、`data/` 与虚拟环境，负责本地音频、Windows 节点与真机联调 |
| 硬件设备 | AtomS3R + Echo Base（已配对并接云） | 沿用现有固件（2.2.6 / `5ccb283` 基线），本阶段未修改或重刷固件 |

## 2. 已实现与已上线能力（2026-12-10）

1. **实时主线切换至百炼 `qwen-audio-3.1-realtime-flash`**：
   - 支持百炼 `voice-enrollment` 音色复刻并已成功复刻塔菲音色；顶层 `voice`、`pcm`、`fun-asr` 转写与 `output_text` 多轮对话修复已在网页端实测通过。
   - 启用百炼内置联网搜索（`enable_search` + `search_options.enable_source`），天气查询已合并进原生联网搜索（无独立默认城市配置，缺城市时由模型追问），云端实测金价与天气问答可用。
   - 候选工具 ≤ 5 时跳过额外加载，过滤内置 `web_search`/`get_weather` 防冲突，并针对短“这就去查”空口承诺自动追加一次续问。
2. **跨平台个人电脑操控与 3 档操控模式（Phase 1 已本地实现并通过 78 项回归）**：
   - `desktop_node` 支持 `wss://ryan406.online/xiaoyuan/desktop/v1/` 直连云端，支持 SoM 高亮编号截图 + 系统控件树（macOS `AXUIElement` / Windows UIA）+ 百炼原生视觉模型（`qwen3.8-max-0902` / `qwen3.5-plus` 等）+ 本地点击穿透悬浮 HUD。
   - 升级为 **3 档操控模式**（`off` 关闭 / `confirm` 需确认 + 10 分钟闲置自动回关 / `auto` 自由操控，终端命令 `desktop_run_command` 与敏感凭证拦截在所有模式下仍强制生效），支持通过 `POST /api/desktop/mode` 与 WebSocket `set_mode`/`mode_state` 实时联动。
3. **极简伴侣主界面与纯浅色 3 套外观系统**：
   - 新建 `backend/app/appearance.css` 作为跨页面组件外观唯一事实来源，移除深色模式并清理 `app.css` 56 行死样式；在「设置 → 助手」顶部提供 **经典 / 悬浮岛 / 瑞士网格** 三套纯浅色外观切换并持久化；复用 `/Users/ryan/Documents/tools/UIHub` 零依赖组件到 `backend/app/ui/`。
   - 顶栏精简为「侧栏开关 + 标题与 `···` 会话菜单（运行中右侧显示暂停接管与停止）」；左下角仅保留唯一一个「设置」按钮；空态移除示例提问按钮；底部输入栏仅留语音、输入框、向上弹出的 Agent「电脑操控权限」胶囊与发送按钮。
   - 「模型」「联网搜索」「设备」「记录（4 页签：对话历史左树右详轨迹 / 知识库 / 工具调用 / 异常）」保持极简结构。
4. **Mac/Windows 轻量桌面壳与标配体验（已全面迁至 `desktop_tauri/`，废弃 `desktop_app/` 旧壳已于 S1 清理）**：
   - 落地全局快捷键悬浮条（`⌥+Space` / `Alt+Space` 呼出 Quick Bar）、操控中「暂停接管 / 继续操控」（`POST /api/desktop/pause` + 菜单栏/网页双入口）与高敏应用护栏（微信/飞书/钉钉/支付/邮件/钥匙串等在 `auto` 模式下自动降级强制确认）。
5. **全端视觉形象与图标统一替换（2026-12-11 本地浏览器与回归实测通过）**：
   - **工作台居中主形象**：本地集成零依赖 `@bot-avatar/core@0.1.1`（MIT，`backend/app/ui/bot-avatar/bot-avatar.js`）+ 512×512 无损 WebP 4 层大圆脸形象包 `backend/app/assets/xiaoyuan-pack.json`（37.7 KB），实现 WebGL 2.5D 立体转头、全页追眼、自然眨眼与点击轮播互动。
   - **网页语音模式动态形象**：接入与 AtomS3R 硬件 100% 同源的 15 态纯透明无框精灵表播放器（`backend/app/assets/hw_sprites/*.png`，12.5 FPS），说话保持稳定笑眼 + 小嘴平滑开合，异常改为柔和眨眼 + 闪烁 `!`，底部 `#voice-stage` 实时展示各状态文字。
   - **全端静态图标统一**：浏览器 Favicon、侧栏/语音左上角、对话消息头像、桌面壳配对页/悬浮条/macOS 菜单栏模板图标/Windows 托盘/Mac `.icns` & Win `.ico` 统一为极简圆润猫猫头胶囊眼单色剪影（纯透明无外框底板）。
   - **硬件素材规范留底**：AtomS3R 21 态情绪与 15 态 4 列精灵表归档至 `firmware/assets/xiaoyuan_v2/`（全部 ≤ 4.63 KB、全帧严格位于 `y=20..102` 安全区，仅留底不编译不刷机）。
6. **30 天访问口令、云端版本管理器与“一源多薄壳”多端架构（云端已上线 `v0.1.6`/`v0.1.7`，工作树准备 `v0.2.0`）**：
   - 云端启用 `AI_WEB_ACCESS_PASSCODE`（30 天 `HttpOnly` Cookie + 5 分钟签名下载票据，覆盖工作台、下载与 `/api/voice/realtime` WS）及 `AI_RELEASE_UPLOAD_TOKEN`（保护版本上传与回滚），右上角「获取应用」进入 `/download` 下载页（Mac / Windows / Android APK 扫码）。
   - `v0.2.0` 工作树落地阶段 2A/2B：① **Android（`android/`）** 收敛为全屏 WebView 承载云端工作台 + 保留原生 `voice/`（16k/24k 音频流与锁屏前台保活）+ 30 天 Cookie 双向同步 + `window.XiaoyuanAndroid` 原生桥 + 端内检查更新（净删 ~8,100+ 行）；② **桌面端（`desktop_tauri/` + `desktop_node/sidecar.py`）** 迁移至 Tauri v2 Rust 薄壳（持久 `webview_storage`、原生系统托盘、全局快捷键 Quick Bar、原生更新对话框与 SHA-256 自更新）+ 独立无头 `xiaoyuan-node` sidecar（彻底剥离后端与 `pywebview` 依赖）；③ **CI（`.github/workflows/release-clients.yml`）** 切至 Tauri v2 构建并新增 `upload=false` 干跑开关。
   - **后续更新与发版规则（详见 [operations.md](docs/operations.md) 第 8 节）**：仅改网页/后端只需推 `main` + 云端跑 `release_from_git.sh`；改了桌面端或 `android/` 时，推 `main` 后可先用 `workflow_dispatch`（`upload=false`）干跑验证三端编译，再打 `v*` 标签推送自动构建并上传云端。

## 3. 待实机 / 待落地与暂缓事项

- **下一步近期事项（见 [roadmap](docs/roadmap.md)）**：
  - **桌面端开源精品化分阶段改造（S1、S2 代码与回归已完成，待 S2 手工实测与 S2b / S1b / S3a）**：详见 [desktop-polish-plan.md](docs/desktop-polish-plan.md)。S1（清理 `desktop_app/` 旧壳、版本号收口至 `tauri.conf.json` 与全仓库文档对齐）与 S2（语音电脑任务“边干边微调”及租约保留/失效规则）已于 2026-12-16 完成代码落地并通过 Mac 本地增量 Lint 与定向回归（S2 尚待 Mac 网页语音手工验收）；后续按阶段推进 S2b（本地快路径 + 多步连招 + `bocha-jev-v1` 三明治风控 + 安全加固）与 S1b（签名掉授权验证）→ S3a/S3b（HUD 迁入 Tauri + 确认前落点预览）→ S4（两段式让权与急停）→ S5（`guide` 指路模式）→ S6（本地隐私遮罩 + Fail-Closed 帧守卫）→ S7（无硬件 5 分钟上手）→ S8（语音与 HUD 分工）。
  - **提交推送、Actions 干跑验证与云端发布**：提交 `v0.2.0` 阶段 2A/2B 代码并双推 `main`，先以 `workflow_dispatch(upload=false)` 干跑验证 GitHub Actions 三端（macOS ARM64 Tauri v2 + sidecar、Windows x64 Tauri v2 + sidecar、Android Gradle 单测 + APK）100% 编绿，随后云端跑 `release_from_git.sh` 并打 `v0.2.0` 标签正式发版。
  - **三端真机验收**：复验 Tauri v2 桌面端重启保留 30 天 Cookie / Quick Bar / 托盘实时状态 / sidecar NDJSON 联动 / Windows 无黑框与自更新、Android WebView 零闪烁隐藏按钮 / Cookie 双向同步 / 原生语音面板与物理返回键 / 会话自动刷新、AtomS3R 硬件真机连续对话，以及云端每日独立自动备份定时任务与恢复校验。
- **用户明确暂缓**：云端语音回复整段随机卡顿暂不排查；固件新表情/动画实验暂不接入与重刷。

## 4. 接手操作边界

- **只读与授权边界**：文档同步不自动触发服务重启、云端部署、固件刷写或付费模型探测；相关操作按任务授权执行。
- **设备串口与硬件禁忌**：不要盲开 `COM3` 或执行 `esptool`（此前触发过 USB 复位与下载模式）；不擅自改动固件与 OTA 地址。
- **敏感信息红线**：`GET /api/devices` 含完整带 Key OTA 地址、`.env`、`desktop_nodes.json`、SSH 私钥、NVS 读回文件不得整包打印或推入 Git。
