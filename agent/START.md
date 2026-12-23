# 当前工作入口

更新：2026-12-23。本文只维护当前状态快照与操作边界；历史演进与原始实跑记录见 [progress](docs/progress.md)。

## 1. 版本与环境位置

| 对象 | 当前状态 | 说明 |
| --- | --- | --- |
| 代码基线（`main` 工作树） | Mac 开发（基线 `bc5ecfb`，`v0.2.0` Phase 1 + Phase 2 与二轮代码复审收口已完成本地回归，待提交与 CI 干跑） | 已落地统一桌面授权网关、不可变原始观察与按步冻结目标、一次性审批状态机、线程级急停与防快速恢复复活旧线程、部分执行四态协议、受保护异步 SQLite 持锁写入与取消删除清理、非高敏微连招本地 AX/UIA 原目标复检、静音门帧时间戳与 Android `TurnSession`/WebView 校验、自定义规划模型出站校验、在线 SQLite 备份门禁、旧版 401/404 回滚兼容与 `ci.yml`；本地增量静态检查（`new=0`）、`node --check`、`bash -n` 与 9 套核心回归（139 passed + 8 subtests）全部通过，待提交推送、Actions 干跑、云端部署与三端真机实演 |
| 云端生产 | `47.112.16.195`（`https://ryan406.online/xiaoyuan/`） | `/opt/xiaodan/current` 挂载 `/opt/xiaodan/shared/{.env,data,logs,models}`，通过 `deploy/release_from_git.sh` 从只读镜像仓原子更新（已上线 `v0.1.6` 客户端分发与口令门禁，`v0.1.7` 后端与前端待推云发布） |
| Windows 端 | `E:\xiaodan`（`main` 跟踪 `origin/main`） | 保留本机 `.env`、`data/` 与虚拟环境，负责本地音频、Windows 节点与真机联调 |
| 硬件设备 | AtomS3R + Echo Base（已配对并接云） | 沿用现有固件（2.2.6 / `5ccb283` 基线），本阶段未修改或重刷固件 |

## 2. 已实现与已上线能力（2026-12-10）

1. **实时主线切换至百炼 `qwen-audio-3.1-realtime-flash`**：
   - 支持百炼 `voice-enrollment` 音色复刻并已成功复刻塔菲音色；顶层 `voice`、`pcm`、`fun-asr` 转写与 `output_text` 多轮对话修复已在网页端实测通过。
   - 启用百炼内置联网搜索（`enable_search` + `search_options.enable_source`），天气查询已合并进原生联网搜索（无独立默认城市配置，缺城市时由模型追问），云端实测金价与天气问答可用。
   - 候选工具 ≤ 5 时跳过额外加载，过滤内置 `web_search`/`get_weather` 防冲突，并针对短“这就去查”空口承诺自动追加一次续问。
2. **跨平台个人电脑操控与可信授权闭环（`v0.2.0` Phase 1 已本地实现并验证）**：
   - `desktop_node` 支持 `wss://ryan406.online/xiaoyuan/desktop/v1/` 直连云端，统一由桌端生成不可变 `observation_id` 与唯一连续 SoM 编号（`0..N-1`，≤70 项），服务端缓存最近 3 份不可变快照并禁止用新截屏重解析旧 `element_index`；非高敏微连招（`click → paste/type → return`）保留且在粘贴前与回车前执行本地 AX/UIA 原窗口+原控件复核，漂移即中断返回 `screen_changed`。
   - 隐私遮罩落实两级阻断（密码框/隐私窗口涂黑异常硬拒 `privacy_mask_failed` 绝不传原图；无窗口枚举或辅助功能权限默认拒传，仅配置显式允许时降级标记 `privacy_guard_status="unavailable"`）；macOS 构建期预编译 `desktop-uitree` 随 `.app` 签名打包，HUD 独立为 `--hud-worker` 子进程。
   - 统一桌面授权网关 `ToolGateway.authorize_desktop_action(...)` 覆盖对话、手动 `/api/tools/{name}/call`、语音快路径与审批执行（硬禁规则不可被 `confirmed=True` 绕过，自身确认气泡坐标防误点拦截 `self_approval_blocked`）；网页与桌面气泡审批统一走 `POST /api/approvals/{approval_id}/execute` 原子一次性执行（移除前端伪造 `"确认执行"` 消息，不撞语音 `409 session_busy`，定向回推不广播）。
   - 线程级急停 `ExecutionGuard`（`stop_flag` + `exec_epoch` + `exec_thread_lock`）、活跃操控态本机双击 `Esc` 急停、断线重连保持 `paused`、网页聊天停止与桌面操控停止分离并诚实反馈，以及统一四态执行协议（`not_run` / `completed` / `failed` / `uncertain_outcome`，断线在途写操作绝不伪报 `executed=False`）。
   - 托盘默认 `allow_shell=False`（提供持久化开关），保留历史 `confirm` 模式并提供「切换为自动护栏 / 逐次确认」切换项；`~/.xiaoyuan/` 与 `desktop_client.json` 纳入敏感路径禁读；自动记忆默认关闭。
