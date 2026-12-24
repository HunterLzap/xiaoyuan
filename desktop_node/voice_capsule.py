"""Native macOS screen-top borderless floating voice capsule (AppKit NSPanel + system WKWebView).

Zero extra Python/audio dependencies: embeds macOS built-in WebKit (`WKWebView`) inside a
transparent, always-on-top, non-activating `NSPanel` anchored directly beneath the menu bar,
reusing the Xiaoyuan cloud voice page (`?mode=voice&mini=1&capsule=1&autostart=1`), its
browser-native WebRTC AEC, and persistent `WKWebsiteDataStore` cookies.
"""
from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path
import platform
import plistlib
import shutil
import subprocess
import sys
import threading

logger = logging.getLogger("desktop_node.voice_capsule")

_MACOS_SWIFT_VOICE_CAPSULE = r'''
import AppKit
import ApplicationServices
import AVFoundation
import Foundation
import WebKit

final class CapsulePanel: NSPanel {
    override var canBecomeKey: Bool { return true }
    override var canBecomeMain: Bool { return false }
}

final class CapsuleAppDelegate: NSObject, NSApplicationDelegate, WKScriptMessageHandler, WKUIDelegate, WKNavigationDelegate {
    private let targetURL: URL
    private let allowedHost: String
    private var authToken: String
    private var panel: CapsulePanel!
    private var webView: WKWebView!
    private var currentWidth: CGFloat = 396
    private var currentHeight: CGFloat = 74
    private var inLoginMode: Bool = false

    init(url: URL, authToken: String = "") {
        self.targetURL = url
        self.allowedHost = (url.host ?? "").lowercased()
        self.authToken = authToken.trimmingCharacters(in: .whitespacesAndNewlines)
        super.init()
    }

    private func topCenterFrame(width: CGFloat, height: CGFloat) -> NSRect {
        let screen = NSScreen.main ?? NSScreen.screens.first
        let vf = screen?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        let w = max(260, min(width, vf.width - 24))
        let h = max(68, min(height, vf.height - 24))
        let x = round(vf.midX - w / 2.0)
        let y = round(vf.maxY - h - 4.0)
        return NSRect(x: x, y: y, width: w, height: h)
    }

    private func applyFrame(width: CGFloat, height: CGFloat, animated: Bool) {
        let nextFrame = topCenterFrame(width: width, height: height)
        if abs(nextFrame.width - panel.frame.width) < 1.5
            && abs(nextFrame.height - panel.frame.height) < 1.5
            && abs(nextFrame.origin.x - panel.frame.origin.x) < 1.5
            && abs(nextFrame.origin.y - panel.frame.origin.y) < 1.5 {
            return
        }
        currentWidth = nextFrame.width
        currentHeight = nextFrame.height
        if animated {
            NSAnimationContext.runAnimationGroup { ctx in
                ctx.duration = 0.22
                ctx.timingFunction = CAMediaTimingFunction(name: .easeOut)
                panel.animator().setFrame(nextFrame, display: true)
            }
        } else {
            panel.setFrame(nextFrame, display: true)
        }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)

        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()
        config.mediaTypesRequiringUserActionForPlayback = []
        config.userContentController.add(self, name: "xiaoyuanCapsule")

        let initialFrame = topCenterFrame(width: currentWidth, height: currentHeight)
        panel = CapsulePanel(
            contentRect: initialFrame,
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        panel.level = .floating
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = false
        panel.hidesOnDeactivate = false
        panel.becomesKeyOnlyIfNeeded = false
        panel.isMovableByWindowBackground = false
        panel.sharingType = .none
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle]

        webView = WKWebView(frame: NSRect(origin: .zero, size: initialFrame.size), configuration: config)
        webView.autoresizingMask = [.width, .height]
        webView.uiDelegate = self
        webView.navigationDelegate = self
        webView.setValue(false, forKey: "drawsBackground")
        webView.allowsBackForwardNavigationGestures = false

        panel.contentView = webView
        panel.orderFrontRegardless()

        ensureMicrophonePermissionThenLoad()

        // Exit cleanly whenever parent tray closes stdin (EOF) so no orphan capsule can linger.
        DispatchQueue.global(qos: .utility).async {
            while let line = readLine() {
                let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
                if trimmed == "quit" {
                    break
                }
            }
            DispatchQueue.main.async {
                NSApp.terminate(nil)
            }
        }
    }

    private func ensureMicrophonePermissionThenLoad() {
        let status = AVCaptureDevice.authorizationStatus(for: .audio)
        switch status {
        case .authorized:
            bootstrapAuthThenLoad()
        case .notDetermined:
            AVCaptureDevice.requestAccess(for: .audio) { [weak self] granted in
                if !granted {
                    fputs("voice_capsule microphone permission denied by user\n", stderr)
                }
                DispatchQueue.main.async {
                    self?.bootstrapAuthThenLoad()
                }
            }
        case .denied, .restricted:
            fputs("voice_capsule microphone permission unavailable (status=\(status.rawValue))\n", stderr)
            bootstrapAuthThenLoad()
        @unknown default:
            bootstrapAuthThenLoad()
        }
    }

    private func loadTargetURL() {
        var request = URLRequest(url: targetURL)
        request.cachePolicy = .reloadRevalidatingCacheData
        webView.load(request)
    }

    private func authExchangeURL() -> URL? {
        guard var comps = URLComponents(url: targetURL, resolvingAgainstBaseURL: false) else { return nil }
        var basePath = comps.path
        if basePath.hasSuffix("/") {
            basePath.removeLast()
        }
        comps.path = basePath + "/api/auth/desktop-session"
        comps.query = nil
        comps.fragment = nil
        return comps.url
    }

    private func bootstrapAuthThenLoad() {
        guard !authToken.isEmpty, let exchangeURL = authExchangeURL() else {
            loadTargetURL()
            return
        }
        var req = URLRequest(url: exchangeURL)
        req.httpMethod = "POST"
        req.timeoutInterval = 5.0
        req.setValue("Bearer \(authToken)", forHTTPHeaderField: "Authorization")
        req.setValue("1", forHTTPHeaderField: "X-Local-Settings")
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = Data("{}".utf8)
        let task = URLSession.shared.dataTask(with: req) { [weak self] _, response, err in
            guard let self = self else { return }
            var cookies: [HTTPCookie] = []
            if let http = response as? HTTPURLResponse {
                if http.statusCode == 200,
                   let headers = http.allHeaderFields as? [String: String] {
                    cookies = HTTPCookie.cookies(withResponseHeaderFields: headers, for: exchangeURL)
                } else if http.statusCode != 200 {
                    fputs("voice_capsule desktop-session auth returned HTTP \(http.statusCode)\n", stderr)
                }
            } else if let err = err {
                fputs("voice_capsule desktop-session auth failed: \(err.localizedDescription)\n", stderr)
            }
            DispatchQueue.main.async {
                if cookies.isEmpty {
                    self.loadTargetURL()
                    return
                }
                let store = self.webView.configuration.websiteDataStore.httpCookieStore
                let group = DispatchGroup()
                for cookie in cookies {
                    group.enter()
                    store.setCookie(cookie) { group.leave() }
                }
                group.notify(queue: .main) {
                    self.loadTargetURL()
                }
            }
        }
        task.resume()
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.name == "xiaoyuanCapsule",
              let body = message.body as? [String: Any],
              let kind = body["type"] as? String else { return }
        if kind == "close" {
            DispatchQueue.main.async {
                NSApp.terminate(nil)
            }
            return
        }
        if kind == "openMicSettings" {
            DispatchQueue.main.async {
                if let settingsURL = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone") {
                    NSWorkspace.shared.open(settingsURL)
                }
            }
            return
        }
        if kind == "resize", !inLoginMode {
            let w = CGFloat((body["width"] as? NSNumber)?.doubleValue ?? Double(self.currentWidth))
            let h = CGFloat((body["height"] as? NSNumber)?.doubleValue ?? Double(self.currentHeight))
            DispatchQueue.main.async {
                self.applyFrame(width: max(300, min(w, 440)), height: max(72, min(h, 340)), animated: true)
            }
        }
    }

    @available(macOS 12.0, *)
    func webView(
        _ webView: WKWebView,
        requestMediaCapturePermissionFor origin: WKSecurityOrigin,
        initiatedByFrame frame: WKFrameInfo,
        type: WKMediaCaptureType,
        decisionHandler: @escaping (WKPermissionDecision) -> Void
    ) {
        let host = origin.host.lowercased()
        guard !allowedHost.isEmpty && host == allowedHost && type == .microphone else {
            decisionHandler(.deny)
            return
        }
        let status = AVCaptureDevice.authorizationStatus(for: .audio)
        switch status {
        case .authorized:
            decisionHandler(.grant)
        case .notDetermined:
            AVCaptureDevice.requestAccess(for: .audio) { granted in
                if !granted {
                    fputs("voice_capsule microphone permission denied during getUserMedia\n", stderr)
                }
                DispatchQueue.main.async {
                    decisionHandler(granted ? .grant : .deny)
                }
            }
        default:
            fputs("voice_capsule microphone permission denied (status=\(status.rawValue))\n", stderr)
            decisionHandler(.deny)
        }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard let url = webView.url else { return }
        let path = url.path.lowercased()
        let isLogin = path.hasSuffix("/login") || path.contains("/login/")
        if isLogin != inLoginMode {
            inLoginMode = isLogin
            if isLogin {
                panel.hasShadow = true
                panel.becomesKeyOnlyIfNeeded = false
                applyFrame(width: 400, height: 380, animated: true)
                panel.makeKeyAndOrderFront(nil)
                NSApp.activate(ignoringOtherApps: true)
            } else {
                panel.hasShadow = false
                panel.becomesKeyOnlyIfNeeded = false
                applyFrame(width: 400, height: 78, animated: true)
                let query = url.query ?? ""
                if !query.contains("capsule=1") {
                    loadTargetURL()
                }
            }
        }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        fputs("voice_capsule navigation failed: \(error.localizedDescription)\n", stderr)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        fputs("voice_capsule provisional load failed: \(error.localizedDescription)\n", stderr)
    }
}

let args = CommandLine.arguments
if args.contains("--check-mic") {
    let status = AVCaptureDevice.authorizationStatus(for: .audio)
    let label: String
    switch status {
    case .authorized: label = "authorized"
    case .notDetermined: label = "not_determined"
    case .denied: label = "denied"
    case .restricted: label = "restricted"
    @unknown default: label = "unknown"
    }
    print("{\"status\":\"\(label)\"}")
    exit(0)
}
if args.contains("--request-mic") {
    let status = AVCaptureDevice.authorizationStatus(for: .audio)
    if status == .authorized {
        print("{\"granted\":true}")
        exit(0)
    }
    if status == .notDetermined {
        let sema = DispatchSemaphore(value: 0)
        var granted = false
        AVCaptureDevice.requestAccess(for: .audio) { ok in
            granted = ok
            sema.signal()
        }
        _ = sema.wait(timeout: .now() + 60)
        print("{\"granted\":\(granted ? "true" : "false")}")
        exit(0)
    }
    print("{\"granted\":false}")
    exit(0)
}
if args.contains("--prompt-accessibility") {
    let key = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String
    let opts = [key: true] as CFDictionary
    let trusted = AXIsProcessTrustedWithOptions(opts)
    print("{\"trusted\":\(trusted ? "true" : "false")}")
    exit(0)
}

var urlStr = ""
if let idx = args.firstIndex(of: "--url"), idx + 1 < args.count {
    urlStr = args[idx + 1]
}
let readTokenFromStdin = args.contains("--stdin-auth")
guard let url = URL(string: urlStr),
      let scheme = url.scheme?.lowercased(),
      (scheme == "http" || scheme == "https") else {
    fputs("Usage: desktop-voice-capsule --url <https://...> [--stdin-auth]\n", stderr)
    exit(2)
}

var initialToken = ""
if readTokenFromStdin, let firstLine = readLine(),
   let data = firstLine.data(using: .utf8),
   let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
   let tok = obj["auth_token"] as? String {
    initialToken = tok
}

signal(SIGTERM) { _ in
    DispatchQueue.main.async { NSApp.terminate(nil) }
}
signal(SIGINT) { _ in
    DispatchQueue.main.async { NSApp.terminate(nil) }
}

let app = NSApplication.shared
let delegate = CapsuleAppDelegate(url: url, authToken: initialToken)
app.delegate = delegate
app.run()
'''

