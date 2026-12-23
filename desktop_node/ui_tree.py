"""Cross-platform OS accessibility UI tree inspection & post-action focus read-back."""
from __future__ import annotations

import atexit
import hashlib
import json
import logging
import os
from pathlib import Path
import platform
import queue
import shutil
import subprocess
import sys
import threading

logger = logging.getLogger("desktop_node.ui_tree")

_MACOS_SWIFT_UITREE = r'''
import AppKit
import ApplicationServices
import Foundation

func strAttr(_ el: AXUIElement, _ attr: String) -> String {
    var val: AnyObject?
    guard AXUIElementCopyAttributeValue(el, attr as CFString, &val) == .success else { return "" }
    if let s = val as? String { return s.trimmingCharacters(in: .whitespacesAndNewlines) }
    if let n = val as? NSNumber { return n.stringValue }
    return ""
}

func rectAttr(_ el: AXUIElement) -> CGRect? {
    var pVal: AnyObject?; var sVal: AnyObject?
    guard AXUIElementCopyAttributeValue(el, kAXPositionAttribute as CFString, &pVal) == .success,
          AXUIElementCopyAttributeValue(el, kAXSizeAttribute as CFString, &sVal) == .success else { return nil }
    var pt = CGPoint.zero; var sz = CGSize.zero
    if AXValueGetValue(pVal as! AXValue, .cgPoint, &pt) && AXValueGetValue(sVal as! AXValue, .cgSize, &sz) {
        return CGRect(origin: pt, size: sz)
    }
    return nil
}

func isPasswordEl(_ el: AXUIElement, _ role: String) -> Bool {
    if role == "AXSecureTextField" { return true }
    let sub = strAttr(el, kAXSubroleAttribute)
    return sub == "AXSecureTextField"
}

func focusSummary(_ appEl: AXUIElement) -> [String: Any]? {
    var fObj: AnyObject?
    guard AXUIElementCopyAttributeValue(appEl, kAXFocusedUIElementAttribute as CFString, &fObj) == .success,
          let fObj = fObj else { return nil }
    let fEl = fObj as! AXUIElement
    let role = strAttr(fEl, kAXRoleAttribute)
    let isPwd = isPasswordEl(fEl, role)
    let title = strAttr(fEl, kAXTitleAttribute)
    let desc = strAttr(fEl, kAXDescriptionAttribute)
    let ph = strAttr(fEl, kAXPlaceholderValueAttribute)
    let val = isPwd ? "" : strAttr(fEl, kAXValueAttribute)
    let name = [title, desc, ph].first(where: { !$0.isEmpty }) ?? ""
    var info: [String: Any] = ["role": role, "name": String(name.prefix(60)), "value": String(val.prefix(120))]
    if isPwd {
        info["is_password"] = true
    }
    if let r = rectAttr(fEl), r.width >= 4 && r.height >= 4 {
        info["x"] = Int(r.midX)
        info["y"] = Int(r.midY)
        info["width"] = Int(r.width)
        info["height"] = Int(r.height)
    }
    return info
}

let args = CommandLine.arguments
let focusOnly = args.contains("--focus-only")
var maxItems = 70
if let idx = args.firstIndex(of: "--max"), idx + 1 < args.count, let parsed = Int(args[idx + 1]) {
    maxItems = max(10, min(parsed, 150))
}

var output: [String: Any] = ["app": "", "focused": NSNull(), "elements": [], "password_rects": []]
if let app = NSWorkspace.shared.frontmostApplication {
    output["app"] = app.localizedName ?? ""
    let appEl = AXUIElementCreateApplication(app.processIdentifier)
    AXUIElementSetAttributeValue(appEl, "AXManualAccessibility" as CFString, kCFBooleanTrue)
    AXUIElementSetAttributeValue(appEl, "AXEnhancedUserInterface" as CFString, kCFBooleanTrue)

    let focused = focusSummary(appEl)
    var pwdRects: [[String: Any]] = []
    if let focused = focused {
        output["focused"] = focused
        if (focused["is_password"] as? Bool) == true,
           let fx = focused["x"] as? Int, let fy = focused["y"] as? Int,
           let fw = focused["width"] as? Int, let fh = focused["height"] as? Int {
            pwdRects.append(["x": fx, "y": fy, "width": fw, "height": fh])
        }
    }
    let focusX = (focused?["x"] as? Int) ?? -9999
    let focusY = (focused?["y"] as? Int) ?? -9999

    if !focusOnly {
        var roots: [AXUIElement] = []
        var winObj: AnyObject?
        if AXUIElementCopyAttributeValue(appEl, kAXFocusedWindowAttribute as CFString, &winObj) == .success, let w = winObj {
            roots.append(w as! AXUIElement)
        }
        var winsObj: AnyObject?
        if AXUIElementCopyAttributeValue(appEl, kAXWindowsAttribute as CFString, &winsObj) == .success,
           let wins = winsObj as? [AXUIElement] {
            for w in wins.prefix(3) {
                if !roots.contains(where: { CFEqual($0, w) }) {
                    roots.append(w)
                }
            }
        }
        if roots.isEmpty { roots = [appEl] }
        let interactive: Set<String> = [
            "AXButton", "AXTextField", "AXTextArea", "AXSearchField", "AXComboBox",
            "AXPopUpButton", "AXCheckBox", "AXRadioButton", "AXMenuItem", "AXLink",
            "AXRow", "AXCell", "AXTab", "AXStaticText", "AXList", "AXHeading"
        ]
        var results: [[String: Any]] = []
        var seen = Set<String>()
        var queue: [(AXUIElement, Int)] = roots.map { ($0, 0) }
        var visited = 0
        while !queue.isEmpty && visited < 1500 && results.count < maxItems {
            let (cur, depth) = queue.removeFirst()
            visited += 1
            let role = strAttr(cur, kAXRoleAttribute)
            let isPwd = isPasswordEl(cur, role)
            let title = strAttr(cur, kAXTitleAttribute)
            let desc = strAttr(cur, kAXDescriptionAttribute)
            let ph = strAttr(cur, kAXPlaceholderValueAttribute)
            let val = isPwd ? "" : strAttr(cur, kAXValueAttribute)
            let rawName = [title, desc, ph].first(where: { !$0.isEmpty }) ?? val
            if let r = rectAttr(cur), r.width >= 6 && r.height >= 6 && r.width < 1400 && r.height < 900 && r.midX > 0 && r.midY > 0 {
                if isPwd {
                    pwdRects.append(["x": Int(r.midX), "y": Int(r.midY), "width": Int(r.width), "height": Int(r.height)])
                }
                let isInput = role.contains("Text") || role.contains("Search") || role == "AXComboBox"
                let isLabeledCard = role == "AXGroup" && !rawName.isEmpty && r.width >= 24 && r.height >= 18 && r.width <= 760 && r.height <= 160
                if (interactive.contains(role) || isPwd || isLabeledCard) && (!rawName.isEmpty || isInput || isPwd) {
                    let cx = Int(r.midX)
                    let cy = Int(r.midY)
                    let shortName = String(rawName.replacingOccurrences(of: "\n", with: " ").prefix(64))
                    let dedupKey = "\(role)|\(shortName)|\(cx / 8)|\(cy / 8)"
                    if !seen.contains(dedupKey) {
                        seen.insert(dedupKey)
                        var entry: [String: Any] = [
                            "index": results.count,
                            "role": role,
                            "name": shortName,
                            "value": (isInput && !isPwd) ? String(val.prefix(80)) : "",
                            "x": cx,
                            "y": cy,
                            "width": Int(r.width),
                            "height": Int(r.height),
                            "focused": abs(cx - focusX) <= 4 && abs(cy - focusY) <= 4,
                        ]
                        if isPwd {
                            entry["is_password"] = true
                        }
                        results.append(entry)
                    }
                }
            }
            if depth < 18 {
                var chObj: AnyObject?
                if AXUIElementCopyAttributeValue(cur, kAXChildrenAttribute as CFString, &chObj) == .success,
                   let ch = chObj as? [AXUIElement] {
                    for c in ch.prefix(64) {
                        queue.append((c, depth + 1))
                    }
                }
            }
        }
        output["elements"] = results
    }
    output["password_rects"] = pwdRects
}

if let data = try? JSONSerialization.data(withJSONObject: output, options: []),
   let txt = String(data: data, encoding: .utf8) {
    print(txt)
}
'''


