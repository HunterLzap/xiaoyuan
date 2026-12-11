"""Minimal floating Quick Bar HTML for Xiaoyuan Desktop App (Option+Space / Alt+Space)."""
from __future__ import annotations


from functools import lru_cache
from pathlib import Path

_AVATAR_PATH = Path(__file__).parent / "assets" / "avatar-small.svg"


@lru_cache(maxsize=1)
def _load_avatar_svg() -> str:
    if _AVATAR_PATH.is_file():
        return _AVATAR_PATH.read_text(encoding="utf-8").strip()
    return ""


def render_quickbar_html() -> str:
    avatar_svg = _load_avatar_svg()
    return """<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <title>小圆快捷条</title>
  <style>
    * { box-sizing: border-box; }
    html, body {
      margin: 0; padding: 0; height: 100%; overflow: hidden;
      font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif;
      background: #FFFFFF; color: #1D1D1F;
    }
    .bar {
      height: 100%; display: flex; align-items: center; gap: 10px; padding: 0 14px;
      border: 1px solid rgba(0,0,0,.10); border-radius: 18px;
      background: #FFFFFF;
    }
    .avatar {
      width: 30px; height: 30px; background: transparent; border: 0; border-radius: 0;
      display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0;
    }
    .avatar svg { width: 100%; height: 100%; display: block; }
    input {
      flex: 1; min-width: 0; border: 0; outline: none; background: transparent;
      font: inherit; font-size: 15px; color: #1D1D1F;
    }
    input::placeholder { color: #98989D; }
    .btn {
      height: 32px; padding: 0 12px; border-radius: 999px; border: 1px solid rgba(0,0,0,.10);
      background: #F4F4F6; color: #1D1D1F; font: inherit; font-size: 12.5px; font-weight: 500;
      cursor: pointer; flex-shrink: 0;
    }
    .btn:hover { background: #E9E9EE; }
    .btn.primary { background: #1D1D1F; color: #FFFFFF; border-color: transparent; }
  </style>
</head>
<body>
  <form class="bar" id="qbForm">
    <span class="avatar" aria-hidden="true">__AVATAR_SVG__</span>
    <input id="qbInput" type="text" autocomplete="off" autofocus placeholder="告诉小圆要做什么…（Enter 发送，Esc 隐藏）">
    <button type="button" class="btn" id="qbExpand" title="展开主窗口">↗</button>
    <button type="submit" class="btn primary">发送</button>
  </form>
  <script>
    const input = document.getElementById('qbInput');
    document.getElementById('qbForm').addEventListener('submit', async (e) => {
      e.preventDefault();
      const text = input.value.trim();
      if (!text) return;
      input.value = '';
      await window.pywebview?.api?.quickbar_submit(text);
    });
    document.getElementById('qbExpand').addEventListener('click', () => {
      window.pywebview?.api?.quickbar_expand();
    });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        window.pywebview?.api?.quickbar_hide();
      }
    });
    window.focusQuickbar = () => { input.focus(); input.select(); };
  </script>
</body>
</html>
""".replace("__AVATAR_SVG__", avatar_svg)