MACOS_SWIFT_VOICE_CAPSULE_SOURCE = _MACOS_SWIFT_VOICE_CAPSULE
_MACOS_CAPSULE_BIN: Path | None = None
_MACOS_CAPSULE_FAILED = False


def _find_prebuilt_macos_voice_capsule_binary() -> Path | None:
    """Locate a pre-compiled `desktop-voice-capsule` binary inside the bundle or package tree."""
    candidates: list[Path] = []
    env_bin = os.environ.get("XIAOYUAN_VOICE_CAPSULE_BIN", "").strip()
    if env_bin:
        candidates.append(Path(env_bin).expanduser())
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        base = Path(meipass)
        candidates.extend([
            base / "desktop_node" / "bin" / "desktop-voice-capsule",
            base / "desktop-voice-capsule",
        ])
    try:
        exe_dir = Path(sys.executable).resolve().parent
        candidates.extend([
            exe_dir / "desktop-voice-capsule",
            exe_dir.parent / "Resources" / "desktop-voice-capsule",
            exe_dir.parent / "Frameworks" / "desktop_node" / "bin" / "desktop-voice-capsule",
        ])
    except OSError:
        pass
    pkg_dir = Path(__file__).resolve().parent
    candidates.append(pkg_dir / "bin" / "desktop-voice-capsule")
    for cand in candidates:
        try:
            if cand.is_file() and os.access(cand, os.X_OK):
                return cand
        except OSError:
            continue
    return None