_MACOS_UITREE_BIN: Path | None = None
_MACOS_UITREE_FAILED = False
MACOS_SWIFT_UITREE_SOURCE = _MACOS_SWIFT_UITREE


def _find_prebuilt_macos_uitree_binary() -> Path | None:
    """Locate a pre-compiled `desktop-uitree` binary inside the bundle or package tree."""
    candidates: list[Path] = []
    env_bin = os.environ.get("XIAOYUAN_UITREE_BIN", "").strip()
    if env_bin:
        candidates.append(Path(env_bin).expanduser())
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        base = Path(meipass)
        candidates.extend([
            base / "desktop_node" / "bin" / "desktop-uitree",
            base / "desktop-uitree",
        ])
    try:
        exe_dir = Path(sys.executable).resolve().parent
        candidates.extend([
            exe_dir / "desktop-uitree",
            exe_dir.parent / "Resources" / "desktop-uitree",
            exe_dir.parent / "Frameworks" / "desktop_node" / "bin" / "desktop-uitree",
        ])
    except OSError:
        pass
    pkg_dir = Path(__file__).resolve().parent
    candidates.append(pkg_dir / "bin" / "desktop-uitree")
    for cand in candidates:
        try:
            if cand.is_file() and os.access(cand, os.X_OK):
                return cand
        except OSError:
            continue
    return None


