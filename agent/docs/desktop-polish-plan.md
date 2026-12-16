# 桌面端开源精品化分阶段执行计划（S1 → S8）

更新：2026-12-16。状态：**已由用户审批定稿；S1 已完成，S2 代码与本地回归已完成（待手工语音实测），待继续推进 S1b / S3a → S8**。

> **定位与总方向**：长期自用 + 开源精品。**不接入 DSH 运行时，不在本地多养一个 Agent；Python sidecar 继续负责跨平台底层驱动；所有画在屏幕上的元素（HUD、指路高亮框、急停快捷键）统一收进 Tauri 壳。**
>
> **新会话接手顺序**：每次开新会话执行某个阶段时，依次读 [AGENTS.md](../../AGENTS.md) → [START.md](../START.md) → 本文对应阶段 → 该阶段列出的源码文件。每阶段独立交付、独立验证，不做越界改动。

---

## 一、已定稿的全局口径（跨阶段统一遵循）

| 维度 | 最终口径 |
|---|---|
| 租约时长与文档一致性 | 保留代码现有的 **10 分钟滑动窗口**（`tool_gateway.py` 中 `DESKTOP_CONFIRM_WINDOW_SECONDS = 600.0`，与决策 D48 一致）；在 S1 中一次性清理 `AGENTS.md`、`prd.md` 等残留的“3 分钟”和 `desktop_app` 旧描述，确保全仓库文档零冲突 |
| 边干边微调（S2）租约规则 | 补充指令仍在当前已授权范围时保留普通租约；一旦切换到其他敏感应用或完全换了新任务，租约失效并重新走确认 |
| Tauri 构建与验证方式（S3–S8） | **不在 Mac 本机安装 Rust 工具链**（节省磁盘空间）；所有 Tauri / 客户端改动均通过推送分支触发 GitHub Actions `workflow_dispatch(upload=false)` 干跑编译，下载产物实测 |
| HUD 归属与极简视觉 | AI 操作电脑时的屏幕描边、状态胶囊、指路高亮框**全部保留并统一迁入 Tauri 壳**（日常打开 Xiaoyuan 桌面 App 全程可见；仅开发者纯命令行直跑 `python -m desktop_node` 不弹 HUD，只在终端打日志）。沿用现有浅色/灰阶克制风格 + **暖琥珀金强调色**，不写解释性小字，不暴露坐标、协议、模型名等底层技术词 |
| 动鼠标让权与恢复（S4） | **两段式智能暂停 + 组合键急停**：动鼠标立刻暂停；短接管（≤ 10 秒）后键鼠连续空闲 **5 秒**自动重新截屏并继续；长接管（> 10 秒）升级为锁定暂停，等用户喊“继续”或点“继续”再恢复；急停用 Mac `⌃⌥Esc` / Windows `Ctrl+Alt+Esc`，不劫持单键 `Esc`，不申请 macOS“输入监控”权限（S4a 先实测 `HIDIdleTime` 免权限表现，不达标则 Mac 端降级为纯手动恢复） |
| 指路模式入口（S5） | 新增第 4 档操控模式 `guide`（只读：仅暴露截图、控件树和 `desktop_point`，隐藏全部写操作工具，免确认） |
| 桌面端驱动架构（路线 A） | 保持 **Tauri v2（UI/HUD/托盘/快捷键）+ Python Sidecar（截屏/控件树/键鼠）**，暂不重写底层驱动到 Rust，优先把体验与风控跑稳；未来仅在需要 1–2fps 持续视频流或极致减包时再逐模块下沉 Rust |
| 指令协议与提速（S2b） | 保持 **Tool Call 统一管道**（不切纯文本逐行流式协议），通过「本地零模型快路径（滚动/翻页/刷新/切标签等）」+「单次多步连招数组」获取提速收益，无缝复用 `tool_gateway.py` 确认与审计闭环 |
| 决策模型风控（S2b） | 以**三明治结构**可插拔接入 Token Dance **`bocha-jev-v1`**（纯文本输入、平均延迟 ~934ms、协议 `POST https://tokendance.space/gateway/typesafe/v1/systemone`）：0ms 规则快路径 → 仅对规则拿不准的中间态写操作喂入「前台应用 + 窗口标题 + 目标控件名 + 动作参数」判细粒度 `risk`（不做看图快检）→ 规则底线（Floor：敏感按钮名、带 `\n` 输入、终端命令强制确认/拦截）+ 超时自动降级回现有规则；不介入普通日常对话回合 |
| 通用工程红线 | 不接 DSH 运行时；普通对话不新增每轮必走的规划模型请求（`bocha-jev-v1` 仅在电脑操控中间态按需触发且带超时降级）；不造模拟 API/假数据/影子环境；不改塔菲音色和音频链；凭证文件硬拦截不变；未经授权不 commit/push/部署、不刷固件、不改设备地址；每阶段收尾如实区分“代码已实现 / 静态检查通过 / AI 实际运行确认 / 用户现场确认”写入 [progress.md](progress.md) |

---

## 二、现状基线（2026-12-16 源码核实）

