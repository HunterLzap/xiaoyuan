"""PyInstaller build helper for headless xiaoyuan-node sidecar (macOS ARM64 & Windows x64)."""
from __future__ import annotations

import argparse
from pathlib import Path
import platform
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
NODE_DIR = ROOT / "desktop_node"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build headless xiaoyuan-node sidecar binary")
    parser.add_argument(
        "--out-dir",
        default=str(ROOT / "desktop_tauri" / "sidecar_dist"),
        help="Output directory for xiaoyuan-node binary",
    )
    args = parser.parse_args(argv)

    sys_name = platform.system().lower()
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    build_dir = ROOT / "build_sidecar"

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--name", "xiaoyuan-node",
        "--paths", str(ROOT),
        "--collect-submodules", "desktop_node",
        "--distpath", str(out_dir),
        "--workpath", str(build_dir),
    ]
    if sys_name == "windows":
        # Keep console subsystem so stdin/stdout NDJSON pipes always work reliably;
        # sidecar.rs and overlay.py pass CREATE_NO_WINDOW (0x08000000) to prevent any console flash.
        cmd.extend(["--hidden-import", "tkinter"])
    cmd.append(str(NODE_DIR / "sidecar.py"))

    try:
        subprocess.run(cmd, cwd=str(ROOT), check=True)
    finally:
        shutil.rmtree(build_dir, ignore_errors=True)
        spec_file = ROOT / "xiaoyuan-node.spec"
        spec_file.unlink(missing_ok=True)

    binary = out_dir / ("xiaoyuan-node.exe" if sys_name == "windows" else "xiaoyuan-node")
    if not binary.is_file():
        raise RuntimeError(f"Sidecar binary was not created: {binary}")
    print(f"Built sidecar: {binary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
