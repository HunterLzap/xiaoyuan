"""Export a completely self-contained static UI catalog folder (no server needed).

Usage:
    python scripts/ui_catalog/export_static.py
Output:
    output/ui_catalog_static/   (can be copied anywhere; double-click index.html)
"""
from __future__ import annotations

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = Path(__file__).resolve().parent
APP_DIR = ROOT / "backend" / "app"
OUT_DIR = ROOT / "output" / "ui_catalog_static"

CSS_COPY_MAP = [
    (APP_DIR / "ui" / "tokens" / "tokens.css", "styles/tokens.css"),
    (APP_DIR / "ui" / "components" / "split-button" / "style.css", "styles/split-button.css"),
    (APP_DIR / "ui" / "components" / "dropdown" / "style.css", "styles/dropdown.css"),
    (APP_DIR / "app.css", "styles/app.css"),
    (APP_DIR / "appearance.css", "styles/appearance.css"),
]

HTML_PATH_REPLACEMENTS = [
    ("../../backend/app/ui/tokens/tokens.css", "styles/tokens.css"),
    ("../../backend/app/ui/components/split-button/style.css", "styles/split-button.css"),
    ("../../backend/app/ui/components/dropdown/style.css", "styles/dropdown.css"),
    ("../../backend/app/app.css", "styles/app.css"),
    ("../../backend/app/appearance.css", "styles/appearance.css"),
    ("../../backend/app/assets/", "assets/"),
]


def main() -> None:
    (OUT_DIR / "styles").mkdir(parents=True, exist_ok=True)

    # 1. Copy stylesheets
    for src, dst_rel in CSS_COPY_MAP:
        shutil.copy2(src, OUT_DIR / dst_rel)

    # 2. Copy assets
    shutil.copytree(APP_DIR / "assets", OUT_DIR / "assets", dirs_exist_ok=True)

    # 3. Copy catalog_data.js as-is
    shutil.copy2(SRC_DIR / "catalog_data.js", OUT_DIR / "catalog_data.js")

    # 4. Rewrite relative paths inside index.html and catalog.js
    html = (SRC_DIR / "index.html").read_text(encoding="utf-8")
    for old, new in HTML_PATH_REPLACEMENTS:
        html = html.replace(old, new)
    (OUT_DIR / "index.html").write_text(html, encoding="utf-8")

    js = (SRC_DIR / "catalog.js").read_text(encoding="utf-8")
    js = js.replace("../../backend/app/assets/", "assets/")
    js = js.replace("../../backend/app/", "")
    (OUT_DIR / "catalog.js").write_text(js, encoding="utf-8")

    # Verify zero leftover parent references
    leftover_html = "../../backend/app" in html
    leftover_js = "../../backend/app" in js
    files = [p for p in OUT_DIR.rglob("*") if p.is_file()]
    total_kb = sum(p.stat().st_size for p in files) / 1024
    print(f"Exported: {OUT_DIR}")
    print(f"Files: {len(files)}, Total size: {total_kb:.1f} KB")
    print(f"Leftover ../../backend/app refs: html={leftover_html}, js={leftover_js}")
    if leftover_html or leftover_js:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
