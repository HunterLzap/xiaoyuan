"""CLI entry point for `python -m desktop_app`."""
from __future__ import annotations

import argparse
import logging
from pathlib import Path
import sys

from desktop_app.app import XiaoyuanDesktopApp
from desktop_app.config import DEFAULT_CONFIG_PATH


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description="小圆轻量桌面工作台客户端（macOS & Windows）")
    parser.add_argument("--url", default="", help="覆盖工作台地址（例如 https://ryan406.online/xiaoyuan/）")
    parser.add_argument("--local", action="store_true", help="快捷连接本机调试地址 http://127.0.0.1:8003/")
    parser.add_argument("--setup", action="store_true", help="启动时直接打开连接与权限配置页")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH), help="自定义配置文件路径")
    args = parser.parse_args(argv)

    url_override = "http://127.0.0.1:8003/" if args.local else (args.url.strip() or None)
    app = XiaoyuanDesktopApp(
        config_path=Path(args.config).expanduser(),
        web_url_override=url_override,
        force_setup=args.setup,
    )
    return app.run()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
