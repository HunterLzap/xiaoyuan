"""PyInstaller build script for Xiaoyuan Desktop App (macOS ARM64 & Windows x64)."""
from __future__ import annotations

import argparse
from pathlib import Path
import platform
import plistlib
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
DESKTOP_DIR = ROOT / "desktop_app"
ASSETS_DIR = DESKTOP_DIR / "assets"


def main() -> int:
    parser = argparse.ArgumentParser(description="Build Xiaoyuan Desktop App binary & zip artifact")
    parser.add_argument("--version", default="0.1.0", help="Release version string")
    parser.add_argument("--out-dir", default=str(ROOT / "dist_release"), help="Output directory for zip artifact")
    args = parser.parse_args()

    sys_name = platform.system().lower()
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    dist_dir = ROOT / "dist"
    build_dir = ROOT / "build"

    ver = args.version.lstrip("v")
    version_file = DESKTOP_DIR / "version.py"
    original_version_text = version_file.read_text(encoding="utf-8") if version_file.is_file() else None
    synced_version_text = (
        '"""Single source of truth for Xiaoyuan Desktop App version."""\n'
        "from __future__ import annotations\n\n"
        f'APP_VERSION = "{ver}"\n'
    )

    data_sep = ":" if sys_name != "windows" else ";"
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--name", "Xiaoyuan",
        "--paths", str(ROOT),
        "--collect-submodules", "desktop_app",
        "--collect-submodules", "desktop_node",
        "--add-data", f"{ASSETS_DIR}{data_sep}desktop_app/assets",
        "--distpath", str(dist_dir),
        "--workpath", str(build_dir),
    ]
    if sys_name == "darwin":
        cmd.extend(["--icon", str(ASSETS_DIR / "app.icns"), "--osx-bundle-identifier", "com.xiaoyuan.desktop"])
    elif sys_name == "windows":
        cmd.extend(["--onefile", "--icon", str(ASSETS_DIR / "app.ico")])
    cmd.append(str(DESKTOP_DIR / "__main__.py"))

    try:
        # Ensure packaged runtime APP_VERSION always matches --version (prevents self-update loops).
        if original_version_text != synced_version_text:
            version_file.write_text(synced_version_text, encoding="utf-8")
        subprocess.run(cmd, cwd=str(ROOT), check=True)
    finally:
        if original_version_text is not None and version_file.read_text(encoding="utf-8") != original_version_text:
            version_file.write_text(original_version_text, encoding="utf-8")

    if sys_name == "darwin":
        app_bundle = dist_dir / "Xiaoyuan.app"
        plist_path = app_bundle / "Contents" / "Info.plist"
        if plist_path.is_file():
            with plist_path.open("rb") as fh:
                info = plistlib.load(fh)
            info["CFBundleIdentifier"] = "com.xiaoyuan.desktop"
            info["CFBundleShortVersionString"] = ver
            info["CFBundleVersion"] = ver
            info["NSMicrophoneUsageDescription"] = "小圆需要访问麦克风以进行实时语音对话。"
            info["NSAccessibilityUsageDescription"] = "小圆需要辅助功能权限以识别界面控件并执行授权后的鼠标键盘操作。"
            info["NSScreenCaptureUsageDescription"] = "小圆需要屏幕录制权限以查看当前窗口并辅助完成桌面任务。"
            with plist_path.open("wb") as fh:
                plistlib.dump(info, fh)
        # Re-sign after mutating Info.plist so Apple Silicon Gatekeeper never reports the bundle as damaged.
        subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(app_bundle)], check=True)
        zip_path = out_dir / f"xiaoyuan-{ver}-macos-arm64.zip"
        subprocess.run(["ditto", "-c", "-k", "--keepParent", str(app_bundle), str(zip_path)], check=True)
        print(f"Built {zip_path}")
    elif sys_name == "windows":
        exe_file = dist_dir / "Xiaoyuan.exe"
        zip_path = out_dir / f"xiaoyuan-{ver}-windows-x64.zip"
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(exe_file, arcname="Xiaoyuan.exe")
        print(f"Built {zip_path}")
    else:
        raise RuntimeError(f"Unsupported build platform: {sys_name}")

    shutil.rmtree(build_dir, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