3. **极简伴侣主界面与纯浅色外观系统**：
   - 2026-12-19 Windows 工作树已在经典、悬浮岛、瑞士网格之外新增工业仪表，默认仍为经典。工作台、下载页和登录页共享 `appearance.css`。静态目录已更新，未部署，浏览器显示待核对。
   - 顶栏精简为「侧栏开关 + 标题与 `···` 会话菜单（运行中右侧显示暂停接管与停止）」；左下角仅保留唯一一个「设置」按钮；空态移除示例提问按钮；底部输入栏仅留语音、输入框与发送按钮。
   - 「模型」「联网搜索」「设备」「记录（4 页签：对话历史左树右详轨迹 / 知识库 / 工具调用 / 异常）」保持极简结构。
4. **Mac/Windows 无窗口纯托盘小助手（已彻底清理 `desktop_tauri/` 重壳与旧 `desktop_app/`）**：
   - 收敛为 `desktop_node/tray.py`（依赖 `websockets` + `pillow` + `pystray`）：无窗口静默常驻，托盘菜单仅保留状态显示、打开小圆网页（调系统默认浏览器）、暂停/继续操控、一次性弹窗配对、开机自动启动（macOS LaunchAgent / Windows HKCU Run）与退出；保留高敏应用护栏（微信/飞书/钉钉/支付/邮件/钥匙串等在 `auto` 模式下自动降级强制确认）。
5. **全端视觉形象与图标统一替换（2026-12-11 本地浏览器与回归实测通过）**：
   - **工作台居中主形象**：本地集成零依赖 `@bot-avatar/core@0.1.1`（MIT，`backend/app/ui/bot-avatar/bot-avatar.js`）+ 512×512 无损 WebP 4 层大圆脸形象包 `backend/app/assets/xiaoyuan-pack.json`（37.7 KB），实现 WebGL 2.5D 立体转头、全页追眼、自然眨眼与点击轮播互动。
   - **网页语音模式动态形象**：接入与 AtomS3R 硬件 100% 同源的 15 态纯透明无框精灵表播放器（`backend/app/assets/hw_sprites/*.png`，12.5 FPS），说话保持稳定笑眼 + 小嘴平滑开合，异常改为柔和眨眼 + 闪烁 `!`，底部 `#voice-stage` 实时展示各状态文字。
   - **全端静态图标统一**：浏览器 Favicon、侧栏/语音左上角、对话消息头像、桌面壳配对页/悬浮条/macOS 菜单栏模板图标/Windows 托盘/Mac `.icns` & Win `.ico` 统一为极简圆润猫猫头胶囊眼单色剪影（纯透明无外框底板）。
   - **硬件素材规范留底**：AtomS3R 21 态情绪与 15 态 4 列精灵表归档至 `firmware/assets/xiaoyuan_v2/`（全部 ≤ 4.63 KB、全帧严格位于 `y=20..102` 安全区，仅留底不编译不刷机）。