def compile_macos_uitree_binary(output_path: Path, *, target: str | None = None) -> Path:
    """Compile the macOS Swift AXUIElement helper to `output_path` (used by build_tray.py)."""
    swiftc = shutil.which("swiftc")
    if not swiftc:
        raise RuntimeError("swiftc not found; cannot compile desktop-uitree")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    src = output_path.with_suffix(".swift")
    tmp_bin = output_path.with_suffix(".tmp")
    cmd = [swiftc, "-O"]
    if target:
        cmd.extend(["-target", target])
    cmd.extend([str(src), "-o", str(tmp_bin)])
    try:
        src.write_text(_MACOS_SWIFT_UITREE, encoding="utf-8")
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
        if proc.returncode != 0 or not tmp_bin.exists():
            raise RuntimeError(f"swiftc uitree build failed: {proc.stderr.strip()}")
        tmp_bin.replace(output_path)
        os.chmod(output_path, 0o755)
        return output_path
    finally:
        src.unlink(missing_ok=True)
        tmp_bin.unlink(missing_ok=True)


def _ensure_macos_uitree_binary() -> Path | None:
    global _MACOS_UITREE_BIN, _MACOS_UITREE_FAILED
    if _MACOS_UITREE_BIN is not None and _MACOS_UITREE_BIN.is_file():
        return _MACOS_UITREE_BIN
    prebuilt = _find_prebuilt_macos_uitree_binary()
    if prebuilt is not None:
        _MACOS_UITREE_BIN = prebuilt
        return prebuilt
    if _MACOS_UITREE_FAILED:
        return None
    swiftc = shutil.which("swiftc")
    if not swiftc:
        _MACOS_UITREE_FAILED = True
        return None
    digest = hashlib.sha256(_MACOS_SWIFT_UITREE.encode("utf-8")).hexdigest()[:12]
    cache_dir = Path.home() / ".cache" / "xiaodan"
    binary = cache_dir / f"desktop-uitree-{digest}"
    if binary.exists() and binary.is_file():
        _MACOS_UITREE_BIN = binary
        return binary
    try:
        compile_macos_uitree_binary(binary)
        _MACOS_UITREE_BIN = binary
        return binary
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        logger.debug("macos uitree build error: %s", error)
        _MACOS_UITREE_FAILED = True
        return None


def _inspect_macos_ui(*, focus_only: bool = False, max_elements: int = 70) -> dict:
    empty = {"app": "", "focused": None, "elements": [], "password_rects": [], "available": False}
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return {**empty, "available": True}
    binary = _ensure_macos_uitree_binary()
    if binary is None:
        return empty
    cmd = [str(binary), "--max", str(max(10, min(int(max_elements), 150)))]
    if focus_only:
        cmd.append("--focus-only")
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=4)
        if proc.returncode != 0 or not proc.stdout.strip():
            return empty
        data = json.loads(proc.stdout.strip())
        if isinstance(data, dict):
            return {
                "app": str(data.get("app") or ""),
                "focused": data.get("focused") if isinstance(data.get("focused"), dict) else None,
                "elements": data.get("elements") if isinstance(data.get("elements"), list) else [],
                "password_rects": data.get("password_rects") if isinstance(data.get("password_rects"), list) else [],
                "available": True,
            }
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        logger.debug("macos uitree inspect error: %s", error)
    return empty


