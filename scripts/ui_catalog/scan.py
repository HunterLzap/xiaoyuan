"""Scan Xiaoyuan frontend files and generate full UI audit data for scripts/ui_catalog/index.html.

Zero third-party dependencies. Re-run whenever frontend files change:
    python scripts/ui_catalog/scan.py
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP_DIR = ROOT / "backend" / "app"
OUT_JS = Path(__file__).resolve().parent / "catalog_data.js"

CSS_FILES = [
    ("tokens.css", APP_DIR / "ui" / "tokens" / "tokens.css"),
    ("split-button.css", APP_DIR / "ui" / "components" / "split-button" / "style.css"),
    ("dropdown.css", APP_DIR / "ui" / "components" / "dropdown" / "style.css"),
    ("app.css", APP_DIR / "app.css"),
    ("appearance.css", APP_DIR / "appearance.css"),
]

HTML_FILES = [
    ("app.html", APP_DIR / "app.html"),
    ("download.html", APP_DIR / "download.html"),
    ("login.html", APP_DIR / "login.html"),
]

JS_FILES = [
    ("app.js", APP_DIR / "app.js"),
    ("harness.js", APP_DIR / "harness.js"),
    ("voice.js", APP_DIR / "voice.js"),
    ("download.js", APP_DIR / "download.js"),
    ("paths.js", APP_DIR / "paths.js"),
    ("split-button.js", APP_DIR / "ui" / "components" / "split-button" / "script.js"),
    ("dropdown.js", APP_DIR / "ui" / "components" / "dropdown" / "script.js"),
]

CLASS_IN_SELECTOR_RE = re.compile(r"\.([a-zA-Z_][a-zA-Z0-9_-]*)")
CLASS_ATTR_RE = re.compile(r'class\s*=\s*["\']([^"\']+)["\']')
CLASSLIST_RE = re.compile(
    r"classList\.(?:add|remove|toggle|contains)\(([^)]+)\)"
)
QUOTED_TOKEN_RE = re.compile(r'["\'`]([a-zA-Z_][a-zA-Z0-9_-]*)["\'`]')
JS_CLASS_NAME_RE = re.compile(r'\.className\s*=\s*["\'`]([^"\'`]+)["\'`]')
JS_TEMPLATE_CLASS_RE = re.compile(r'class=\\?["\']([^"\'`$]+)')
CUSTOM_PROP_DEF_RE = re.compile(r"(--[a-zA-Z0-9_-]+)\s*:\s*([^;{}]+);")
SYMBOL_RE = re.compile(r'(<symbol\s+id="([^"]+)"[^>]*>.*?</symbol>)', re.DOTALL)


def strip_css_comments(text: str) -> str:
    return re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)


def parse_css_file(label: str, path: Path) -> dict:
    raw = path.read_text(encoding="utf-8")
    clean = strip_css_comments(raw)

    # Track line numbers roughly using original text line-by-line for selector blocks
    class_defs: dict[str, list[int]] = defaultdict(list)
    appearance_classes: dict[str, set[str]] = defaultdict(set)
    # Remove @keyframes and @media wrappers header detection by scanning blocks
    brace_depth = 0
    current_appearance = "classic"
    in_keyframes = False
    keyframes_depth = 0
    selector_buf = ""
    selector_start_line = 1

    # Line-aware scanner stripping comments while preserving newlines
    def keep_newlines(match: re.Match[str]) -> str:
        return "\n" * match.group(0).count("\n")

    comment_stripped = re.sub(r"/\*.*?\*/", keep_newlines, raw, flags=re.DOTALL)
    lines = comment_stripped.splitlines()

    for line_no, line in enumerate(lines, start=1):
        idx = 0
        while idx < len(line):
            ch = line[idx]
            if ch == "{":
                header = selector_buf.strip()
                selector_buf = ""
                if header.startswith("@keyframes") or header.startswith("@-webkit-keyframes"):
                    in_keyframes = True
                    keyframes_depth = brace_depth
                elif header.startswith("@"):
                    pass
                elif not in_keyframes and header:
                    app_mode = None
                    if 'data-appearance="island"' in header:
                        app_mode = "island"
                    elif 'data-appearance="swiss"' in header:
                        app_mode = "swiss"
                    elif 'data-appearance="industrial"' in header:
                        app_mode = "industrial"
                    elif 'data-appearance="classic"' in header:
                        app_mode = "classic"

                    for m in CLASS_IN_SELECTOR_RE.finditer(header):
                        cls = m.group(1)
                        # Skip pseudo-decimals like .5s or .12
                        if re.fullmatch(r"\d+", cls):
                            continue
                        class_defs[cls].append(selector_start_line)
                        if app_mode:
                            appearance_classes[cls].add(app_mode)
                brace_depth += 1
            elif ch == "}":
                brace_depth = max(0, brace_depth - 1)
                selector_buf = ""
                if in_keyframes and brace_depth <= keyframes_depth:
                    in_keyframes = False
            else:
                if not selector_buf.strip() and ch.strip():
                    selector_start_line = line_no
                selector_buf += ch
            idx += 1

    # Extract custom properties per scope (:root, :root[data-appearance="island"], swiss)
    tokens: dict[str, dict[str, str]] = {"classic": {}, "island": {}, "swiss": {}, "industrial": {}}
    block_re = re.compile(r"([^{}]+)\{([^{}]+)\}")
    for m in block_re.finditer(clean):
        sel = m.group(1).strip()
        body = m.group(2)
        if ":root" not in sel:
            continue
        if 'data-appearance="island"' in sel:
            scope = "island"
        elif 'data-appearance="swiss"' in sel:
            scope = "swiss"
        elif 'data-appearance="industrial"' in sel:
            scope = "industrial"
        else:
            scope = "classic"
        for pm in CUSTOM_PROP_DEF_RE.finditer(body):
            tokens[scope][pm.group(1)] = " ".join(pm.group(2).split())

    return {
        "label": label,
        "bytes": len(raw.encode("utf-8")),
        "lines": len(raw.splitlines()),
        "class_defs": {k: sorted(set(v)) for k, v in class_defs.items()},
        "appearance_classes": {k: sorted(v) for k, v in appearance_classes.items()},
        "tokens": tokens,
    }


def extract_html_classes(path: Path) -> tuple[dict[str, list[int]], list[dict], dict[str, dict[str, str]], dict[str, list[int]]]:
    text = path.read_text(encoding="utf-8")
    refs: dict[str, list[int]] = defaultdict(list)
    inline_defs: dict[str, list[int]] = defaultdict(list)
    symbols: list[dict] = []
    inline_tokens: dict[str, dict[str, str]] = {"classic": {}, "island": {}, "swiss": {}, "industrial": {}}

    for line_no, line in enumerate(text.splitlines(), start=1):
        for m in CLASS_ATTR_RE.finditer(line):
            for tok in m.group(1).split():
                if re.match(r"^[a-zA-Z_][a-zA-Z0-9_-]*$", tok):
                    refs[tok].append(line_no)

    for m in SYMBOL_RE.finditer(text):
        symbols.append({"id": m.group(2), "markup": m.group(1)})

    # Inline <style> tokens & class defs (for download.html / login.html)
    for sm in re.finditer(r"<style[^>]*>(.*?)</style>", text, flags=re.DOTALL):
        style_start_line = text[: sm.start()].count("\n") + 1
        style_body = strip_css_comments(sm.group(1))
        for bm in re.finditer(r"([^{}]+)\{([^{}]+)\}", style_body):
            sel = bm.group(1).strip()
            body = bm.group(2)
            if ":root" in sel:
                if 'data-appearance="island"' in sel:
                    scope = "island"
                elif 'data-appearance="swiss"' in sel:
                    scope = "swiss"
                elif 'data-appearance="industrial"' in sel:
                    scope = "industrial"
                else:
                    scope = "classic"
                for pm in CUSTOM_PROP_DEF_RE.finditer(body):
                    inline_tokens[scope][pm.group(1)] = " ".join(pm.group(2).split())
            elif not sel.startswith("@"):
                rel_line = style_body[: bm.start()].count("\n")
                for cm in CLASS_IN_SELECTOR_RE.finditer(sel):
                    cls = cm.group(1)
                    if not re.fullmatch(r"\d+", cls):
                        inline_defs[cls].append(style_start_line + rel_line)

    return (
        {k: sorted(set(v)) for k, v in refs.items()},
        symbols,
        inline_tokens,
        {k: sorted(set(v)) for k, v in inline_defs.items()},
    )


def extract_js_classes(path: Path, known_css_classes: set[str]) -> dict[str, list[int]]:
    text = path.read_text(encoding="utf-8")
    refs: dict[str, list[int]] = defaultdict(list)

    dynamic_states = {
        "approval-": ("approved", "consumed", "denied", "expired", "superseded", "pending"),
        "tool-pill-": ("running", "error", "blocked", "cancelled"),
    }

    def add_tokens(raw_str: str, line_no: int) -> None:
        # Strip JS template interpolations ${...} before splitting
        cleaned = re.sub(r"\$\{[^}]*\}", " ", raw_str)
        for tok in cleaned.split():
            tok = tok.strip()
            if re.match(r"^[a-zA-Z_][a-zA-Z0-9_-]*$", tok):
                refs[tok].append(line_no)

    helper_re = re.compile(r"\b(?:node|h)\(\s*['\"`][a-zA-Z0-9-]+['\"`]\s*,\s*([^,\n)]+)")
    classname_assign_re = re.compile(r"\.className\s*=\s*([^;\n]+)")
    selector_call_re = re.compile(
        r"\b(?:querySelector|querySelectorAll|closest|matches)\(\s*([^)]+)\)"
    )

    for line_no, line in enumerate(text.splitlines(), start=1):
        # Runtime state suffixes are derived from the approval and tool payloads.
        for prefix, states in dynamic_states.items():
            if prefix + "${" in line:
                for suffix in states:
                    refs[prefix + suffix].append(line_no)
        # 1. classList.*(...)
        for m in CLASSLIST_RE.finditer(line):
            for qm in QUOTED_TOKEN_RE.finditer(m.group(1)):
                refs[qm.group(1)].append(line_no)
        # 2. .className = expr (supports ternaries and string concat)
        for m in classname_assign_re.finditer(line):
            for qm in re.finditer(r"['\"`]([^'\"`]+)['\"`]", m.group(1)):
                add_tokens(qm.group(1), line_no)
        # 3. HTML class="..." inside JS template strings
        for m in CLASS_ATTR_RE.finditer(line):
            add_tokens(m.group(1), line_no)
        for m in JS_TEMPLATE_CLASS_RE.finditer(line):
            add_tokens(m.group(1), line_no)
        # 4. Project DOM helpers: node(tag, cls, ...) in app.js, h(tag, cls, ...) in harness.js
        for m in helper_re.finditer(line):
            expr = m.group(1)
            for qm in re.finditer(r"['\"`]([^'\"`]+)['\"`]", expr):
                add_tokens(qm.group(1), line_no)
        # 5. CSS selector queries: querySelector(".foo")
        for m in selector_call_re.finditer(line):
            for qm in re.finditer(r"['\"`]([^'\"`]+)['\"`]", m.group(1)):
                for cm in CLASS_IN_SELECTOR_RE.finditer(qm.group(1)):
                    cls = cm.group(1)
                    if not re.fullmatch(r"\d+", cls):
                        refs[cls].append(line_no)
        # 6. Fallback: catch exact quoted multi-word/hyphenated CSS class names in dynamic helpers
        for qm in re.finditer(r"['\"`]([a-zA-Z0-9_-]+)['\"`]", line):
            tok = qm.group(1)
            if tok in known_css_classes and ("-" in tok or "_" in tok):
                refs[tok].append(line_no)
    return {k: sorted(set(v)) for k, v in refs.items()}


def scan_assets() -> list[dict]:
    assets_dir = APP_DIR / "assets"
    items: list[dict] = []
    if not assets_dir.exists():
        return items
    for p in sorted(assets_dir.rglob("*")):
        if not p.is_file():
            continue
        if p.suffix.lower() not in {".png", ".svg", ".jpg", ".jpeg", ".webp", ".ico"}:
            continue
        rel = p.relative_to(APP_DIR).as_posix()
        items.append({"path": rel, "name": p.name, "size": p.stat().st_size})
    return items


def main() -> None:
    css_stats = []
    all_defs: dict[str, list[dict]] = defaultdict(list)
    all_appearance_overrides: dict[str, set[str]] = defaultdict(set)
    merged_tokens: dict[str, dict[str, str]] = {"classic": {}, "island": {}, "swiss": {}, "industrial": {}}

    for label, path in CSS_FILES:
        if not path.exists():
            continue
        parsed = parse_css_file(label, path)
        css_stats.append(
            {
                "label": label,
                "bytes": parsed["bytes"],
                "lines": parsed["lines"],
                "classes": len(parsed["class_defs"]),
            }
        )
        for cls, lines in parsed["class_defs"].items():
            all_defs[cls].append({"file": label, "lines": lines, "count": len(lines)})
        for cls, modes in parsed["appearance_classes"].items():
            all_appearance_overrides[cls].update(modes)
        for mode in ("classic", "island", "swiss", "industrial"):
            merged_tokens[mode].update(parsed["tokens"][mode])

    html_refs_all: dict[str, list[dict]] = defaultdict(list)
    js_refs_all: dict[str, list[dict]] = defaultdict(list)
    symbols: list[dict] = []
    inline_page_tokens: dict[str, dict[str, dict[str, str]]] = {}

    for label, path in HTML_FILES:
        if not path.exists():
            continue
        refs, syms, itok, idefs = extract_html_classes(path)
        if syms:
            symbols.extend(syms)
        if any(itok.values()):
            inline_page_tokens[label] = itok
        for cls, lines in idefs.items():
            all_defs[cls].append({"file": f"{label} <style>", "lines": lines, "count": len(lines)})
        for cls, lines in refs.items():
            html_refs_all[cls].append({"file": label, "lines": lines, "count": len(lines)})

    known_css_classes = set(all_defs)
    for label, path in JS_FILES:
        if not path.exists():
            continue
        refs = extract_js_classes(path, known_css_classes)
        for cls, lines in refs.items():
            js_refs_all[cls].append({"file": label, "lines": lines, "count": len(lines)})

    # Detect dynamic class prefixes like "approval-" or "tool-pill-" used with string concat
    dynamic_prefixes = {
        cls for cls in js_refs_all if cls.endswith("-") and len(cls) >= 3
    }

    # Build unified class inventory
    all_class_names = sorted(
        (set(all_defs) | set(html_refs_all) | set(js_refs_all)) - dynamic_prefixes
    )
    classes_inventory = []
    for cls in all_class_names:
        defs = all_defs.get(cls, [])
        hrefs = html_refs_all.get(cls, [])
        jrefs = js_refs_all.get(cls, [])
        def_count = sum(d["count"] for d in defs)
        html_count = sum(r["count"] for r in hrefs)
        js_count = sum(r["count"] for r in jrefs)
        prefix_match = any(cls.startswith(p) for p in dynamic_prefixes)
        ref_count = html_count + js_count
        app_modes = sorted(all_appearance_overrides.get(cls, set()))
        is_inline_page = any("<style>" in d["file"] for d in defs)

        flags = []
        if def_count > 0 and ref_count == 0 and not prefix_match:
            flags.append("unused_css")
        if def_count == 0 and ref_count > 0:
            flags.append("missing_css")
        if ref_count == 1 and not prefix_match:
            flags.append("single_use")
        if def_count >= 3:
            flags.append("multi_def")
        if js_count > 0 or prefix_match:
            flags.append("js_dynamic")
        if app_modes:
            flags.append("themed")
        if is_inline_page:
            flags.append("inline_page")

        classes_inventory.append(
            {
                "name": cls,
                "defCount": def_count,
                "htmlCount": html_count,
                "jsCount": js_count,
                "refCount": ref_count,
                "defs": defs,
                "htmlRefs": hrefs,
                "jsRefs": jrefs,
                "appearances": app_modes,
                "flags": flags,
            }
        )

    # Deduplicate symbols preserving order
    seen_sym = set()
    uniq_symbols = []
    for sym in symbols:
        if sym["id"] in seen_sym:
            continue
        seen_sym.add(sym["id"])
        uniq_symbols.append(sym)

    # Build unified token list
    token_names = sorted(
        set(merged_tokens["classic"])
        | set(merged_tokens["island"])
        | set(merged_tokens["swiss"])
        | set(merged_tokens["industrial"])
    )
    tokens_list = []
    for name in token_names:
        tokens_list.append(
            {
                "name": name,
                "classic": merged_tokens["classic"].get(name, ""),
                "island": merged_tokens["island"].get(name, ""),
                "swiss": merged_tokens["swiss"].get(name, ""),
                "industrial": merged_tokens["industrial"].get(name, ""),
            }
        )

    summary = {
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "cssFiles": css_stats,
        "totalClasses": len(classes_inventory),
        "definedClasses": sum(1 for c in classes_inventory if c["defCount"] > 0),
        "unusedCss": sum(1 for c in classes_inventory if "unused_css" in c["flags"]),
        "missingCss": sum(1 for c in classes_inventory if "missing_css" in c["flags"]),
        "singleUse": sum(1 for c in classes_inventory if "single_use" in c["flags"]),
        "multiDef": sum(1 for c in classes_inventory if "multi_def" in c["flags"]),
        "jsDynamic": sum(1 for c in classes_inventory if "js_dynamic" in c["flags"]),
        "themed": sum(1 for c in classes_inventory if "themed" in c["flags"]),
        "inlinePage": sum(1 for c in classes_inventory if "inline_page" in c["flags"]),
        "totalTokens": len(tokens_list),
        "totalSymbols": len(uniq_symbols),
        "totalAssets": len(scan_assets()),
    }

    payload = {
        "summary": summary,
        "tokens": tokens_list,
        "inlinePageTokens": inline_page_tokens,
        "symbols": uniq_symbols,
        "assets": scan_assets(),
        "classes": classes_inventory,
    }

    OUT_JS.write_text(
        "window.UI_CATALOG_DATA = "
        + json.dumps(payload, ensure_ascii=False, indent=2)
        + ";\n",
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