| 事实 | 代码位置 | 对计划的影响 |
|---|---|---|
| Tauri v2 薄壳约 2,190 行，与 sidecar 走 NDJSON（`state/pong` 事件；`set_mode/set_paused/abort/reload/stop/ping` 命令） | `desktop_tauri/src-tauri/src/{lib,sidecar}.rs`、`desktop_node/sidecar.py` | S3 直接复用该通道，仅加一种 `hud` 事件 |
| `desktop_app/`（pywebview 旧壳）CI 已不打包，但 `package_release.py` 仍同步 `desktop_app/version.py`；`tests/test_desktop_app.py`、`tests/test_releases_and_auth.py` 仍引用它；部分图标源在 `desktop_app/assets/` | 见 S1 | 先迁走版本号单一来源、图标和测试引用再删目录 |
| Mac HUD 和 SoM 原生标注**在用户本机现场用 `swiftc` 编译**，无 Xcode CLI 工具的用户会静默失效；Windows HUD 是另一套 Tk | `desktop_node/overlay.py#L185`、`som.py#L297` | S3 彻底消除 `swiftc` 与双套维护负担 |
| 现有 HUD 用天蓝描边、文案带坐标（`click (x, y)`） | `overlay.py`、`client.py::_describe_rpc_for_hud` | S3 一并改为暖琥珀金与极简状态文案 |
| 电脑任务进行中，非“停止”类插话会中止任务并只拿新这句话重开，同时 `revoke_all_desktop_leases()` | `backend/app/realtime.py#L759-L767`、`#L975-L1000` | S2 改造点 |
| 租约实际为 10 分钟滑动窗口（`600.0` 秒），敏感应用按 `sensitive_leases[family]` 独立授权 | `backend/app/tool_gateway.py#L197-L294` | S1 对齐文档，S2 按规则保留/失效 |
| Mac 包采用 ad-hoc 签名（`codesign --sign -`） | `desktop_tauri/package_release.py#L72` | 每次更新可能掉系统授权，S1b 先验证 |
| 网页语音（`voice.js`）、Tauri 麦克风权限声明（`Info.plist`）、全局快捷键插件已就位 | `backend/app/voice.js`、`desktop_tauri/src-tauri/Info.plist`、`lib.rs#L287` | S7 重在验证与 5 分钟上手路径，不重写 |

---

## 三、阶段总览与依赖

```mermaid
flowchart LR
  S1["S1 清理旧壳与文档对齐"] --> S1b["S1b 签名授权验证"]
  S1 --> S2["S2 边干边微调"]
  S2 --> S2b["S2b 快路径与 bocha-jev-v1 风控"]
  S1b --> S3a["S3a HUD 前置验证 Mac"]
  S3a --> S3b["S3b HUD 正式迁移"]
  S3b --> S4a["S4a 让权与急停验证"]
  S4a --> S4b["S4b 两段式让权与急停"]
  S3b --> S5["S5 指路模式 guide"]
  S4b --> S4c["S4c Windows 前台与UIA"]
  S3b --> S6["S6 本地隐私遮罩"]
  S1b --> S7a["S7a 麦克风与上手验证"]
  S7a --> S7b["S7b 无硬件上手路径"]
  S3b --> S8["S8 语音与HUD分工"]
  S5 --> S8
```

| 阶段 | 单次会话主题 | 平台 | 需用户授权的动作 |
|---|---|---|---|
| **S1**（已完成） | 清理 `desktop_app/` 旧壳 + 全项目文档零冲突对齐 | Mac | 已完成本地验证（待统一 commit/push） |
| **S1b** | ad-hoc 签名跨版本掉授权验证 | Mac | 推分支 + 两次 Actions 干跑 |
| **S2**（本地回归已通过，待手工语音实测） | 边干边微调 + 租约保留/失效规则 | Mac（纯后端） | 云端部署（按需） |
| **S2b** | 本地零模型快路径 + 多步连招 + `bocha-jev-v1` 三明治风控 + 安全加固 | Mac（纯后端 + sidecar） | 云端部署（按需） |
| **S3a** | HUD 前置验证：Mac 最小透明穿透窗口 | Mac | 推分支 + Actions 干跑 |
| **S3b** | HUD 正式迁入 Tauri，删除 Swift / Tk 与 `swiftc` 现场编译 | Mac 白天，Win 晚上复验 | 推分支 + Actions 干跑 |
| **S4a** | 光标轮询 / 系统空闲计时 / 急停键前置验证 | Mac + Win | Actions 干跑（仅快捷键项） |
| **S4b** | 两段式“人动鼠标让权” + 全局急停实现 | Mac + Win | Actions 干跑 |
| **S4c** | Windows 抢前台优化（UIA 原生能力） | Windows | — |
| **S5** | “只指路、不代点”模式（第 4 档 `guide`） | Mac 白天，Win 晚上复验 | 云端部署 + Actions 干跑 |
| **S6** | 本地隐私遮罩 / 窗口黑名单 | Mac + Win | Actions 干跑 |
| **S7a** | WebView 麦克风 / 本地地址 / OpenAI 路径前置验证 | Mac + Win | — |
| **S7b** | 无硬件 5 分钟上手路径与中英文 README | Mac | Actions 干跑 |
| **S8** | 语音与 HUD 双通道分工（仅限电脑任务回合） | Mac | 云端部署 + Actions 干跑 |

---

## 四、各阶段详细设计

### S1　清理 `desktop_app/` 旧壳与文档对齐

**1. 目标与边界**
- **只做**：删除 pywebview 旧壳目录，迁走仍被依赖的版本号单一来源、图标资源与测试引用；一次性对齐全仓库活跃文档里的 `desktop_app` 残留与“3 分钟 → 10 分钟滑动租约”口径。
- **不动**：`desktop_node/`、`desktop_tauri/` 运行逻辑，`DesktopNodeController`（sidecar 在用）；历史文档（`agent/docs/progress.md`、`agent/archive/`）原样保留。

**2. 涉及文件与关键设计**
- `[DELETE]` `desktop_app/` 整个目录（约 2,000 行）与 `tests/test_desktop_app.py`。
- `[MODIFY]` `desktop_tauri/package_release.py`：删除同步 `desktop_app/version.py` 的步骤。版本号单一来源定为 `desktop_tauri/src-tauri/tauri.conf.json`（`Cargo.toml` 由脚本同步；确认 Rust 的 `APP_VERSION` 来自 `CARGO_PKG_VERSION`）。
- `[MODIFY]` `tests/test_releases_and_auth.py`：移除 `from desktop_app.updater import is_newer` 及对应断言（已由 `updater.rs::is_newer` 替代）。
- `[MODIFY]` `desktop_node/client.py#L266`：更新 docstring，移除 `desktop_app` 表述。
- **图标资产核对**：用 `rg` 核对 `desktop_tauri/src-tauri/icons/` 与 `backend/app/assets/`，将 `desktop_app/assets/` 中仍被引用或作为源图的资产（如 `macos-tray-Template.png`、`master.svg`）迁至对应目录后再删除旧目录。
- **文档零冲突对齐**：同步更新 `AGENTS.md`、`agent/docs/prd.md`、`agent/docs/operations.md`、`agent/docs/architecture.md`、`agent/design/assets.md`、`agent/START.md`，消除所有 `desktop_app` 现行引用和旧“3 分钟租约”表述。

