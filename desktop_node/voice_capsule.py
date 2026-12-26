"""Native screen-top borderless floating voice capsule (macOS AppKit+WKWebView & Windows WinForms+WebView2).

Zero extra Python/audio dependencies: embeds the OS built-in browser engine (`WKWebView` on macOS,
Edge `WebView2` on Windows) inside a transparent, always-on-top, borderless top-center overlay
reusing the Xiaoyuan cloud voice page (`?mode=voice&mini=1&capsule=1&autostart=1`), its
browser-native WebRTC AEC, and persistent session cookies.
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
        panel.sharingType = .readOnly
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


_WINDOWS_CSPROJ_VOICE_CAPSULE = r'''<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>net48</TargetFramework>
    <OutputType>WinExe</OutputType>
    <UseWindowsForms>true</UseWindowsForms>
    <PlatformTarget>x64</PlatformTarget>
    <LangVersion>7.3</LangVersion>
    <AssemblyName>desktop-voice-capsule</AssemblyName>
    <AutoGenerateBindingRedirects>true</AutoGenerateBindingRedirects>
  </PropertyGroup>
  <ItemGroup>
    <Reference Include="System.Net.Http" />
    <Reference Include="System.Web.Extensions" />
  </ItemGroup>
  <ItemGroup>
    <PackageReference Include="Microsoft.Web.WebView2" Version="1.0.2903.40" />
    <PackageReference Include="Microsoft.NETFramework.ReferenceAssemblies.net48" Version="1.0.3" PrivateAssets="All" />
  </ItemGroup>
</Project>
'''

_WINDOWS_CSHARP_VOICE_CAPSULE = r'''using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace XiaoyuanVoiceCapsule
{
    internal sealed class CapsuleForm : Form
    {
        [StructLayout(LayoutKind.Sequential)]
        private struct MARGINS
        {
            public int Left;
            public int Right;
            public int Top;
            public int Bottom;
        }

        [DllImport("dwmapi.dll")]
        private static extern int DwmExtendFrameIntoClientArea(IntPtr hWnd, ref MARGINS pMarInset);

        private const int WS_EX_TOOLWINDOW = 0x00000080;

        private readonly Uri _targetUri;
        private readonly string _allowedHost;
        private readonly string _authToken;
        private readonly WebView2 _webView;
        private double _logicalWidth = 396.0;
        private double _logicalHeight = 74.0;
        private bool _inLoginMode = false;

        public CapsuleForm(Uri targetUri, string authToken)
        {
            _targetUri = targetUri;
            _allowedHost = (targetUri.Host ?? "").ToLowerInvariant();
            _authToken = (authToken ?? "").Trim();

            this.Text = "XiaoyuanVoiceCapsule";
            this.FormBorderStyle = FormBorderStyle.None;
            this.ShowInTaskbar = false;
            this.TopMost = true;
            this.StartPosition = FormStartPosition.Manual;
            this.BackColor = Color.Black;
            this.DoubleBuffered = true;

            _webView = new WebView2();
            _webView.Dock = DockStyle.Fill;
            _webView.DefaultBackgroundColor = Color.Transparent;
            this.Controls.Add(_webView);

            ApplyLogicalFrame(_logicalWidth, _logicalHeight);
        }

        protected override CreateParams CreateParams
        {
            get
            {
                CreateParams cp = base.CreateParams;
                cp.ExStyle |= WS_EX_TOOLWINDOW;
                return cp;
            }
        }

        protected override void OnHandleCreated(EventArgs e)
        {
            base.OnHandleCreated(e);
            ApplyDwmTransparency();
        }

        protected override async void OnShown(EventArgs e)
        {
            base.OnShown(e);
            ApplyDwmTransparency();
            ApplyLogicalFrame(_logicalWidth, _logicalHeight);
            StartStdinWatcher();
            await InitializeWebViewAsync();
        }

        private void ApplyDwmTransparency()
        {
            try
            {
                MARGINS margins = new MARGINS { Left = -1, Right = -1, Top = -1, Bottom = -1 };
                DwmExtendFrameIntoClientArea(this.Handle, ref margins);
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine("voice_capsule DWM transparency warning: " + ex.Message);
            }
        }

        private Rectangle TopCenterBounds(double logicalWidth, double logicalHeight)
        {
            double scale = this.DeviceDpi > 0 ? this.DeviceDpi / 96.0 : 1.0;
            Rectangle wa = Screen.PrimaryScreen != null
                ? Screen.PrimaryScreen.WorkingArea
                : new Rectangle(0, 0, 1440, 900);
            int maxW = Math.Max(260, wa.Width - 24);
            int maxH = Math.Max(68, wa.Height - 24);
            int w = Math.Max((int)Math.Round(260.0 * scale), Math.Min((int)Math.Round(logicalWidth * scale), maxW));
            int h = Math.Max((int)Math.Round(68.0 * scale), Math.Min((int)Math.Round(logicalHeight * scale), maxH));
            int x = wa.Left + (wa.Width - w) / 2;
            int y = wa.Top + (int)Math.Round(4.0 * scale);
            return new Rectangle(x, y, w, h);
        }

        private void ApplyLogicalFrame(double width, double height)
        {
            _logicalWidth = width;
            _logicalHeight = height;
            Rectangle next = TopCenterBounds(width, height);
            if (Math.Abs(next.Width - this.Width) < 2
                && Math.Abs(next.Height - this.Height) < 2
                && Math.Abs(next.X - this.Left) < 2
                && Math.Abs(next.Y - this.Top) < 2)
            {
                return;
            }
            this.Bounds = next;
        }

        private void StartStdinWatcher()
        {
            Thread t = new Thread(delegate()
            {
                try
                {
                    string line;
                    while ((line = Console.In.ReadLine()) != null)
                    {
                        if (line.Trim() == "quit")
                        {
                            break;
                        }
                    }
                }
                catch
                {
                }
                try
                {
                    if (!this.IsDisposed)
                    {
                        this.BeginInvoke((Action)delegate()
                        {
                            try { this.Close(); } catch { }
                        });
                    }
                }
                catch
                {
                }
            });
            t.IsBackground = true;
            t.Start();
        }

        private Uri BuildAuthExchangeUri()
        {
            try
            {
                UriBuilder ub = new UriBuilder(_targetUri);
                string bp = ub.Path ?? "/";
                if (bp.EndsWith("/"))
                {
                    bp = bp.Substring(0, bp.Length - 1);
                }
                ub.Path = bp + "/api/auth/desktop-session";
                ub.Query = "";
                ub.Fragment = "";
                return ub.Uri;
            }
            catch
            {
                return null;
            }
        }

        private async Task InitializeWebViewAsync()
        {
            try
            {
                string userDataDir = Path.Combine(
                    Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                    "Xiaoyuan",
                    "WebView2Capsule"
                );
                Directory.CreateDirectory(userDataDir);
                CoreWebView2EnvironmentOptions opts = new CoreWebView2EnvironmentOptions(
                    "--autoplay-policy=no-user-gesture-required"
                );
                CoreWebView2Environment env = await CoreWebView2Environment.CreateAsync(null, userDataDir, opts);
                await _webView.EnsureCoreWebView2Async(env);
                _webView.DefaultBackgroundColor = Color.Transparent;

                CoreWebView2 core = _webView.CoreWebView2;
                core.Settings.AreDefaultContextMenusEnabled = false;
                core.Settings.AreDevToolsEnabled = false;
                core.Settings.IsStatusBarEnabled = false;
                core.Settings.IsZoomControlEnabled = false;

                await core.AddScriptToExecuteOnDocumentCreatedAsync(
                    "(function(){"
                    + "if(!window.webkit)window.webkit={};"
                    + "if(!window.webkit.messageHandlers)window.webkit.messageHandlers={};"
                    + "window.webkit.messageHandlers.xiaoyuanCapsule={"
                    + "postMessage:function(payload){try{window.chrome.webview.postMessage(payload);}catch(e){}}"
                    + "};"
                    + "})();"
                );

                core.PermissionRequested += OnPermissionRequested;
                core.WebMessageReceived += OnWebMessageReceived;
                core.NavigationCompleted += OnNavigationCompleted;
                core.NewWindowRequested += OnNewWindowRequested;

                await BootstrapAuthThenLoadAsync(core);
            }
            catch (WebView2RuntimeNotFoundException ex)
            {
                Console.Error.WriteLine("voice_capsule WebView2 runtime not installed: " + ex.Message);
                Environment.Exit(3);
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine("voice_capsule WebView2 init failed: " + ex.Message);
                Environment.Exit(1);
            }
        }

        private async Task BootstrapAuthThenLoadAsync(CoreWebView2 core)
        {
            Uri exchangeUri = BuildAuthExchangeUri();
            if (!string.IsNullOrEmpty(_authToken) && exchangeUri != null)
            {
                try
                {
                    using (HttpClientHandler handler = new HttpClientHandler { UseCookies = false, AllowAutoRedirect = false })
                    using (HttpClient client = new HttpClient(handler))
                    {
                        client.Timeout = TimeSpan.FromSeconds(6);
                        using (HttpRequestMessage req = new HttpRequestMessage(HttpMethod.Post, exchangeUri))
                        {
                            req.Headers.TryAddWithoutValidation("Authorization", "Bearer " + _authToken);
                            req.Headers.TryAddWithoutValidation("X-Local-Settings", "1");
                            req.Content = new StringContent("{}", Encoding.UTF8, "application/json");
                            using (HttpResponseMessage resp = await client.SendAsync(req))
                            {
                                if (resp.StatusCode == HttpStatusCode.OK)
                                {
                                    IEnumerable<string> rawCookies;
                                    if (resp.Headers.TryGetValues("Set-Cookie", out rawCookies))
                                    {
                                        CookieContainer jar = new CookieContainer();
                                        foreach (string raw in rawCookies)
                                        {
                                            try { jar.SetCookies(exchangeUri, raw); } catch { }
                                        }
                                        foreach (Cookie c in jar.GetCookies(exchangeUri))
                                        {
                                            string domain = string.IsNullOrEmpty(c.Domain) ? exchangeUri.Host : c.Domain;
                                            string path = string.IsNullOrEmpty(c.Path) ? "/" : c.Path;
                                            CoreWebView2Cookie wc = core.CookieManager.CreateCookie(c.Name, c.Value, domain, path);
                                            wc.IsHttpOnly = c.HttpOnly;
                                            wc.IsSecure = c.Secure;
                                            if (c.Expires != DateTime.MinValue)
                                            {
                                                wc.Expires = c.Expires;
                                            }
                                            core.CookieManager.AddOrUpdateCookie(wc);
                                        }
                                    }
                                }
                                else
                                {
                                    Console.Error.WriteLine("voice_capsule desktop-session auth returned HTTP " + (int)resp.StatusCode);
                                }
                            }
                        }
                    }
                }
                catch (Exception ex)
                {
                    Console.Error.WriteLine("voice_capsule desktop-session auth failed: " + ex.Message);
                }
            }
            core.Navigate(_targetUri.AbsoluteUri);
        }

        private void OnPermissionRequested(object sender, CoreWebView2PermissionRequestedEventArgs e)
        {
            try
            {
                Uri origin = new Uri(e.Uri);
                string host = (origin.Host ?? "").ToLowerInvariant();
                if (!string.IsNullOrEmpty(_allowedHost)
                    && host == _allowedHost
                    && e.PermissionKind == CoreWebView2PermissionKind.Microphone)
                {
                    e.State = CoreWebView2PermissionState.Allow;
                    return;
                }
            }
            catch
            {
            }
            e.State = CoreWebView2PermissionState.Deny;
        }

        private void OnNewWindowRequested(object sender, CoreWebView2NewWindowRequestedEventArgs e)
        {
            e.Handled = true;
            try
            {
                if (!string.IsNullOrEmpty(e.Uri))
                {
                    Process.Start(new ProcessStartInfo(e.Uri) { UseShellExecute = true });
                }
            }
            catch
            {
            }
        }

        private void OnWebMessageReceived(object sender, CoreWebView2WebMessageReceivedEventArgs e)
        {
            try
            {
                JavaScriptSerializer serializer = new JavaScriptSerializer();
                Dictionary<string, object> body = serializer.Deserialize<Dictionary<string, object>>(e.WebMessageAsJson);
                if (body == null || !body.ContainsKey("type"))
                {
                    return;
                }
                string kind = Convert.ToString(body["type"]) ?? "";
                if (kind == "close")
                {
                    this.Close();
                    return;
                }
                if (kind == "openMicSettings")
                {
                    try
                    {
                        Process.Start(new ProcessStartInfo("ms-settings:privacy-microphone") { UseShellExecute = true });
                    }
                    catch
                    {
                    }
                    return;
                }
                if (kind == "resize" && !_inLoginMode)
                {
                    double w = body.ContainsKey("width") && body["width"] != null ? Convert.ToDouble(body["width"]) : _logicalWidth;
                    double h = body.ContainsKey("height") && body["height"] != null ? Convert.ToDouble(body["height"]) : _logicalHeight;
                    w = Math.Max(300.0, Math.Min(w, 440.0));
                    h = Math.Max(72.0, Math.Min(h, 340.0));
                    ApplyLogicalFrame(w, h);
                }
            }
            catch
            {
            }
        }

        private void OnNavigationCompleted(object sender, CoreWebView2NavigationCompletedEventArgs e)
        {
            if (!e.IsSuccess)
            {
                Console.Error.WriteLine("voice_capsule navigation failed: " + e.WebErrorStatus);
                return;
            }
            try
            {
                Uri current = _webView.Source;
                if (current == null)
                {
                    return;
                }
                string path = (current.AbsolutePath ?? "").ToLowerInvariant();
                bool isLogin = path.EndsWith("/login") || path.Contains("/login/");
                if (isLogin != _inLoginMode)
                {
                    _inLoginMode = isLogin;
                    if (isLogin)
                    {
                        ApplyLogicalFrame(400.0, 380.0);
                        this.Activate();
                    }
                    else
                    {
                        ApplyLogicalFrame(400.0, 78.0);
                        string query = current.Query ?? "";
                        if (!query.Contains("capsule=1"))
                        {
                            _webView.CoreWebView2.Navigate(_targetUri.AbsoluteUri);
                        }
                    }
                }
            }
            catch
            {
            }
        }
    }

    internal static class Program
    {
        [DllImport("user32.dll")]
        private static extern bool SetProcessDpiAwarenessContext(IntPtr dpiContext);

        [DllImport("user32.dll")]
        private static extern bool SetProcessDPIAware();

        [STAThread]
        private static int Main(string[] args)
        {
            ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12 | (SecurityProtocolType)12288;
            try
            {
                SetProcessDpiAwarenessContext(new IntPtr(-4));
            }
            catch
            {
                try { SetProcessDPIAware(); } catch { }
            }

            string urlStr = "";
            bool readTokenFromStdin = false;
            for (int i = 0; i < args.Length; i++)
            {
                if (args[i] == "--url" && i + 1 < args.Length)
                {
                    urlStr = args[i + 1];
                    i++;
                }
                else if (args[i] == "--stdin-auth")
                {
                    readTokenFromStdin = true;
                }
            }

            Uri targetUri;
            if (!Uri.TryCreate(urlStr, UriKind.Absolute, out targetUri)
                || (targetUri.Scheme != Uri.UriSchemeHttp && targetUri.Scheme != Uri.UriSchemeHttps))
            {
                Console.Error.WriteLine("Usage: desktop-voice-capsule.exe --url <https://...> [--stdin-auth]");
                return 2;
            }

            string initialToken = "";
            if (readTokenFromStdin)
            {
                try
                {
                    string firstLine = Console.In.ReadLine();
                    if (!string.IsNullOrEmpty(firstLine))
                    {
                        JavaScriptSerializer serializer = new JavaScriptSerializer();
                        Dictionary<string, object> obj = serializer.Deserialize<Dictionary<string, object>>(firstLine);
                        if (obj != null && obj.ContainsKey("auth_token") && obj["auth_token"] != null)
                        {
                            initialToken = Convert.ToString(obj["auth_token"]) ?? "";
                        }
                    }
                }
                catch
                {
                }
            }

            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new CapsuleForm(targetUri, initialToken));
            return 0;
        }
    }
}
'''

WINDOWS_CSHARP_VOICE_CAPSULE_SOURCE = _WINDOWS_CSHARP_VOICE_CAPSULE
_WINDOWS_CAPSULE_BIN: Path | None = None
_WINDOWS_CAPSULE_FAILED = False


def _find_prebuilt_windows_voice_capsule_binary() -> Path | None:
    """Locate a pre-compiled `desktop-voice-capsule.exe` inside the PyInstaller bundle or package tree."""
    candidates: list[Path] = []
    env_bin = os.environ.get("XIAOYUAN_VOICE_CAPSULE_BIN", "").strip()
    if env_bin:
        candidates.append(Path(env_bin).expanduser())
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        base = Path(meipass)
        candidates.extend([
            base / "desktop_node" / "bin" / "win_capsule" / "desktop-voice-capsule.exe",
            base / "desktop_node" / "bin" / "desktop-voice-capsule.exe",
            base / "desktop-voice-capsule.exe",
        ])
    try:
        exe_dir = Path(sys.executable).resolve().parent
        candidates.extend([
            exe_dir / "win_capsule" / "desktop-voice-capsule.exe",
            exe_dir / "desktop-voice-capsule.exe",
        ])
    except OSError:
        pass
    pkg_dir = Path(__file__).resolve().parent
    candidates.extend([
        pkg_dir / "bin" / "win_capsule" / "desktop-voice-capsule.exe",
        pkg_dir / "bin" / "desktop-voice-capsule.exe",
    ])
    for cand in candidates:
        try:
            if cand.is_file():
                return cand
        except OSError:
            continue
    return None


def compile_windows_voice_capsule_binary(output_dir: Path) -> Path:
    """Compile the Windows .NET 4.8 WinForms+WebView2 voice capsule helper via `dotnet build`."""
    dotnet = shutil.which("dotnet")
    if not dotnet:
        raise RuntimeError("dotnet CLI not found; cannot compile desktop-voice-capsule.exe")
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    proj_dir = output_dir.parent / f"{output_dir.name}_src"
    shutil.rmtree(proj_dir, ignore_errors=True)
    proj_dir.mkdir(parents=True, exist_ok=True)
    csproj = proj_dir / "desktop-voice-capsule.csproj"
    program_cs = proj_dir / "Program.cs"
    csproj.write_text(_WINDOWS_CSPROJ_VOICE_CAPSULE, encoding="utf-8")
    program_cs.write_text(_WINDOWS_CSHARP_VOICE_CAPSULE, encoding="utf-8")
    try:
        subprocess.run(
            [dotnet, "build", str(csproj), "-c", "Release", "-o", str(output_dir)],
            check=True,
            timeout=180,
        )
        exe_path = output_dir / "desktop-voice-capsule.exe"
        if not exe_path.is_file():
            raise RuntimeError(f"Expected compiled binary not found: {exe_path}")
        native_loader = output_dir / "runtimes" / "win-x64" / "native" / "WebView2Loader.dll"
        if native_loader.is_file() and not (output_dir / "WebView2Loader.dll").is_file():
            shutil.copy2(native_loader, output_dir / "WebView2Loader.dll")
        # Drop unneeded PDB/XML debug files to keep bundle lean.
        for pattern in ("*.pdb", "*.xml"):
            for junk in output_dir.glob(pattern):
                junk.unlink(missing_ok=True)
        return exe_path
    finally:
        shutil.rmtree(proj_dir, ignore_errors=True)


def ensure_windows_voice_capsule_binary() -> Path | None:
    """Return a ready `desktop-voice-capsule.exe` on Windows, preferring pre-compiled bundle binary."""
    global _WINDOWS_CAPSULE_BIN, _WINDOWS_CAPSULE_FAILED
    if platform.system().lower() != "windows":
        return None
    if _WINDOWS_CAPSULE_BIN is not None and _WINDOWS_CAPSULE_BIN.is_file():
        return _WINDOWS_CAPSULE_BIN
    prebuilt = _find_prebuilt_windows_voice_capsule_binary()
    if prebuilt is not None:
        _WINDOWS_CAPSULE_BIN = prebuilt
        return prebuilt
    if _WINDOWS_CAPSULE_FAILED:
        return None
    digest = hashlib.sha256(
        (_WINDOWS_CSPROJ_VOICE_CAPSULE + _WINDOWS_CSHARP_VOICE_CAPSULE).encode("utf-8")
    ).hexdigest()[:12]
    out_dir = Path.home() / ".xiaoyuan" / "bin" / f"win-capsule-{digest}"
    out_exe = out_dir / "desktop-voice-capsule.exe"
    if out_exe.is_file():
        _WINDOWS_CAPSULE_BIN = out_exe
        return out_exe
    try:
        compiled = compile_windows_voice_capsule_binary(out_dir)
        _WINDOWS_CAPSULE_BIN = compiled
        return compiled
    except Exception as err:
        _WINDOWS_CAPSULE_FAILED = True
        logger.warning("Failed to compile Windows voice capsule binary: %s", err)
        return None


def ensure_voice_capsule_binary() -> Path | None:
    """Return the native screen-top voice capsule binary for the current OS (macOS or Windows)."""
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        return ensure_macos_voice_capsule_binary()
    if sys_name == "windows":
        return ensure_windows_voice_capsule_binary()
    return None


class VoiceCapsuleController:
    """Manages a single native screen-top voice capsule subprocess (macOS / Windows)."""

    def __init__(self, *, on_exit=None, on_fallback=None):
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._on_exit = on_exit
        self._on_fallback = on_fallback

    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def start(self, url: str, *, token: str = "") -> bool:
        binary = ensure_voice_capsule_binary()
        if binary is None:
            return False
        self.stop()
        clean_token = (token or "").strip()
        cmd = [str(binary), "--url", url]
        if clean_token:
            cmd.append("--stdin-auth")
        popen_kwargs: dict[str, object] = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
        }
        if platform.system().lower() == "windows":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen(cmd, **popen_kwargs)  # type: ignore[call-overload]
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
            rc = None
            try:
                rc = proc.wait()
            except Exception:
                pass
            with self._lock:
                if self._proc is proc:
                    self._proc = None
            if rc == 3 and platform.system().lower() == "windows" and callable(self._on_fallback):
                try:
                    self._on_fallback(url)
                except Exception:
                    pass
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
