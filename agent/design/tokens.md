# 工作台浅色外观变量

更新：2026-12-19。以 [appearance.css](../../backend/app/appearance.css) 为准。`:root` 给出经典默认值，`data-appearance` 选择外观。主页面先载入 UIHub、组件和布局，再载入外观。下载与登录页仅加载共享外观和自身布局，页面内变量映射到同一组语义色。

| 外观 | 画布 | 卡片 | 主按钮底色 / 文字 | 卡片圆角 |
| --- | --- | --- | --- | --- |
| classic | #F6F4EE | #FFFFFF | #FBEA5A / #1C1B18 | 14px |
| island | #F4F4F6 | #FFFFFF | #1D1D1F / #FFFFFF | 22px |
| swiss | #F7F7F5 | #FFFFFF | #FF4D00 / #111111 | 2px |
| industrial | #EAE9E4 | #F7F6F2 | #111111 / #F7F6F2 | 12px |

- 画布和容器使用 `--paper`、`--surface`、`--surface-alt`，正文与说明使用 `--ink`、`--muted`。主操作使用 `--primary` 和 `--primary-text`。
- 工业仪表参考 [ELY 视觉规范](https://github.com/ELY-Open-Source/ELY-NSH-Components/blob/HEAD/docs/style-spec.md)，采用 1–2px 描边与无投影面板。朱橙 `#F74200` 用于状态和焦点，填充时配墨黑文字。
- 审批结果同时使用文字与色彩。头像保持透明，语音状态继续沿用原画布。外观预览色块在切换后仍展示各自的色板。