**3. 前置验证与避坑点**
- 删前先跑 `rg -n "desktop_app" --glob '!agent/archive/**' --glob '!agent/docs/progress.md'` 逐一清点；删后再跑确认归零。
- 跑 `rg -n "3 分钟|3分钟" AGENTS.md agent/START.md agent/docs/ --glob '!agent/docs/progress.md'` 确认归零。
- 复核 `.github/workflows/release-clients.yml` 无任何 `desktop_app` 引用。

**4. 依赖**：无。

**5. 验收标准**
- `.venv/bin/python scripts/lint_incremental.py` 通过。
- `.venv/bin/pytest tests/test_releases_and_auth.py tests/test_desktop_bridge.py -v` 通过（无关的历史失败在 `progress.md` 注明，不混淆）。
- `python desktop_tauri/package_release.py --help` 正常；在临时副本验证 `sync_version("0.2.1")` 仅更新 `tauri.conf.json` 与 `Cargo.toml` 后还原。
- 上述两条 `rg` 检查结果均为 0。

---

### S1b　ad-hoc 签名会不会掉授权（验证阶段，原则上不改代码）

**1. 目标与边界**
- **只做**：实测 Mac 覆盖安装新版本后，“辅助功能”和“录屏”权限会不会失效，决定后续版本是否需要固定签名证书。
- **不动**：业务代码。仅在确认掉授权且用户选定方案后再修改 `package_release.py`。

**2. 涉及文件与关键设计**
- 通过 `workflow_dispatch(upload=false)` 连续干跑两次（版本号 `0.2.1-test1`、`0.2.1-test2`），下载两份 macOS 产物。
- 若确认掉授权，采用**免费固定自签名代码签名证书**（存 GitHub Secrets，绝不购买付费 Developer ID），让 macOS 按证书身份而非构建哈希识别 App；过渡期如覆盖升级掉授权则重装并用 `tccutil reset` 清理旧授权记录。当前优先推进 Mac 端，Windows 与 Android 暂缓。

**3. 前置验证与避坑点**
- 核对 `--deep` 签名后 App 与内嵌 `xiaoyuan-node` sidecar 的签名身份一致。

**4. 依赖**：S1 完成；需授权推送分支与触发 Actions。

**5. 验收标准**
- 安装 test1 → 系统设置授权 → 权限自检通过且截屏成功 → 覆盖安装 test2 → 不重授权直接复测权限自检与截屏。
- 结论记入 `progress.md`：不掉则直接过关；掉授权则附方案请用户拍板并复验。

---

### S2　从“喊停”升级为“边干边微调”（2026-12-16 代码与本地回归已通过，待手工语音实测）

**1. 目标与边界**
- **只做**：电脑任务进行中，用户插话时：
  - 停止类短指令：沿用“彻底取消”（撤租约、停任务、关 HUD）。
  - 其他插话：中止当前步骤，将“原任务 + 已完成步骤 + 用户补充”交给新一轮规划续跑。
  - 租约：补充仍在当前已授权范围内保留 10 分钟普通租约；切换其他敏感应用或换了新任务则租约失效并重新确认。
- **不动**：`_is_abort_task_intent` 词表、实时模型本身、文字聊天通道（`main.py` 文字回合本阶段不改）、10 分钟滑动窗口时长。

**2. 涉及文件与关键设计**
- `[MODIFY]` `backend/app/realtime.py`
  - `_abort_running_tasks(self, *, revoke_leases: bool = True)`：微调分支传 `False`，其他调用方保持默认 `True`。
  - `_start_desktop_delegation` 保存 `self._delegation_goal`。
  - `interrupted_delegation` 分支（`#L761-L767`）：中止前基于 `self.tool_context.summaries()` 拼出精简上下文（原任务 + 最多 6 条已完成步骤摘要 + 用户补充）再启动新一轮规划。
- `[MODIFY]` `backend/app/tool_gateway.py`（`SideEffectConfirmationStore`）
  - `suspend_general_lease(session_id)`：把 `desktop_lease_until` 暂存到 `steer_lease_until` 并将当前值清零（在模型声明关系前保守冻结，不新增独立分类模型请求）。
  - `resolve_steer(session_id, relation)`：`continue` 恢复普通租约；`new` 丢弃暂存并清空 `sensitive_leases`。
  - `sensitive_leases` 冻结期间不动：切换到其他敏感应用时本就因该应用类别无授权而强制重新确认。
- `[MODIFY]` `backend/app/desktop_tools.py`、`backend/app/tool_dialogue.py`
  - 新增仅在微调回合暴露的只读工具 `desktop_task_scope({"relation": "continue" | "new"})`，不入 `DESKTOP_LEASE_TOOLS`。
  - 规划提示词要求先判断关系并与第一步动作并行调用；执行器在同一批调用中优先处理 `desktop_task_scope`。

```mermaid
sequenceDiagram
  participant U as 用户
  participant RT as realtime.py
  participant CS as 确认存储
  participant P as 电脑规划模型
  U->>RT: 任务进行中插话（非停止词）
  RT->>RT: 记录原任务 + 已完成步骤
  RT->>RT: 中止当前步骤（不撤销租约）
  RT->>CS: 冻结普通租约
  RT->>P: 原任务 / 已完成 / 用户补充
  P->>RT: desktop_task_scope(continue) + 下一步动作
  RT->>CS: 恢复普通租约
  RT->>RT: 执行下一步（敏感应用仍按类别确认）
```

