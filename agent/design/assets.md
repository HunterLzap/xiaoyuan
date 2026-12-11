# 视觉与音频资源规范

更新：2026-12-11。

## 1. 「小圆」全端统一视觉形象（蜜桃珊瑚粉 · 梨子发卡）

- **来源与授权**：用户原创自绘矢量母版（2026-12-11 导入自 `/Users/ryan/Downloads/asset`），项目自用，全端由单一矢量母版派生。
- **透明与无底板规范**：所有软件端图标与头像均为纯透明底（`alpha=0`），**严禁加圆框/方框底板或外描边**；在纯浅色三套外观（`classic` / `island` / `swiss`）下直接透底渲染。
- **核心色板**：主发 `#FF8AA8`、发暗 `#E06B8B`、肤色 `#FFE4D1`、瞳色 `#5B2340`、腮红 `#FFA6B8`、梨子发卡 `#F4E059` / 绿叶 `#48B868` / 蒂 `#7A4E33`。

| 端与落位 | 仓库路径 | 规格与实测体积 | 接入状态 |
| --- | --- | --- | --- |
| 浏览器 Favicon & Apple Touch | `backend/app/assets/favicon.ico`、`avatar-small.svg`、`workbench-avatar@2x.png` | `.ico`（33.1 KB 多尺寸透明）、`.svg`（2.0 KB `64×64`）、`@2x.png`（10.0 KB `128×128`） | 已接入 `main.py`（`/favicon.ico` 与 `/assets/*`）及 `app.html` |
| 工作台左上角（30px）、语音模式左上角（24px）与 macOS 菜单栏 | `backend/app/assets/brand-silhouette.svg`、`desktop_app/assets/macos-tray-Template.png` / `@2x.png` | 极简圆润猫猫头单色剪影 + 镂空大胶囊眼（纯 `evenodd` 矢量，无外框底板，自动适配深浅菜单栏） | 已接入 `app.html` 与 `desktop_app/tray.py` |
| 新建对话空态主形象（112px） | `backend/app/ui/bot-avatar/bot-avatar.js`（`@bot-avatar/core@0.1.1`，MIT）+ `backend/app/assets/xiaoyuan-pack.json`（37.7 KB，512×512 无损 WebP 4 层大圆脸版） | 零依赖本地 WebGL 2.5D 转头追眼组件，大圆脸占主导/露下巴/轻盈蜜桃粉短发+梨子发卡，内置 `nod`/`happy`/`shake`/`blink` + `greet` 点击互动，纯透明无黑底 | 已生成并浏览器实测通过 |
| 网页实时语音动态形象（168px 透明无框） | `backend/app/assets/hw_sprites/*.png`（15 态透明副本，12.5 FPS） | 与 AtomS3R 硬件 15 态全对齐，已抠透黑底并适配浅色底提示点，`speaking` 为笑眼不动+小嘴平滑开合、`error` 为柔和眨眼+闪烁 `!`；底部 `#voice-stage` 实时显示当前连接/聆听/识别/思考/合成/播报/异常文字状态 | 已接入 `app.html`、`app.css`、`app.js`、`voice.js` |
| 全端静态品牌与桌面图标（Favicon / 侧栏 / 消息头像 / 托盘 / Dock） | `backend/app/assets/{brand-silhouette,avatar-small,workbench-avatar}.svg`、`favicon.ico`、`desktop_app/assets/{macos-tray-Template*,win-tray-*,app.icns,app.ico}` | 全部统一为极简圆润猫猫头 + 胶囊眼单色剪影（纯透明无外框底板） | 已全端统一接入 |
| 桌面壳配对页（44px）与 `⌥+Space` 悬浮条（30px） | `desktop_app/assets/workbench-avatar.svg`、`avatar-small.svg` | 纯透明无底板内联 SVG | 已接入 `desktop_app/setup_ui.py`、`quickbar.py` |
| 桌面壳菜单栏 / 托盘图标 | `desktop_app/assets/macos-tray-Template.png`（`18×18`）/ `@2x.png`（`36×36`）；`win-tray-32.png` / `win-tray-64.png` | macOS 纯黑模板图标（`setTemplate_(True)` 自动适配深浅菜单栏）；Win 64×64 透明底 + 右下角状态圆点 | 已接入 `desktop_app/tray.py` |
| Mac Dock / 应用打包图标 | `desktop_app/assets/app.icns`（73.7 KB，16–1024 @1x/@2x 透明）、`app.ico`（33.1 KB）、`master.svg` | macOS 运行期通过 `NSApplication.setApplicationIconImage_` 设置 Dock 图标，打包 `.app`/`.exe` 直接复用 | 已接入 `desktop_app/app.py` 并留底供打包 |
| AtomS3R 128×128 硬件素材（留底） | `firmware/assets/xiaoyuan_v2/`（`emotions_21/` + `animations_15/` + `README.md`） | 21 情绪（`32×32` ≤ 1 KB、`64×64` ≤ 1.2 KB）+ 15 状态 4 列精灵表（`512×384` / `512×512`，12.5 FPS `frame_ms=80`，纯黑底 `#000000`，索引色 **2.70–4.63 KB/张**，全帧严格位于 `y=20..102` 安全区）。**固件接入注意**：精灵帧带 `#000000` 黑底，后续固件渲染时须仅裁剪绘制 `y=20..104` 区域、启用 `#000000` 色键透明，或保证先绘精灵再绘顶部时间（`y=0..18`）与底部状态文字（`y=106..128`），避免黑底遮挡时钟 | **仅规范留底，未编译、未刷写、未操作串口** |

## 2. 其他既有运行与媒体资产

- 通用功能按钮图标仍沿用 `backend/app/app.html` 内联 SVG symbol，主题颜色来自 CSS。
- 本地语音模型、LICENSE、tokens、lexicon、espeak 等配套资源属于运行资源，不属于网页静态目录；保持现有目录。
- 已有三个 Kokoro WAV 及配套 JSON 在 `output/speech/`，既有检查截图也在项目内输出或缓存位置；不把带私人信息的截图嵌入公共文档。
- 已有塔菲复刻音色、唤醒资源及旧像素素材须保留；`firmware/assets/xiaoyuan_v2/` 及历史动画源码仅作留底，不因资源存在自动接入或刷写。当前实际配置与暂停事项以 [START](../START.md) 为准。
- 三张参考截图（助手 Skill 页、API 管理页、文档知识库页）仅作信息架构参考，不导入为产品资产。

## 3. 新增资源的要求

1. 记录用途、来源、许可证、适配尺寸/格式和实际验证，不以“网上可下载”当作可使用授权。
2. 优先复用已有 SVG；确需图片时保持项目内受控路径，未使用的候选不下载，不生成多个重复版本。
3. 设备图片与表情需按当前固件资源机制及 128×128 屏幕核对，不能将图片放入网页就宣称设备已支持。
4. TTS 音色标签要包含来源，避免混淆 Kokoro、edge-tts 和小智预设；试听标明文本、语速、格式与耗时。
5. 原始用户录音、聊天导出、接入地址和控制台截图可能含隐私，不能进入示例、公开资产或 Git。
6. 聊天内容仅长期保留文字，原始和合成音频只作必要处理/播放缓存，按实际生命周期释放，不进入普通日志或长期备份。