_WINDOWS_PERSISTENT_UI_PS = r'''
[Console]::InputEncoding = [Text.Encoding]::UTF8
[Console]::OutputEncoding = [Text.Encoding]::UTF8
try {
    Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; public static class XyUiDpi { [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr v); [DllImport("user32.dll")] public static extern bool SetProcessDPIAware(); }' -ErrorAction SilentlyContinue
    if (-not [XyUiDpi]::SetProcessDpiAwarenessContext([IntPtr](-4))) { [void][XyUiDpi]::SetProcessDPIAware() }
} catch {}
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$ErrorActionPreference = 'SilentlyContinue'
while ($null -ne ($line = [Console]::In.ReadLine())) {
    if ([string]::IsNullOrWhiteSpace($line)) { continue }
    $req = $null
    try { $req = $line | ConvertFrom-Json } catch { continue }
    if ($req.cmd -eq 'quit') { break }
    $focusOnly = [bool]$req.focus_only
    $maxN = 70
    if ($req.max_elements) { $maxN = [Math]::Max(10, [Math]::Min([int]$req.max_elements, 150)) }
    $focusedObj = $null
    $pwdRects = New-Object System.Collections.ArrayList
    $el = [System.Windows.Automation.AutomationElement]::FocusedElement
    if ($el) {
        $isPwd = [bool]$el.Current.IsPassword
        $valText = ""
        if (-not $isPwd) {
            $vp = $null
            if ($el.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$vp)) {
                $valText = [string]$vp.Current.Value
            }
        }
        $fr = $el.Current.BoundingRectangle
        $focusedObj = @{
            role = [string]$el.Current.ControlType.ProgrammaticName
            name = ([string]$el.Current.Name).Substring(0, [Math]::Min(60, ([string]$el.Current.Name).Length))
            value = $valText.Substring(0, [Math]::Min(120, $valText.Length))
        }
        if ($isPwd) { $focusedObj.is_password = $true }
        if (-not [double]::IsInfinity($fr.Width) -and $fr.Width -gt 0) {
            $focusedObj.x = [int][Math]::Round($fr.Left + $fr.Width / 2)
            $focusedObj.y = [int][Math]::Round($fr.Top + $fr.Height / 2)
            $focusedObj.width = [int][Math]::Round($fr.Width)
            $focusedObj.height = [int][Math]::Round($fr.Height)
            if ($isPwd) {
                [void]$pwdRects.Add(@{ x = $focusedObj.x; y = $focusedObj.y; width = $focusedObj.width; height = $focusedObj.height })
            }
        }
    }
    $items = New-Object System.Collections.ArrayList
    $appName = ""
    if (-not $focusOnly -and $el) {
        $walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
        $win = $el
        while ($win) {
            $parent = $walker.GetParent($win)
            if (-not $parent -or $parent -eq [System.Windows.Automation.AutomationElement]::RootElement) { break }
            $win = $parent
        }
        if ($win) {
            $appName = [string]$win.Current.Name
            $q = New-Object System.Collections.Queue
            $q.Enqueue(@{ el = $win; depth = 0 })
            $visited = 0
            $seen = New-Object System.Collections.Generic.HashSet[string]
            while ($q.Count -gt 0 -and $visited -lt 600 -and $items.Count -lt $maxN) {
                $node = $q.Dequeue()
                $cur = $node.el; $depth = $node.depth
                $visited++
                $c = $cur.Current
                $rect = $c.BoundingRectangle
                if (-not $c.IsOffscreen -and -not [double]::IsInfinity($rect.Width) -and $rect.Width -ge 6 -and $rect.Height -ge 6 -and $rect.Width -lt 1800) {
                    $role = [string]$c.ControlType.ProgrammaticName
                    $isPwd = [bool]$c.IsPassword
                    $name = ([string]$c.Name) -replace "[\r\n]+", " "
                    $isInput = ($role -like "*Edit*" -or $role -like "*Document*" -or $role -like "*ComboBox*")
                    $valTxt = ""
                    if ($isInput -and -not $isPwd) {
                        $vp2 = $null
                        if ($cur.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$vp2)) {
                            $valTxt = [string]$vp2.Current.Value
                        }
                    }
                    if ($isPwd) {
                        [void]$pwdRects.Add(@{
                            x = [int][Math]::Round($rect.Left + $rect.Width / 2)
                            y = [int][Math]::Round($rect.Top + $rect.Height / 2)
                            width = [int][Math]::Round($rect.Width)
                            height = [int][Math]::Round($rect.Height)
                        })
                    }
                    if (($name.Length -gt 0 -or $isInput -or $isPwd) -and ($role -match "Button|Edit|Document|Text|ListItem|TreeItem|MenuItem|Hyperlink|TabItem|ComboBox|CheckBox" -or $isPwd)) {
                        $cx = [int][Math]::Round($rect.Left + $rect.Width / 2)
                        $cy = [int][Math]::Round($rect.Top + $rect.Height / 2)
                        $sn = $name.Substring(0, [Math]::Min(64, $name.Length))
                        $key = "$role|$sn|$([int]($cx/8))|$([int]($cy/8))"
                        if ($seen.Add($key)) {
                            $entry = @{
                                index = $items.Count
                                role = $role
                                name = $sn
                                value = $valTxt.Substring(0, [Math]::Min(80, $valTxt.Length))
                                x = $cx
                                y = $cy
                                width = [int][Math]::Round($rect.Width)
                                height = [int][Math]::Round($rect.Height)
                                focused = ($el -and $cur -eq $el)
                            }
                            if ($isPwd) { $entry.is_password = $true }
                            [void]$items.Add($entry)
                        }
                    }
                }
                if ($depth -lt 10) {
                    $child = $walker.GetFirstChild($cur)
                    $cnt = 0
                    while ($child -and $cnt -lt 40) {
                        $q.Enqueue(@{ el = $child; depth = ($depth + 1) })
                        $child = $walker.GetNextSibling($child)
                        $cnt++
                    }
                }
            }
        }
    }
    $out = @{ app = $appName; focused = $focusedObj; elements = $items; password_rects = $pwdRects } | ConvertTo-Json -Depth 4 -Compress
    [Console]::Out.WriteLine($out)
    [Console]::Out.Flush()
}
'''