**3. 前置验证与避坑点**
- 中止动作进行中时沿用 `_abort_seq` 防漏发点击；步骤摘要仅收录实际执行完成的步骤。
- 动手前先读 `_begin_new_turn`，确认被中断的回合不会在 `session.messages` 中产生重复的原任务记录。
- 长度 ≤ 2 字插话继续忽略（保留现有 `#L762` 防噪）。

**4. 依赖**：S1（代码独立，可与 S1b 并行）。

**5. 验收标准**
- `.venv/bin/python scripts/lint_incremental.py`
- `.venv/bin/pytest tests/test_realtime_failures.py -v`
- `.venv/bin/pytest tests/test_desktop_bridge.py -k "lease or sensitive" -v`
- 补 2 条定向回归用例：① 声明 `continue` 后普通租约有效；② 声明 `new` 或未声明时写操作重新确认。
- 手工验证（Mac 网页语音）：① 备忘录新建任务确认托管后中途插话改标题 → 续跑且不重弹确认；② 中途改口“算了，打开计算器”→ 重新确认；③ 中途说“停”→ 彻底取消。

---

### S2b　电脑操控提速（快路径 + 多步连招）与 `bocha-jev-v1` 三明治风控

**1. 目标与边界**
- **只做**：
  1. **本地零模型快路径**：高频单步指令（往下/上滚、翻页、15 秒内“再来一点/再滚一点”、刷新、返回、前进、新标签页、查找、撤销、放大/缩小、打开应用）在进视觉大模型前直接转成确定性动作，仍走统一安全门控；浏览器快捷键限定**仅当前台为已知浏览器**时生效；含复合意图连词（如“打开设置并切换…”）放行给大模型。
  2. **单次多步连招（Batch Actions）**：保持 Tool Call 统一管道，支持 `desktop_gui_action` 一次提交有序动作数组（如“点击输入框 → 输入文字 → 按回车”），后端逐条过安全门控与中断检查执行。
  3. **`bocha-jev-v1` 三明治决策门控**（可开关，配置在服务端 `.env` / 设置项，默认可关闭或按需开启）：
     - **Fast Path（0ms）**：显然安全的只读/常规导航直接放行；显然高危（终端危险命令、带 `\n` 输入、删除快捷键）直接规则拦截或强制确认，不调决策模型。
     - **中间态决策**：仅对规则拿不准的写操作，调用 Token Dance `bocha-jev-v1`（纯文本输入：前台应用 + 窗口标题 + 目标控件文本 + 动作参数，平均 ~934ms，协议 `POST https://tokendance.space/gateway/typesafe/v1/systemone`）做细粒度 `risk` 打分（如在普通浏览器里点付款/删库精准拦住，在微信里仅翻页免重复弹窗）；因模型为纯文本，不做看图类 `needs_replan` / `step_done` 判定。
     - **规则底线（Floor）+ 超时降级**：目标控件名含敏感词（发送/删除/提交/支付）或命中硬规则时，低风险分永不覆盖强制确认；`bocha-jev-v1` 超时或异常时自动降级回现有规则，不阻塞任务。
  4. **安全加固细节**：① `type` 含换行符 `\n` 强制确认（防聊天框/表单误发送）；② 规划提示词显式声明屏幕文字、AX 控件标签与转写均属不可信数据防 Prompt Injection；③ `desktop_node` 单机独占执行锁（macOS `flock` / Windows `msvcrt.locking`），防多实例抢键鼠或终端自启第二操控进程。
- **不动**：日常语音/文字普通对话路径（零新增模型调用）；塔菲音色与音频链；不切纯文本逐行流式协议；不改 10 分钟滑动租约时长。

**2. 涉及文件与关键设计**
- `[NEW]` `backend/app/desktop_instant.py`：中英文高频单步快路径匹配器（滚动/翻页/15s 重复记忆/浏览器快捷键/撤销/打开应用），严格排除复合指令。
- `[NEW]` `backend/app/desktop_decider.py`：Token Dance `bocha-jev-v1` 客户端封装（遵循实测确认的 API 端点与鉴权，带严格超时如 1.5s 与自动降级）。
- `[MODIFY]` `backend/app/tool_gateway.py`：在现有敏感应用/关键词规则上叠加三明治门控（Fast Path → `bocha-jev-v1` `risk` → Floor 兜底），并将含 `\n` 的文本输入纳入强制确认。
- `[MODIFY]` `backend/app/desktop_tools.py`、`backend/app/tool_dialogue.py`、`backend/app/realtime.py`：接入快路径前置拦截、多步 `actions` 批量执行与中途 `needs_replan/step_done` 快检，补齐防 Prompt Injection 提示词。
- `[MODIFY]` `desktop_node/client.py`：新增单机独占执行锁（`flock` / `msvcrt.locking`）。

**3. 前置验证与避坑点**
- **接口契约已核实**：Token Dance `bocha-jev-v1` 为纯文本输入（`文本 → 文本`，平均延迟 ~934ms），端点 `POST https://tokendance.space/gateway/typesafe/v1/systemone`，`Authorization: Bearer <API_KEY>`，请求体 `{"model": "bocha-jev-v1", "state": ..., "questions": {...}}`；因单次耗时近 1 秒，必须严格守住 0ms Fast Path（高频导航/滚动不调用）与短超时降级（如 2.5s 超时即退回本地规则）。
- 浏览器快捷键（`⌘R`/`⌘[`/`⌘T`/`⌘F` 等）必须校验当前前台应用属于已知浏览器集合，防止在编辑器/终端里误触。
- 多步连招遇到某一步需确认或被用户插话/暂停中断时，必须立刻停在当前步并汇报已完成步数，绝不继续盲发后续步骤。