def compile_macos_voice_capsule_binary(output_path: Path, *, target: str | None = None) -> Path:
    """Compile the macOS Swift NSPanel+WKWebView voice capsule helper (used by build_tray.py)."""
    swiftc = shutil.which("swiftc")
    if not swiftc:
        raise RuntimeError("swiftc not found; cannot compile desktop-voice-capsule")
    output_path = Path(output_path).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    src = output_path.with_suffix(".swift")
    info_plist = output_path.with_suffix(".Info.plist")
    src.write_text(_MACOS_SWIFT_VOICE_CAPSULE, encoding="utf-8")
    info_plist.write_bytes(
        plistlib.dumps({
            "CFBundleIdentifier": "com.xiaoyuan.tray",
            "CFBundleName": "XiaoyuanVoiceCapsule",
            "NSMicrophoneUsageDescription": "小圆需要访问麦克风以进行屏幕顶部语音对话与电脑操控。",
        })
    )
    cmd = [
        swiftc,
        "-O",
        "-framework",
        "AppKit",
        "-framework",
        "ApplicationServices",
        "-framework",
        "AVFoundation",
        "-framework",
        "WebKit",
        "-Xlinker",
        "-sectcreate",
        "-Xlinker",
        "__TEXT",
        "-Xlinker",
        "__info_plist",
        "-Xlinker",
        str(info_plist),
        str(src),
        "-o",
        str(output_path),
    ]
    if target:
        cmd[1:1] = ["-target", target]
    try:
        subprocess.run(cmd, check=True, timeout=60)
        output_path.chmod(0o755)
        return output_path
    finally:
        src.unlink(missing_ok=True)
        info_plist.unlink(missing_ok=True)