class _WindowsUIWorker:
    """Lazy persistent PowerShell UIA worker to avoid ~900ms .NET cold starts per step."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._lines: queue.Queue[str | None] | None = None

    def _spawn_locked(self) -> bool:
        self._close_locked()
        popen_kwargs: dict = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.DEVNULL,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
        try:
            proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", _WINDOWS_PERSISTENT_UI_PS],
                **popen_kwargs,
            )
        except OSError as error:
            logger.debug("windows persistent uitree spawn error: %s", error)
            return False
        lines: queue.Queue[str | None] = queue.Queue()

        def _reader(stream) -> None:
            try:
                for raw in stream:
                    lines.put(raw)
            except OSError:
                pass
            finally:
                lines.put(None)

        threading.Thread(target=_reader, args=(proc.stdout,), name="xiaoyuan-win-uia", daemon=True).start()
        self._proc = proc
        self._lines = lines
        return True

    def _close_locked(self) -> None:
        proc = self._proc
        self._proc = None
        self._lines = None
        if proc is None:
            return
        try:
            if proc.stdin is not None:
                proc.stdin.write('{"cmd":"quit"}\n')
                proc.stdin.flush()
                proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=1.0)
        except subprocess.SubprocessError:
            proc.kill()

    def close(self) -> None:
        with self._lock:
            self._close_locked()

    def query(self, *, focus_only: bool, max_elements: int, timeout: float = 6.0) -> dict | None:
        req = json.dumps({"focus_only": bool(focus_only), "max_elements": int(max_elements)}) + "\n"
        with self._lock:
            if self._proc is None or self._proc.poll() is not None or self._lines is None:
                if not self._spawn_locked():
                    return None
            proc = self._proc
            lines = self._lines
            if proc is None or proc.stdin is None or lines is None:
                return None
            # Drain any stale buffered output before sending a new request.
            while True:
                try:
                    lines.get_nowait()
                except queue.Empty:
                    break
            try:
                proc.stdin.write(req)
                proc.stdin.flush()
                raw = lines.get(timeout=timeout)
            except (OSError, queue.Empty):
                self._close_locked()
                return None
            if raw is None or not raw.strip():
                self._close_locked()
                return None
            try:
                data = json.loads(raw.strip())
            except ValueError:
                self._close_locked()
                return None
            if isinstance(data, dict):
                return {
                    "app": str(data.get("app") or ""),
                    "focused": data.get("focused") if isinstance(data.get("focused"), dict) else None,
                    "elements": data.get("elements") if isinstance(data.get("elements"), list) else [],
                    "password_rects": data.get("password_rects") if isinstance(data.get("password_rects"), list) else [],
                    "available": True,
                }
            return None


_WINDOWS_UI_WORKER = _WindowsUIWorker()
atexit.register(_WINDOWS_UI_WORKER.close)


def _inspect_windows_ui(*, focus_only: bool = False, max_elements: int = 70) -> dict:
    empty = {"app": "", "focused": None, "elements": [], "password_rects": [], "available": False}
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return {**empty, "available": True}
    max_n = max(10, min(int(max_elements), 150))
    cached = _WINDOWS_UI_WORKER.query(focus_only=focus_only, max_elements=max_n, timeout=6.0)
    if cached is not None:
        return cached
    focus_flag = "$true" if focus_only else "$false"
    ps = f'''
[Console]::OutputEncoding = [Text.Encoding]::UTF8
try {{
    Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; public static class XyUiDpi {{ [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr v); [DllImport("user32.dll")] public static extern bool SetProcessDPIAware(); }}' -ErrorAction SilentlyContinue
    if (-not [XyUiDpi]::SetProcessDpiAwarenessContext([IntPtr](-4))) {{ [void][XyUiDpi]::SetProcessDPIAware() }}
}} catch {{}}
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$ErrorActionPreference = 'SilentlyContinue'
$focusedObj = $null
$pwdRects = New-Object System.Collections.ArrayList
$el = [System.Windows.Automation.AutomationElement]::FocusedElement
if ($el) {{
    $isPwd = [bool]$el.Current.IsPassword
    $valText = ""
    if (-not $isPwd) {{
        $vp = $null
        if ($el.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$vp)) {{
            $valText = [string]$vp.Current.Value
        }}
    }}
    $fr = $el.Current.BoundingRectangle
    $focusedObj = @{{
        role = [string]$el.Current.ControlType.ProgrammaticName
        name = ([string]$el.Current.Name).Substring(0, [Math]::Min(60, ([string]$el.Current.Name).Length))
        value = $valText.Substring(0, [Math]::Min(120, $valText.Length))
    }}
    if ($isPwd) {{ $focusedObj.is_password = $true }}
    if (-not [double]::IsInfinity($fr.Width) -and $fr.Width -gt 0) {{
        $focusedObj.x = [int][Math]::Round($fr.Left + $fr.Width / 2)
        $focusedObj.y = [int][Math]::Round($fr.Top + $fr.Height / 2)
        $focusedObj.width = [int][Math]::Round($fr.Width)
        $focusedObj.height = [int][Math]::Round($fr.Height)
        if ($isPwd) {{
            [void]$pwdRects.Add(@{{ x = $focusedObj.x; y = $focusedObj.y; width = $focusedObj.width; height = $focusedObj.height }})
        }}
    }}
}}
$items = New-Object System.Collections.ArrayList
$appName = ""
if (-not {focus_flag} -and $el) {{
    $walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
    $win = $el
    while ($win) {{
        $parent = $walker.GetParent($win)
        if (-not $parent -or $parent -eq [System.Windows.Automation.AutomationElement]::RootElement) {{ break }}
        $win = $parent
    }}
    if ($win) {{
        $appName = [string]$win.Current.Name
        $q = New-Object System.Collections.Queue
        $q.Enqueue(@{{ el = $win; depth = 0 }})
        $visited = 0
        $seen = New-Object System.Collections.Generic.HashSet[string]
        while ($q.Count -gt 0 -and $visited -lt 600 -and $items.Count -lt {max_n}) {{
            $node = $q.Dequeue()
            $cur = $node.el; $depth = $node.depth
            $visited++
            $c = $cur.Current
            $rect = $c.BoundingRectangle
            if (-not $c.IsOffscreen -and -not [double]::IsInfinity($rect.Width) -and $rect.Width -ge 6 -and $rect.Height -ge 6 -and $rect.Width -lt 1800) {{
                $role = [string]$c.ControlType.ProgrammaticName
                $isPwd = [bool]$c.IsPassword
                $name = ([string]$c.Name) -replace "[\\r\\n]+", " "
                $isInput = ($role -like "*Edit*" -or $role -like "*Document*" -or $role -like "*ComboBox*")
                $valTxt = ""
                if ($isInput -and -not $isPwd) {{
                    $vp2 = $null
                    if ($cur.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$vp2)) {{
                        $valTxt = [string]$vp2.Current.Value
                    }}
                }}
                if ($isPwd) {{
                    [void]$pwdRects.Add(@{{
                        x = [int][Math]::Round($rect.Left + $rect.Width / 2)
                        y = [int][Math]::Round($rect.Top + $rect.Height / 2)
                        width = [int][Math]::Round($rect.Width)
                        height = [int][Math]::Round($rect.Height)
                    }})
                }}
                if (($name.Length -gt 0 -or $isInput -or $isPwd) -and ($role -match "Button|Edit|Document|Text|ListItem|TreeItem|MenuItem|Hyperlink|TabItem|ComboBox|CheckBox" -or $isPwd)) {{
                    $cx = [int][Math]::Round($rect.Left + $rect.Width / 2)
                    $cy = [int][Math]::Round($rect.Top + $rect.Height / 2)
                    $sn = $name.Substring(0, [Math]::Min(64, $name.Length))
                    $key = "$role|$sn|$([int]($cx/8))|$([int]($cy/8))"
                    if ($seen.Add($key)) {{
                        $entry = @{{
                            index = $items.Count
                            role = $role
                            name = $sn
                            value = $valTxt.Substring(0, [Math]::Min(80, $valTxt.Length))
                            x = $cx
                            y = $cy
                            width = [int][Math]::Round($rect.Width)
                            height = [int][Math]::Round($rect.Height)
                            focused = ($el -and $cur -eq $el)
                        }}
                        if ($isPwd) {{ $entry.is_password = $true }}
                        [void]$items.Add($entry)
                    }}
                }}
            }}
            if ($depth -lt 10) {{
                $child = $walker.GetFirstChild($cur)
                $cnt = 0
                while ($child -and $cnt -lt 40) {{
                    $q.Enqueue(@{{ el = $child; depth = ($depth + 1) }})
                    $child = $walker.GetNextSibling($child)
                    $cnt++
                }}
            }}
        }}
    }}
}}
@{{ app = $appName; focused = $focusedObj; elements = $items; password_rects = $pwdRects }} | ConvertTo-Json -Depth 4 -Compress
'''
    try:
        run_kwargs: dict = {
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "timeout": 6,
        }
        if os.name == "nt":
            run_kwargs["creationflags"] = 0x08000000
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            **run_kwargs,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return empty
        data = json.loads(proc.stdout.strip())
        if isinstance(data, dict):
            return {
                "app": str(data.get("app") or ""),
                "focused": data.get("focused") if isinstance(data.get("focused"), dict) else None,
                "elements": data.get("elements") if isinstance(data.get("elements"), list) else [],
                "password_rects": data.get("password_rects") if isinstance(data.get("password_rects"), list) else [],
                "available": True,
            }
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        logger.debug("windows uitree inspect error: %s", error)
    return empty


def inspect_ui_tree(*, os_name: str | None = None, focus_only: bool = False, max_elements: int = 70) -> dict:
    target_os = (os_name or platform.system()).lower()
    if target_os in {"darwin", "macos"}:
        return _inspect_macos_ui(focus_only=focus_only, max_elements=max_elements)
    if target_os == "windows":
        return _inspect_windows_ui(focus_only=focus_only, max_elements=max_elements)
    return {"app": "", "focused": None, "elements": [], "password_rects": [], "available": False}