6. **30 天访问口令、云端版本管理器与“一源多薄壳”多端架构（云端已上线 `v0.1.6`/`v0.1.7`，工作树准备 `v0.2.0`）**：
   - 云端启用 `AI_WEB_ACCESS_PASSCODE`（30 天 `HttpOnly` Cookie + 5 分钟签名下载票据，覆盖工作台、下载与 `/api/voice/realtime` WS）及 `AI_RELEASE_UPLOAD_TOKEN`（保护版本上传与回滚），右上角「获取应用」进入 `/download` 下载页（Mac / Windows / Android APK 扫码）。
   - `v0.2.0` 工作树落地：① **Android（`android/`）** 收敛为全屏 WebView 承载云端工作台 + 保留原生 `voice/`（16k/24k 音频流与锁屏前台保活）+ 30 天 Cookie 双向同步 + `window.XiaoyuanAndroid` 原生桥 + 端内检查更新（净删 ~8,100+ 行）；② **桌面端（`desktop_node/tray.py` + `desktop_node/build_tray.py`）** 清理全部桌面 WebView 壳与 Rust/Tauri 依赖，收敛为无窗口纯托盘小助手 + 浏览器网页工作台；③ **CI（`.github/workflows/release-clients.yml`）** 简化为纯 Python PyInstaller 构建双端托盘包 + Android APK，并支持 `upload=false` 干跑开关。
   - **后续更新与发版规则（详见 [operations.md](docs/operations.md) 第 8 节）**：仅改网页/后端只需推 `main` + 云端跑 `release_from_git.sh`；改了桌面端或 `android/` 时，推 `main` 后可先用 `workflow_dispatch`（`upload=false`）干跑验证三端编译，再打 `v*` 标签推送自动构建并上传云端。

## 3. 待实机 / 待落地与暂缓事项

- **下一步近期事项（见 [roadmap](docs/roadmap.md)）**：
  - **语音电脑任务“边干边微调”（S2 代码与回归已完成）**：待 Mac 网页语音手工验收。
  - **提交推送、Actions 干跑验证与云端发布**：提交 `v0.2.0` 代码并双推 `main`，先以 `workflow_dispatch(upload=false)` 干跑验证 GitHub Actions 三端（macOS ARM64 纯托盘包、Windows x64 纯托盘包、Android Gradle 单测 + APK）100% 编绿，随后云端跑 `release_from_git.sh` 并打 `v0.2.0` 标签正式发版。
  - **三端真机验收与云端回滚演练（v0.2.0 放行前）**：复验 Mac 打包态（`XiaoyuanTray.app` 预编译 `desktop-uitree` / `--hud-worker` 截屏无 HUD / 双击 `Esc` 急停 / 重连保持暂停 / 气泡「允许」真执行）、Windows 正式包（无黑框 / 默认关 Shell 与开关 / `SendInput` 校验 / 急停与气泡审批）、Android APK 真机（证书指纹一致与覆盖升级 / WebView 麦克风源隔离 / 连按语音无串台）、云端部署（`assistant.caddy` `X-Real-IP` / `/internal/ready` 与一次人工注入失败自动回滚演练），以及云端每日独立自动备份定时任务与恢复校验。
- **用户明确暂缓**：云端语音回复整段随机卡顿暂不排查；固件新表情/动画实验暂不接入与重刷。

## 4. 接手操作边界

- **只读与授权边界**：文档同步不自动触发服务重启、云端部署、固件刷写或付费模型探测；相关操作按任务授权执行。
- **设备串口与硬件禁忌**：不要盲开 `COM3` 或执行 `esptool`（此前触发过 USB 复位与下载模式）；不擅自改动固件与 OTA 地址。
- **敏感信息红线**：`GET /api/devices` 含完整带 Key OTA 地址、`.env`、`desktop_nodes.json`、SSH 私钥、NVS 读回文件不得整包打印或推入 Git。
