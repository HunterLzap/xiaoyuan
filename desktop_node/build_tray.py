"""PyInstaller packaging helper for Xiaoyuan minimal tray companion (macOS ARM64 & Windows x64)."""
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
NODE_DIR = ROOT / "desktop_node"
ASSETS_DIR = NODE_DIR / "assets"
MACOS_UITREE_TARGET = "arm64-apple-macos13.0"


def _prebuild_macos_uitree(build_dir: Path) -> Path:
    """Pre-compile the macOS Swift AXUIElement helper for bundling into XiaoyuanTray.app."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from desktop_node.ui_tree import compile_macos_uitree_binary

    out_bin = build_dir / "prebuilt" / "desktop-uitree"
    return compile_macos_uitree_binary(out_bin, target=MACOS_UITREE_TARGET)


def _prebuild_macos_voice_capsule(build_dir: Path) -> Path:
    """Pre-compile the macOS Swift NSPanel+WKWebView voice capsule for bundling into XiaoyuanTray.app."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from desktop_node.voice_capsule import compile_macos_voice_capsule_binary

    out_bin = build_dir / "prebuilt" / "desktop-voice-capsule"
    return compile_macos_voice_capsule_binary(out_bin, target=MACOS_UITREE_TARGET)


def _prebuild_windows_voice_capsule(build_dir: Path) -> Path:
    """Pre-compile the Windows WinForms+WebView2 voice capsule folder for bundling into XiaoyuanTray.exe."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from desktop_node.voice_capsule import compile_windows_voice_capsule_binary

    out_dir = build_dir / "prebuilt" / "win_capsule"
    compile_windows_voice_capsule_binary(out_dir)
    return out_dir


def _zip_directory(src_dir: Path, zip_path: Path) -> None:
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for item in sorted(src_dir.rglob("*")):
            if item.is_file():
                zf.write(item, item.relative_to(src_dir.parent))


def _zip_file(src_file: Path, zip_path: Path) -> None:
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(src_file, src_file.name)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build Xiaoyuan minimal tray release package")
    parser.add_argument("--version", default="0.2.0", help="Release version string")
    parser.add_argument("--out-dir", default=str(ROOT / "dist_release"), help="Output directory for release zip")
    args = parser.parse_args(argv)

    version = args.version.strip().lstrip("v") or "0.2.0"
    sys_name = platform.system().lower()
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    build_dir = ROOT / "build_tray"
    dist_dir = ROOT / "dist_tray"
    shutil.rmtree(build_dir, ignore_errors=True)
    shutil.rmtree(dist_dir, ignore_errors=True)

    data_sep = ";" if sys_name == "windows" else ":"
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--paths",
        str(ROOT),
        "--collect-submodules",
        "desktop_node",
        "--collect-data",
        "certifi",
        "--add-data",
        f"{ASSETS_DIR}{data_sep}desktop_node/assets",
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(build_dir),
    ]

    prebuilt_uitree: Path | None = None
    prebuilt_capsule: Path | None = None
    if sys_name == "darwin":
        prebuilt_uitree = _prebuild_macos_uitree(build_dir)
        prebuilt_capsule = _prebuild_macos_voice_capsule(build_dir)
        icon = ASSETS_DIR / "icon.icns"
        cmd.extend([
            "--onedir",
            "--name",
            "XiaoyuanTray",
            "--osx-bundle-identifier",
            "com.xiaoyuan.tray",
            "--add-binary",
            f"{prebuilt_uitree}{data_sep}desktop_node/bin",
            "--add-binary",
            f"{prebuilt_capsule}{data_sep}desktop_node/bin",
        ])
        if icon.is_file():
            cmd.extend(["--icon", str(icon)])
    elif sys_name == "windows":
        win_capsule_dir = _prebuild_windows_voice_capsule(build_dir)
        icon = ASSETS_DIR / "icon.ico"
        cmd.extend([
            "--onefile",
            "--name",
            "XiaoyuanTray",
            "--add-data",
            f"{win_capsule_dir}{data_sep}desktop_node/bin/win_capsule",
        ])
        if icon.is_file():
            cmd.extend(["--icon", str(icon)])
    else:
        cmd.extend(["--onefile", "--name", "xiaoyuan-tray"])

    cmd.append(str(NODE_DIR / "tray.py"))

    try:
        subprocess.run(cmd, cwd=str(ROOT), check=True)
        if sys_name == "darwin":
            app_bundle = dist_dir / "XiaoyuanTray.app"
            if not app_bundle.is_dir():
                raise RuntimeError(f"macOS app bundle was not created: {app_bundle}")
            if prebuilt_uitree is not None and prebuilt_uitree.is_file():
                bundled_macos_bin = app_bundle / "Contents" / "MacOS" / "desktop-uitree"
                shutil.copy2(prebuilt_uitree, bundled_macos_bin)
                bundled_macos_bin.chmod(0o755)
                subprocess.run(["codesign", "--force", "--sign", "-", str(bundled_macos_bin)], check=True)
            if prebuilt_capsule is not None and prebuilt_capsule.is_file():
                bundled_capsule_bin = app_bundle / "Contents" / "MacOS" / "desktop-voice-capsule"
                shutil.copy2(prebuilt_capsule, bundled_capsule_bin)
                bundled_capsule_bin.chmod(0o755)
                subprocess.run(["codesign", "--force", "--sign", "-", str(bundled_capsule_bin)], check=True)
            info_plist = app_bundle / "Contents" / "Info.plist"
            if info_plist.is_file():
                plist_data = plistlib.loads(info_plist.read_bytes())
                plist_data["LSUIElement"] = True
                plist_data["CFBundleShortVersionString"] = version
                plist_data["CFBundleVersion"] = version
                plist_data["NSMicrophoneUsageDescription"] = "小圆需要访问麦克风以进行屏幕顶部语音对话与电脑操控。"
                info_plist.write_bytes(plistlib.dumps(plist_data))
            subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(app_bundle)], check=True)
            zip_path = out_dir / f"xiaoyuan-{version}-macos-arm64.zip"
            # Use macOS native ditto so symlinks, permissions, and codesign metadata stay intact.
            subprocess.run(["ditto", "-c", "-k", "--keepParent", str(app_bundle), str(zip_path)], check=True)
        elif sys_name == "windows":
            exe_path = dist_dir / "XiaoyuanTray.exe"
            if not exe_path.is_file():
                raise RuntimeError(f"Windows executable was not created: {exe_path}")
            zip_path = out_dir / f"xiaoyuan-{version}-windows-x64.zip"
            _zip_file(exe_path, zip_path)
        else:
            bin_path = dist_dir / "xiaoyuan-tray"
            if not bin_path.is_file():
                raise RuntimeError(f"Binary was not created: {bin_path}")
            zip_path = out_dir / f"xiaoyuan-{version}-linux.zip"
            _zip_file(bin_path, zip_path)
    finally:
        shutil.rmtree(build_dir, ignore_errors=True)
        shutil.rmtree(dist_dir, ignore_errors=True)
        for spec_name in ("XiaoyuanTray.spec", "xiaoyuan-tray.spec"):
            (ROOT / spec_name).unlink(missing_ok=True)

    print(f"Built tray release package: {zip_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