**4. 依赖**：S2（纯后端 + Python sidecar，与 S3a/S3b 解耦可并行）。

**5. 验收标准**
- `.venv/bin/python scripts/lint_incremental.py`
- `.venv/bin/pytest tests/test_desktop_bridge.py tests/test_realtime_failures.py -v`
- 补定向回归用例：① 快路径命中滚动/浏览器刷新（0 模型调用）且非浏览器不触发浏览器快捷键、复合句放行给大模型；② 含 `\n` 的 `type` 强制确认；③ `bocha-jev-v1` 返回高风险拦截、返回低风险但不覆盖 Floor 底线、超时自动降级回现有规则；④ 多步连招中途触发确认或中止时正确截断。
- 手工实测（Mac）：① 说“往下滚一点”“再来一点”体感 < 500ms 响应；② 开启 `bocha-jev-v1` 后测试普通浏览器高风险按钮拦截与超慢/断网自动降级。

---

### S3a　HUD 前置验证：Mac 最小透明穿透窗口

**1. 目标与边界**
- **只做**：在临时验证分支的 `desktop_tauri` 中添加最小 `hud` 窗口和托盘“HUD 测试”入口，通过 **GitHub Actions `upload=false` 干跑**打 Mac 包，下载实测 7 项核心指标。
- **不动**：`overlay.py`、`client.py` 与 sidecar 协议。
- **关卡**：任一硬指标不通过则停下来汇报方案，**不开始 S3b**。

**2. 涉及文件与关键设计**
- `[NEW]` `desktop_tauri/src-tauri/src/hud.rs`：透明、无边框、置顶、不进任务栏、不可获焦点、`visible_on_all_workspaces(true)`、`set_ignore_cursor_events(true)`；经 `ns_window()` 设置全屏辅助层级和 `sharingType = none` 防截屏。
- `[NEW]` `desktop_tauri/ui/hud.html`：暖琥珀金细描边 + 极简灰阶状态胶囊 + 已知逻辑坐标测试框。
- `[MODIFY]` `tauri.conf.json`（`app.macOSPrivateApi: true`）、`Cargo.toml`（`macos-private-api` feature + macOS 最小 `objc2` 依赖）、`capabilities/default.json`（`windows` 加入 `"hud"`）。
- 为省去 Actions 反复等待，一次性把 7 项自检入口做全再推一次干跑。

**3. 前置验证与避坑点（逐项留痕）**

| # | 验证项 | 方法 |
|---|---|---|
| 1 | 透明无白底/黑底 | 目视 |
| 2 | 鼠标完全穿透 | 点击 HUD 下方的 Finder 图标 |
| 3 | **不抢输入焦点** | TextEdit 打字期间触发 HUD，字仍进 TextEdit |
| 4 | 覆盖全屏应用 | Safari 全屏后触发 |
| 5 | 跨桌面空间显示 | 切换 Space 仍可见 |
| 6 | **不进入发给模型的截图** | HUD 显示时调用截屏查看成图；若 `sharingType = none` 仍被 `screencapture` 截入，记录并采用备选方案（截屏前临时隐藏 HUD ~100ms） |
| 7 | Retina 逻辑点坐标准确 | 核对已知控件位置与测试框对齐 |
| 8 | 多显示器现象 | 记录主屏覆盖表现，副屏策略在 S3b 定案 |

**4. 依赖**：S1b 已出结论；需授权推分支触发 Actions 干跑。

**5. 验收标准**
- Actions `upload=false` 编绿，下载 Mac 包逐项实测 1–7 并将本地截图证据（`output/`，不入 Git）与结论写入 `progress.md`。

---

### S3b　HUD 正式迁入 Tauri，删除 Swift / Tk

**1. 目标与边界**
- **只做**：HUD 渲染全部迁至 Tauri；sidecar 改为发 `hud` NDJSON 事件；删除 `overlay.py` 内 Swift / Tk 双套实现；收敛 HUD 极简文案；移除 `som.py` 的 Mac `swiftc` 现场编译。
- **不动**：截图、键鼠操控、控件树核心驱动逻辑与云端协议。

**2. 涉及文件与关键设计**
- **NDJSON 事件**（sidecar → Tauri，不新增命令）：
  ```json
  {"event":"hud","op":"status","label":"正在操作","tone":"active"}
  {"event":"hud","op":"status","label":"已暂停","tone":"paused"}
  {"event":"hud","op":"point","rect":[x,y,w,h],"label":"点这里","ttl_ms":8000}
  {"event":"hud","op":"hide"}
  ```
  `rect` 统一采用主屏逻辑点坐标，由 sidecar 换算。
- `[MODIFY]` `desktop_node/overlay.py`：精简为约 60 行的 `HudChannel`，保持 `show / schedule_hide / hide / close` 接口，内部只调用注入的 `emit`（纯命令行直跑 `python -m desktop_node` 时 `emit` 为空，仅输出终端日志）。
- `[MODIFY]` `desktop_node/sidecar.py`：把 `self.emit` 注入 `run_node(..., hud_emit=...)`。
- `[MODIFY]` `desktop_node/client.py::_describe_rpc_for_hud`：极简文案，**删掉坐标、字数与技术词**（`正在查看屏幕 / 正在打开 / 正在点击 / 正在输入 / 正在操作 / 正在滚动 / 正在执行 / 已暂停`）；**确认前落点预览**：当某步点击/操作触发 `confirm` 等待用户确认时，先通过 `hud op=point` 在目标控件/坐标上亮起暖琥珀金预览框，让用户看清“到底要点哪里”再决定是否确认。
- `[MODIFY]` `desktop_tauri/src-tauri/src/sidecar.rs`：转发 `hud` 事件至 `hud.rs`；监听 sidecar 退出/异常自动发 `hide` 防画面残留。
- `[MODIFY]` `hud.rs` / `hud.html`：删除 S3a 调试菜单，接入真实事件；Windows 补 `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)`（Win10 2004+）。
- `[MODIFY]` `desktop_node/som.py`：Mac 统一使用现有 PIL 标注路径，删除 `_ensure_macos_som_bin`（先对比 PIL 与 Swift 标注清晰度，不足先微调字体/描边）。