def ensure_macos_voice_capsule_binary() -> Path | None:
    """Return a ready `desktop-voice-capsule` executable on macOS, preferring pre-compiled bundle binary."""
    global _MACOS_CAPSULE_BIN, _MACOS_CAPSULE_FAILED
    if platform.system().lower() != "darwin":
        return None
    if _MACOS_CAPSULE_BIN is not None and _MACOS_CAPSULE_BIN.is_file():
        return _MACOS_CAPSULE_BIN
    prebuilt = _find_prebuilt_macos_voice_capsule_binary()
    if prebuilt is not None:
        _MACOS_CAPSULE_BIN = prebuilt
        return prebuilt
    if _MACOS_CAPSULE_FAILED:
        return None
    digest = hashlib.sha256(_MACOS_SWIFT_VOICE_CAPSULE.encode("utf-8")).hexdigest()[:12]
    cache_dir = Path.home() / ".xiaoyuan" / "bin"
    out_bin = cache_dir / f"desktop-voice-capsule-{digest}"
    if out_bin.is_file() and os.access(out_bin, os.X_OK):
        _MACOS_CAPSULE_BIN = out_bin
        return out_bin
    try:
        compiled = compile_macos_voice_capsule_binary(out_bin)
        _MACOS_CAPSULE_BIN = compiled
        return compiled
    except Exception as err:
        _MACOS_CAPSULE_FAILED = True
        logger.warning("Failed to compile macOS voice capsule binary: %s", err)
        return None


