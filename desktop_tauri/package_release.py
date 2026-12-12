"""CI packaging and version-sync helper for Xiaoyuan Tauri v2 Desktop App."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
TAURI_DIR = ROOT / "desktop_tauri" / "src-tauri"
TAURI_CONF = TAURI_DIR / "tauri.conf.json"
CARGO_TOML = TAURI_DIR / "Cargo.toml"
PY_VERSION = ROOT / "desktop_app" / "version.py"


def sync_version(raw_version: str) -> str:
    ver = (raw_version or "").strip().lstrip("v")
    if not ver:
        raise ValueError("Version string cannot be empty")

    # 1. tauri.conf.json
    conf = json.loads(TAURI_CONF.read_text(encoding="utf-8"))
    conf["version"] = ver
    TAURI_CONF.write_text(json.dumps(conf, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 2. Cargo.toml ([package] version)
    cargo_text = CARGO_TOML.read_text(encoding="utf-8")
    updated_cargo, count = re.subn(
        r'(?m)^version\s*=\s*"[^"]+"',
        f'version = "{ver}"',
        cargo_text,
        count=1,
    )
    if count != 1:
        raise RuntimeError(f"Failed to update package version in {CARGO_TOML}")
    CARGO_TOML.write_text(updated_cargo, encoding="utf-8")

    # 3. desktop_app/version.py
    PY_VERSION.write_text(
        '"""Single source of truth for Xiaoyuan Desktop App version."""\n'
        "from __future__ import annotations\n\n"
        f'APP_VERSION = "{ver}"\n',
        encoding="utf-8",
    )
    print(f"Synced desktop version to {ver}")
    return ver


def pack_release(raw_version: str, sidecar_dir: Path, out_dir: Path) -> Path:
    ver = (raw_version or "").strip().lstrip("v")
    if not ver:
        raise ValueError("Version string cannot be empty")
    out_dir.mkdir(parents=True, exist_ok=True)
    sys_name = platform.system().lower()

    if sys_name == "darwin":
        app_bundle = TAURI_DIR / "target" / "release" / "bundle" / "macos" / "Xiaoyuan.app"
        if not app_bundle.is_dir():
            raise FileNotFoundError(f"Tauri macOS bundle not found: {app_bundle}")
        sidecar_src = sidecar_dir / "xiaoyuan-node"
        if not sidecar_src.is_file():
            raise FileNotFoundError(f"Sidecar binary not found: {sidecar_src}")
        sidecar_dst = app_bundle / "Contents" / "MacOS" / "xiaoyuan-node"
        shutil.copy2(sidecar_src, sidecar_dst)
        sidecar_dst.chmod(0o755)
        # Re-sign entire bundle after embedding sidecar so Apple Silicon Gatekeeper never flags tampered signature.
        subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(app_bundle)], check=True)
        zip_path = out_dir / f"xiaoyuan-{ver}-macos-arm64.zip"
        if zip_path.exists():
            zip_path.unlink()
        subprocess.run(
            ["ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(app_bundle), str(zip_path)],
            check=True,
        )
        print(f"Packed macOS release: {zip_path}")
        return zip_path

    if sys_name == "windows":
        target_release = TAURI_DIR / "target" / "release"
        exe_candidates = [target_release / "Xiaoyuan.exe", target_release / "xiaoyuan.exe"]
        app_exe = next((p for p in exe_candidates if p.is_file()), None)
        if app_exe is None:
            raise FileNotFoundError(f"Tauri Windows executable not found in {target_release}")
        sidecar_src = sidecar_dir / "xiaoyuan-node.exe"
        if not sidecar_src.is_file():
            raise FileNotFoundError(f"Sidecar binary not found: {sidecar_src}")
        zip_path = out_dir / f"xiaoyuan-{ver}-windows-x64.zip"
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(app_exe, arcname="Xiaoyuan.exe")
            zf.write(sidecar_src, arcname="xiaoyuan-node.exe")
        print(f"Packed Windows release: {zip_path}")
        return zip_path

    raise RuntimeError(f"Unsupported platform for packaging: {sys_name}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Xiaoyuan Tauri v2 version sync and release packer")
    parser.add_argument("--sync-version", default="", help="Sync version across tauri.conf.json, Cargo.toml, version.py")
    parser.add_argument("--pack", action="store_true", help="Bundle Tauri binary + xiaoyuan-node sidecar into release zip")
    parser.add_argument("--version", default="", help="Release version for --pack")
    parser.add_argument("--sidecar-dir", default=str(ROOT / "desktop_tauri" / "sidecar_dist"), help="Directory containing built xiaoyuan-node")
    parser.add_argument("--out-dir", default=str(ROOT / "dist_release"), help="Output directory for release zip")
    args = parser.parse_args(argv)

    if args.sync_version:
        sync_version(args.sync_version)
    if args.pack:
        ver = args.version or args.sync_version
        if not ver:
            raise ValueError("--pack requires --version")
        pack_release(ver, Path(args.sidecar_dir).resolve(), Path(args.out_dir).resolve())
    if not args.sync_version and not args.pack:
        parser.error("Specify --sync-version and/or --pack")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