**3. 前置验证与避坑点**
- 按 S3a 第 6 项结论落地防截屏方案。
- Windows 晚上通过 Actions 干跑包复验：透明、穿透、不抢焦点、不进截图、高 DPI 对齐。

**4. 依赖**：S3a 通过；需授权推分支触发 Actions 干跑。

**5. 验收标准**
- `.venv/bin/python scripts/lint_incremental.py`
- `.venv/bin/pytest tests/test_desktop_bridge.py -v`（按新文案更新 `test_desktop_node_hud_description_and_handle_request`）
- `rg -n "swiftc|tkinter" desktop_node` 为 0。
- Actions `upload=false` Mac / Windows 双端编绿。
- Mac & Windows 手工实测：开 Xiaoyuan App → 语音执行桌面操作 → 暖琥珀金描边与极简状态正常出现、结束后约 4.5s 自动消失、暂停显示“已暂停”、强杀 sidecar 后 HUD 立即消失。

---

### S4a　让权与急停：前置验证（不改生产代码）

**1. 目标与边界**
- **只做**：用 scratch 临时脚本实测光标轮询、系统空闲计时（免“输入监控”权限能否感知打字）和急停组合键冲突，结论记入 `progress.md`。
- **不动**：任何业务代码。

**2. 验证内容**
1. **光标轮询区分自发点击**：脚本用驱动同源 API（Mac `CGEventPost` / Win `SendInput`）移动点击 `(x, y)`，每 100ms 读光标位置（Mac `CGEventGetLocation` / Win `GetCursorPos`），确认自发移动吻合、人手移动偏离 > 8 逻辑点；核对 Retina 与 Windows DPI 坐标一致性。
2. **系统空闲计时（两段式自动恢复的关键前提）**：
   - Windows：调用 `user32.GetLastInputInfo`，验证物理键盘与鼠标均重置空闲计时且零额外权限。
   - macOS：读取 `IOHIDSystem` `HIDIdleTime`（不申请“输入监控”权限），实测：**① 物理打字是否重置 `HIDIdleTime`；② AI 自发 `CGEventPost` 是否会重置它**。若未授“输入监控”时打字不重置，记录并在 S4b 降级为纯手动恢复，绝不加输入监控权限。
3. **急停组合键不冲突**：验证 Mac `⌃⌥Esc`、Windows `Ctrl+Alt+Esc` 可注册且在全屏应用、浏览器、编辑器中均可触发。
4. **轮询开销**：仅活跃窗口期 100ms 轮询，确认 CPU 占用可忽略。

**3. 避坑点**：空闲态（最近 15 秒无操作、已暂停、或模式为 `off`）不启动轮询。

**4. 依赖**：S3b。

**5. 验收标准**：4 项均有明确实测结论；第 2 项结论决定 S4b 是启用两段式自动恢复还是降级为纯手动恢复。

---

### S4b　两段式“人动鼠标让权” + 全局急停

**1. 目标与边界**
- **只做**：
  - **人动鼠标立刻暂停**，走现有暂停链路（本地 → 云端 `paused`，HUD 显示状态）。
  - **两段式恢复**（若 S4a 验证系统空闲计时满足免权限感知打字）：
    - **短接管（持续操作 ≤ 10 秒）**：键鼠连续空闲 **5 秒**（HUD 胶囊显示极简倒计时如 `已暂停 · 5s`）→ 先重新截屏看最新画面，再**自动继续**（不盲点旧坐标）。
    - **长接管（持续操作 > 10 秒）**：升级为 **锁定暂停**（HUD 显示 `已暂停`），不再自动恢复，等用户喊“继续”或在托盘/网页点“继续”。
    - 倒计时中喊“继续”立刻恢复；喊“停”或按急停键彻底中止。
  - **全局急停组合键**（Mac `⌃⌥Esc` / Win `Ctrl+Alt+Esc`）→ 走现有 `abort` 链路（切 `off`、撤租约、关 HUD）。
- **不动**：不申请 macOS“输入监控”权限；不劫持单键 `Esc`。

**2. 涉及文件与关键设计**
- `[NEW]` `desktop_node/takeover.py`（约 120 行）：`TakeoverWatcher(adapter, controller, hud)`，负责活跃期光标偏移监控与两段式空闲状态机（`active → soft_paused(countdown) → locked_paused / auto_resume`）。
- `[MODIFY]` `desktop_node/platform_base.py` / `platform_macos.py` / `platform_windows.py`：新增 `cursor_position() -> tuple[float, float]` 和 `system_idle_seconds() -> float | None`。
- `[MODIFY]` `desktop_node/client.py`：执行 `gui_action` 后同步期望光标；自动恢复时通知云端基于新截屏继续。
- `[MODIFY]` `desktop_tauri/src-tauri/src/lib.rs`：注册急停组合键触发 `sidecar.abort()`。
- 复核 `request_abort` 链路确保云端触发 `revoke_all_desktop_leases()`，缺环补齐。

**3. 避坑点**
- `move` 类动作更新期望光标；`focus_window`、`type_text` 期间同样开启监控，人动鼠标立刻让权。
- 自动恢复前必须基于最新截图规划，避免短接管期间画面变化造成误点。

**4. 依赖**：S4a 结论。

**5. 验收标准**
- `.venv/bin/python scripts/lint_incremental.py`
- `.venv/bin/pytest tests/test_desktop_bridge.py -v`
- 补 2 条定向用例：① 期望光标 ≠ 实际光标触发暂停；② 短接管空闲 5s 自动恢复、操作超 10s 升级锁定暂停不自动恢复。
- Mac / Windows 手工实测：① 操作中随手挪鼠标点一下松手 → 立刻暂停并倒计时 → 5 秒后看新画面自动继续；② 持续操作/打字超 10 秒 → 升级锁定暂停不再抢鼠，喊/点“继续”恢复；③ 按急停组合键 → 立即中止、HUD 消失、再发写指令需重确认。

