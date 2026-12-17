# Desktop Node（个人电脑托盘助手：Windows & macOS）

极简无窗口系统托盘助手，后台静默运行 `desktop_node`，彻底告别手动开终端挂命令；所有对话与管理交互统一在系统默认浏览器中打开云端网页完成。

## 安装依赖（Windows 与 macOS 通用）

```bash
pip install -r desktop_node/requirements-node.txt
```

## 托盘模式启动（推荐）

```bash
python3 -m desktop_node.tray
```

- 首次配对：点击托盘菜单的 **「配对连接...」**，在弹出的系统输入框中粘贴网页端复制的配对密钥或连接命令，确定后永久保存于 `~/.xiaoyuan/desktop_client.json` 并自动连接（只需输入一次，后续开机自动重连）。
- 也可在首次启动时直接带参数保存配对信息：
  ```bash
  python3 -m desktop_node.tray --server "https://ryan406.online/xiaoyuan/" --token "你的Token"
  ```
- 托盘菜单仅保留必要操作：**状态显示 / 打开小圆网页 / 暂停或继续操控 / 配对连接（已配对后显示重新配对） / 开机自动启动 / 退出**。

> macOS 首次截屏或键鼠操控时，请在 `系统设置 -> 隐私与安全性` 中开启「录屏与系统录音」和「辅助功能」权限。

## 纯命令行模式（可选）

```bash
python3 -m desktop_node --server "wss://ryan406.online/xiaoyuan/desktop/v1/" --token "页面中生成的Token"
```

可选安全参数：
- `--no-shell`：禁用终端命令执行
- `--no-gui`：禁用鼠标与键盘操控
