"""Minimal light-only first-run pairing & permission check HTML for Xiaoyuan Desktop App."""
from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path

from .config import DesktopAppConfig

_AVATAR_PATH = Path(__file__).parent / "assets" / "workbench-avatar.svg"


@lru_cache(maxsize=1)
def _load_avatar_svg() -> str:
    if _AVATAR_PATH.is_file():
        return _AVATAR_PATH.read_text(encoding="utf-8").strip()
    return ""


def render_setup_html(cfg: DesktopAppConfig, perms: dict) -> str:
    init_data = json.dumps({
        "web_url": cfg.web_url,
        "has_token": cfg.is_paired,
        "default_mode": cfg.default_mode,
        "autostart": cfg.autostart,
        "perms": perms,
    }, ensure_ascii=False)
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>小圆桌面端 · 连接配置</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0; font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif;
      background: #F4F4F6; color: #1D1D1F; min-height: 100vh; display: flex; align-items: center; justify-content: center; padding: 24px;
    }}
    .card {{
      width: min(100%, 460px); background: #FFFFFF; border-radius: 22px; padding: 28px;
      box-shadow: 0 12px 32px -10px rgba(0,0,0,.12), 0 1px 3px rgba(0,0,0,.05);
      border: 1px solid rgba(0,0,0,.06); display: flex; flex-direction: column; gap: 18px;
    }}
    .head {{ display: flex; align-items: center; gap: 12px; }}
    .avatar {{
      width: 44px; height: 44px; background: transparent; border: 0; border-radius: 0;
      display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0;
    }}
    .avatar svg {{ width: 100%; height: 100%; display: block; }}
    h1 {{ margin: 0; font-size: 18px; font-weight: 600; }}
    .field {{ display: flex; flex-direction: column; gap: 6px; }}
    label {{ font-size: 12.5px; font-weight: 600; color: #6E6E73; }}
    input, select {{
      width: 100%; height: 38px; padding: 0 12px; border-radius: 12px; border: 1px solid rgba(0,0,0,.12);
      background: #F4F4F6; color: #1D1D1F; font: inherit; font-size: 13.5px; outline: none;
    }}
    input:focus, select:focus {{ border-color: #1D1D1F; background: #FFFFFF; }}
    .quick-row {{ display: flex; gap: 8px; }}
    .chip {{
      padding: 4px 10px; border-radius: 999px; border: 1px solid rgba(0,0,0,.10); background: #FFFFFF;
      font-size: 12px; color: #6E6E73; cursor: pointer;
    }}
    .chip:hover {{ color: #1D1D1F; border-color: rgba(0,0,0,.25); }}
    .perm-box {{
      border-radius: 14px; background: #F4F4F6; padding: 12px 14px; display: flex; flex-direction: column; gap: 8px;
    }}
    .perm-row {{ display: flex; align-items: center; justify-content: space-between; font-size: 13px; }}
    .ok {{ color: #16A34A; font-weight: 600; }}
    .miss {{ color: #D97706; font-weight: 600; }}
    .link-btn {{
      border: 1px solid rgba(0,0,0,.14); background: #FFFFFF; border-radius: 999px; padding: 3px 10px;
      font-size: 12px; cursor: pointer; color: #1D1D1F;
    }}
    .check-row {{ display: flex; align-items: center; gap: 8px; font-size: 13px; cursor: pointer; }}
    .check-row input {{ width: 16px; height: 16px; margin: 0; }}
    .actions {{ display: flex; gap: 10px; margin-top: 4px; }}
    .btn {{
      flex: 1; height: 40px; border-radius: 999px; border: 0; font: inherit; font-size: 13.5px; font-weight: 600; cursor: pointer;
    }}
    .btn.primary {{ background: #1D1D1F; color: #FFFFFF; }}
    .btn.primary:hover {{ opacity: .9; }}
    .btn.ghost {{ background: #ECECF0; color: #1D1D1F; flex: 0 0 auto; padding: 0 16px; }}
    .err {{ color: #DC2626; font-size: 12.5px; min-height: 18px; }}
  </style>
</head>
<body>
  <form class="card" id="setupForm">
    <div class="head">
      <span class="avatar" aria-hidden="true">{_load_avatar_svg()}</span>
      <div><h1>连接小圆工作台</h1></div>
    </div>

    <div class="field">
      <label for="webUrl">工作台地址</label>
      <input id="webUrl" type="url" required placeholder="https://ryan406.online/xiaoyuan/">
      <div class="quick-row">
        <button type="button" class="chip" id="useCloud">云端地址</button>
        <button type="button" class="chip" id="useLocal">本机调试 (8000)</button>
      </div>
    </div>

    <div class="field">
      <label for="token">配对令牌（粘贴一次永久保存）</label>
      <input id="token" type="password" autocomplete="off" placeholder="留空则仅打开网页，不启用本机操控">
    </div>

    <div class="field">
      <label for="mode">默认操控模式</label>
      <select id="mode">
        <option value="confirm">需确认（首次确认，10 分钟闲置回关）</option>
        <option value="off">关闭（手动开启后操控）</option>
        <option value="auto">自由操控（键鼠免问，终端命令仍确认）</option>
      </select>
    </div>

    <div class="perm-box" id="permBox" hidden>
      <div class="perm-row">
        <span>屏幕录制权限</span>
        <span id="permScreen"></span>
      </div>
      <div class="perm-row">
        <span>辅助功能权限</span>
        <span id="permAx"></span>
      </div>
    </div>

    <label class="check-row">
      <input id="autostart" type="checkbox">
      <span>开机自动启动并常驻托盘</span>
    </label>

    <div class="err" id="err"></div>

    <div class="actions">
      <button type="button" class="btn ghost" id="refreshPerm" hidden>刷新权限</button>
      <button type="submit" class="btn primary">保存并进入小圆</button>
    </div>
  </form>

  <script>
    const INIT = {init_data};
    const webUrl = document.getElementById('webUrl');
    const token = document.getElementById('token');
    const mode = document.getElementById('mode');
    const autostart = document.getElementById('autostart');
    const err = document.getElementById('err');

    webUrl.value = INIT.web_url || 'https://ryan406.online/xiaoyuan/';
    if (INIT.has_token) token.placeholder = '已保存令牌（留空保持不变，输入则覆盖）';
    mode.value = INIT.default_mode || 'confirm';
    autostart.checked = Boolean(INIT.autostart);

    document.getElementById('useCloud').addEventListener('click', () => {{ webUrl.value = 'https://ryan406.online/xiaoyuan/'; }});
    document.getElementById('useLocal').addEventListener('click', () => {{ webUrl.value = 'http://127.0.0.1:8000/'; }});

    function renderPerms(perms) {{
      if (!perms || perms.platform !== 'macos') return;
      document.getElementById('permBox').hidden = false;
      document.getElementById('refreshPerm').hidden = false;
      const setItem = (id, ok, kind) => {{
        const el = document.getElementById(id);
        if (ok) {{
          el.innerHTML = '<span class="ok">已授权</span>';
        }} else {{
          el.innerHTML = '<span class="miss">未授权 </span><button type="button" class="link-btn">去设置</button>';
          el.querySelector('button').addEventListener('click', () => window.pywebview?.api?.open_permission(kind));
        }}
      }};
      setItem('permScreen', perms.screen_recording, 'screen_recording');
      setItem('permAx', perms.accessibility, 'accessibility');
    }}
    renderPerms(INIT.perms);

    document.getElementById('refreshPerm').addEventListener('click', async () => {{
      if (!window.pywebview?.api?.check_permissions) return;
      const perms = await window.pywebview.api.check_permissions();
      renderPerms(perms);
    }});

    document.getElementById('setupForm').addEventListener('submit', async (e) => {{
      e.preventDefault();
      err.textContent = '';
      if (!window.pywebview?.api?.save_setup) {{
        err.textContent = '桌面桥接未就绪，请稍后重试。';
        return;
      }}
      const res = await window.pywebview.api.save_setup({{
        web_url: webUrl.value.trim(),
        token: token.value.trim(),
        default_mode: mode.value,
        autostart: autostart.checked,
      }});
      if (res && res.error) err.textContent = res.error;
    }});
  </script>
</body>
</html>
"""