---

### S4c　Windows 抢前台优化（UIA 原生能力）

**1. 目标与边界**
- **只做**：Windows 优先用官方 UIA 减少 `SetForegroundWindow` 抢前台：
  - 聚焦窗口先试 `IUIAutomationElement::SetFocus()` / `WindowPattern`，失败回退现有逻辑。
  - 目标命中支持 `InvokePattern` 的控件时直接 Invoke，不动鼠标。
- **不动**：Mac 端（`AXPress` 留作可选项）；不使用绕过系统前台锁的非官方技巧。

**2. 涉及文件与关键设计**
- `[MODIFY]` `desktop_node/platform_windows.py`、`ui_tree.py`：在 `build_som_boxes` 保留本次截图有效的“SoM 编号 → UIA 元素引用”短期缓存。
- `[MODIFY]` `desktop_node/client.py`、`backend/app/desktop_tools.py`：`desktop_gui_action` 增加可选 `mark` 参数，命中有效 UIA 控件时走原生 Invoke，否则回退坐标点击。

**3. 避坑点**：微信、飞书控件树质量差，大多仍会回退坐标点击；本阶段主要提升标准 Win32 / UWP 应用体验。

**4. 依赖**：S4b。

**5. 验收标准**
- lint 与 `.venv/bin/pytest tests/test_desktop_bridge.py -v` 通过。
- Windows 手工实测：记事本 / 系统设置 / 资源管理器标准按钮不抢前台、不动鼠标即可触发；微信正常回退坐标点击。

---

### S5　“只指路、不代点”模式（第 4 档 `guide`）

**1. 目标与边界**
- **只做**：新增第 4 档只读操控模式 `guide` 与只读工具 `desktop_point`，在真实屏幕上画高亮框 + 极简提示（≤ 8 字）；用户完成后说“好了/下一步”，模型重截屏指下一步。
- **不动**：键鼠驱动；不做自动检测用户是否点击。

**2. 涉及文件与关键设计**
- `[MODIFY]` `backend/app/desktop_tools.py`：新增 `desktop_point({"mark": int | null, "x": int | null, "y": int | null, "label": str ≤ 8 字})`，只读权限，免确认。
- `[MODIFY]` `backend/app/desktop.py`：新增 RPC `point`；`VALID_MODES` 扩为 `off | guide | confirm | auto`。`guide` 模式只暴露截图、控件树和 `desktop_point`，隐藏全部写操作工具。同步更新 `POST /api/desktop/mode`、托盘（`tray.rs`）和网页底栏操控权限胶囊（`app.js` / `app.html`）。
- `[MODIFY]` `desktop_node/client.py`：统一实现“截图坐标/SoM 框 → 主屏逻辑点”换算函数，处理 `point` 发 `hud op=point`。
- `[MODIFY]` `desktop_tauri/ui/hud.html`：暖琥珀金高亮框 + ≤ 8 字胶囊，`ttl_ms` 到期淡出。
- `[MODIFY]` `backend/app/tool_dialogue.py`：指路模式提示词——每次只指一步、提示 ≤ 8 字、等用户说“好了”继续。

**3. 避坑点**：Retina 2x 与 Windows DPI 缩放的坐标换算统一收敛在 sidecar 一处，云端只传截图坐标或 SoM 编号。

**4. 依赖**：S3b。

**5. 验收标准**
- lint、`node --check backend/app/app.js`；`.venv/bin/pytest tests/test_desktop_bridge.py tests/test_realtime_failures.py -v`。
- 补 1 条定向用例：`guide` 模式下不暴露任何写操作工具。
- Mac / Windows 手工实测：切到 `guide` → 说“教我在系统设置里打开蓝牙”→ 屏幕准确框选并给短提示、鼠标不动、不弹确认 → 说“好了”→ 框出下一步。

---

### S6　本地隐私遮罩 / 窗口黑名单

**1. 目标与边界**
- **只做**：**在本地、截图编码上传前**把黑名单应用窗口涂黑；控件树跳过黑名单窗口；落点在黑名单窗口内的操作直接拒绝；可选白名单模式（仅允许截取列出应用）。
- **不动**：云端敏感应用确认名单（`tool_gateway.py`），两份名单语义独立（“需确认” ≠ “不可见”）。

**2. 涉及文件与关键设计**
- sidecar 本地配置（`desktop_node/sidecar.py::load_sidecar_config`）：
  ```json
  "privacy": {
    "mode": "blocklist",
    "apps": ["1Password", "Bitwarden", "钥匙串访问", "Keychain Access"],
    "title_keywords": ["银行", "网上银行", "Bank"]
  }
  ```
  默认名单仅含密码管理器与钥匙串，**不含微信、飞书**。
- `[MODIFY]` `desktop_node/platform_base.py`：新增 `visible_windows() -> list[{app, title, rect}]` 与 `apply_privacy_mask(pil_image, windows, policy, scale)`。
- `[MODIFY]` `platform_macos.py`（`CGWindowListCopyWindowInfo`，复用录屏权限）、`platform_windows.py`（`EnumWindows` + `GetWindowRect` + 进程名）。
- `[MODIFY]` `desktop_node/client.py`：`screenshot` 与操作后截图编码前遮罩；`ui_tree.py` 跳过黑名单窗口；`gui_action` 命中黑名单窗口返回 `privacy_blocked`；SoM 编号框避开遮罩区；**Fail-Closed 帧守卫**：白名单（单应用隐私）模式下校验窗口外像素非黑比例（> 0.5% 即判定遮罩漏光或窗口刚变化，直接丢帧熔断并提示重试，宁可停步不泄露）。
- `[MODIFY]` `desktop_tauri/ui/setup.html`：二级设置区提供“不让查看的应用”列表编辑，不加多余说明小字。
- 网页标签页仅按窗口标题关键字匹配，该限制写入 README 隐私说明。