def check_macos_microphone_status() -> str:
    """Return macOS microphone authorization status: authorized | not_determined | denied | restricted | unknown."""
    if os.environ.get("PYTEST_CURRENT_TEST") or platform.system().lower() != "darwin":
        return "authorized"
    binary = ensure_macos_voice_capsule_binary()
    if binary is None:
        return "unknown"
    try:
        import json

        res = subprocess.run(
            [str(binary), "--check-mic"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            data = json.loads(res.stdout.strip().splitlines()[-1])
            return str(data.get("status") or "unknown")
    except Exception:
        pass
    return "unknown"


def request_macos_microphone_access() -> bool:
    """Trigger the native macOS microphone permission prompt if not yet determined."""
    if os.environ.get("PYTEST_CURRENT_TEST") or platform.system().lower() != "darwin":
        return True
    binary = ensure_macos_voice_capsule_binary()
    if binary is None:
        return False
    try:
        import json

        res = subprocess.run(
            [str(binary), "--request-mic"],
            capture_output=True,
            text=True,
            timeout=65,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            data = json.loads(res.stdout.strip().splitlines()[-1])
            return bool(data.get("granted"))
    except Exception:
        pass
    return False


def prompt_macos_accessibility_access() -> bool:
    """Trigger the native macOS Accessibility trust prompt via AXIsProcessTrustedWithOptions."""
    if os.environ.get("PYTEST_CURRENT_TEST") or platform.system().lower() != "darwin":
        return True
    binary = ensure_macos_voice_capsule_binary()
    if binary is None:
        return False
    try:
        import json

        res = subprocess.run(
            [str(binary), "--prompt-accessibility"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            data = json.loads(res.stdout.strip().splitlines()[-1])
            return bool(data.get("trusted"))
    except Exception:
        pass
    return False


class VoiceCapsuleController:
    """Manages a single native screen-top voice capsule subprocess on macOS."""

    def __init__(self, *, on_exit=None):
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._on_exit = on_exit

    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def start(self, url: str, *, token: str = "") -> bool:
        binary = ensure_macos_voice_capsule_binary()
        if binary is None:
            return False
        self.stop()
        clean_token = (token or "").strip()
        cmd = [str(binary), "--url", url]
        if clean_token:
            cmd.append("--stdin-auth")
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
            )
            if clean_token and proc.stdin is not None:
                import json

                proc.stdin.write(json.dumps({"auth_token": clean_token}) + "\n")
                proc.stdin.flush()
        except OSError as err:
            logger.warning("Failed to start native voice capsule: %s", err)
            return False
        with self._lock:
            self._proc = proc

        def _watch() -> None:
            try:
                if proc.stderr is not None:
                    for raw_line in proc.stderr:
                        line = raw_line.strip()
                        if line:
                            logger.warning("voice_capsule: %s", line)
            except Exception:
                pass
            try:
                proc.wait()
            except Exception:
                pass
            with self._lock:
                if self._proc is proc:
                    self._proc = None
            if callable(self._on_exit):
                try:
                    self._on_exit()
                except Exception:
                    pass

        threading.Thread(target=_watch, name="xiaoyuan-voice-capsule-watch", daemon=True).start()
        return True

    def stop(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc is None:
            return
        try:
            if proc.stdin is not None:
                try:
                    proc.stdin.write("quit\n")
                    proc.stdin.flush()
                except OSError:
                    pass
                try:
                    proc.stdin.close()
                except OSError:
                    pass
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
        except Exception:
            pass