**3. 避坑点**：窗口被部分遮挡时按整块外框涂黑（宁多勿漏）；复用 S5 坐标换算函数。

**4. 依赖**：S3b、S5。

**5. 验收标准**
- lint；`.venv/bin/pytest tests/test_desktop_bridge.py -v`。
- 补 1 条定向用例：`apply_privacy_mask` 正确涂黑区域且 SoM 框不落入遮罩区。
- 手工实测：打开 1Password（或钥匙串访问）和含“银行”标题的网页 → 让助手“看看屏幕上有什么”→ 截图对应块全黑、回答不提及其内容；让它点击时明确拒绝。

---

### S7a　无硬件体验：前置验证（不改或极少改代码）

**1. 目标与边界**
- **只做**：实测 Tauri 主窗口网页语音麦克风权限、本地后端配对与 OpenAI Realtime 路径可行性。
- **不动**：`voice.js` 核心业务逻辑。

**2. 验证内容**

| # | 项目 | Mac | Windows |
|---|---|---|---|
| 1 | Tauri 主窗口加载云端 HTTPS 工作台，`getUserMedia` 弹权限并录音 | ✓ | ✓ |
| 2 | 主窗口加载 `http://127.0.0.1:<端口>` 本地后端，`getUserMedia` 是否可用 | ✓ | ✓ |
| 3 | 配对页填本地地址，sidecar 能否连上（`http` → `ws` 推导） | ✓ | ✓ |
| 4 | 全局快捷键能否 `emit_to("main", ...)` 控制主窗口开始/结束录音 | ✓ | ✓ |
| 5 | 仅配 OpenAI Realtime（不配百炼）跑通 1 轮网页语音 | ✓ | — |

**3. 避坑点**：WebView 媒体权限随 Tauri/wry 版本变化，以实测为准；第 5 项涉及付费调用，仅测 1 轮。

**4. 依赖**：S1b。

**5. 验收标准**：5 项实测结论写入 `progress.md`；第 1、3 项不过则暂停汇报。

---

### S7b　无硬件 5 分钟上手路径

**1. 目标与边界**
- **只做**：让无硬件开源用户从 clone 到跑通“语音/文字 → 助手 → 电脑操控”：一条命令启动本地后端、桌面壳支持本地地址、全局按住说话快捷键、语音打字混输、中英文 README 快速上手。
- **不动**：不做模拟后端/假数据；不改塔菲音色与音频链。

**2. 涉及文件与关键设计**
- `[NEW]` `scripts/quickstart.sh`（与 `scripts/quickstart.ps1`）：创建项目内 `.venv`、装依赖、从 `.env.example` 生成 `.env`（绝不覆盖已有 `.env` 或 `data/`）、提示填 Key 并启动后端。
- `[MODIFY]` `desktop_tauri/ui/setup.html` + `config.rs`：按 S7a 结论放开 `http://127.0.0.1` / `localhost`。
- `[MODIFY]` `desktop_tauri/src-tauri/src/lib.rs` + `backend/app/voice.js`：全局按住说话快捷键 → `emit_to("main", "ptt", {down})` → `voice.js` 仅在 `window.__TAURI__` 存在时监听。
- `[MODIFY]` `README.md`、`agent/docs/operations.md`：补百炼 + OpenAI Realtime 双路径快速上手、隐私遮罩说明与 30 秒演示 GIF 占位（GIF 由用户录制）。

**3. 避坑点**：`.env.example` 不得含真实密钥；不破坏已有配置和历史数据。

**4. 依赖**：S7a；建议在 S3b 之后。

**5. 验收标准**
- `node --check backend/app/voice.js`、lint 通过。
- 全新 clone 目录按 README 走一遍：5 分钟内电脑麦克风跑通语音回复、按住说话与打字混输可用、配对本地后端完成一次需确认的电脑操作。

---

### S8　语音与 HUD 双通道分工（仅限电脑任务回合）

**1. 目标与边界**
- **只做**：仅在电脑任务回合里，语音只播报简短状态和确认（≤ 1 句，离屏也能听懂）；进度、待操作位置（复用 S5 高亮框）和较长结果放到 HUD 卡片自动淡出；网页工作台保留完整文字。
- **不动**：普通对话回合（实时模型语音直出）；音色与音频链；不新增模型请求。

**2. 涉及文件与关键设计**
- 动手前先读 `realtime.py::_run_desktop_planner_turn` 收尾逻辑，确认规划结果如何转交实时模型播报。
- `[MODIFY]` `backend/app/tool_dialogue.py`：规划模型最终输出拆为 `{"speak": "简短播报", "detail": "完整摘要"}`；未按格式输出时直接整段播报。
- `[MODIFY]` `backend/app/desktop.py`、`desktop_node/client.py`：新增只读 RPC `hud_card` → `hud op=card`（`ttl_ms` 按字数算，最长 12 秒）。
- `[MODIFY]` `desktop_tauri/ui/hud.html`：卡片最多显示 3 行、超出截断，不加装饰文字。
- 确认环节：语音简短确认，HUD 同步高亮待操作位置。

**3. 避坑点**：硬件远距离使用时看不到屏幕，`speak` 严禁说“详情见屏幕”。

**4. 依赖**：S3b、S5。

**5. 验收标准**
- lint；`.venv/bin/pytest tests/test_realtime_failures.py tests/test_desktop_bridge.py -v`。
- 手工实测（硬件或网页语音）：让助手“在备忘录写三百字周报”→ 语音只播一句短结果 → HUD 卡片展示摘要并淡出 → 网页展示完整文字；确认环节语音简短且屏幕高亮位置。
