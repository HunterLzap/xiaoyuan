/* Shared zero-dependency script for /login and /download pages. */
(function () {
  "use strict";

  function syncAppearance() {
    try {
      const saved = localStorage.getItem("atoms3r.appearance") || localStorage.getItem("xiaoyuan.appearance");
      const mode = ["classic", "island", "swiss", "industrial"].includes(saved) ? saved : "classic";
      document.documentElement.dataset.appearance = mode;
      if (saved === mode && !localStorage.getItem("atoms3r.appearance")) {
        localStorage.setItem("atoms3r.appearance", mode);
      }
    } catch { /* Keep the HTML default when storage is unavailable. */ }
  }
  syncAppearance();
  window.addEventListener("storage", event => {
    if (!event.key || event.key === "atoms3r.appearance" || event.key === "xiaoyuan.appearance") syncAppearance();
  });
  window.addEventListener("pageshow", syncAppearance);
})();

document.addEventListener("DOMContentLoaded", function initPage() {
  "use strict";
  // ---- 1. Passcode Login Page (/login) ----
  const loginForm = document.getElementById("loginForm");
  if (loginForm) {
    const base = (loginForm.dataset.base || "").replace(/\/$/, "");
    const input = document.getElementById("passcode");
    const btn = document.getElementById("submitBtn");
    const err = document.getElementById("err");

    loginForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      err.textContent = "";
      const code = (input.value || "").trim();
      if (!code) return;
        const params = new URLSearchParams(window.location.search);
        const next = params.get("next") || `${base}/`;
        const safeNext = next.startsWith("/") && !next.startsWith("//") ? next : `${base}/`;
        btn.disabled = true;
        try {
          const res = await fetch(`${base}/api/auth/login`, {
            method: "POST",
            headers: { "Content-Type": "application/json", "x-local-settings": "1" },
            body: JSON.stringify({ passcode: code, next: safeNext }),
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) {
            err.textContent = data?.detail?.message || "口令错误，请重试。";
            input.select();
            return;
          }
          const target = typeof data?.redirect_url === "string" && data.redirect_url.startsWith("/") && !data.redirect_url.startsWith("//")
            ? data.redirect_url
            : safeNext;
          window.location.replace(target);
        } catch {
          err.textContent = "网络异常，请稍后重试。";
        } finally {
          btn.disabled = false;
        }
    });
    return;
  }

  // ---- 2. Download Page (/download) ----
  const desktopBtn = document.getElementById("desktopPrimaryBtn");
  if (!desktopBtn) return;

  const baseMeta = document.querySelector('meta[name="app-base-path"]');
  const basePath = (baseMeta && baseMeta.getAttribute("content") || "").replace(/\/$/, "");
  const switchBtn = document.getElementById("desktopSwitchBtn");
  const desktopTitle = document.getElementById("desktopTitle");
  const desktopMeta = document.getElementById("desktopMeta");
  const androidBtn = document.getElementById("androidPrimaryBtn");
  const androidMeta = document.getElementById("androidMeta");
  const androidQrBox = document.getElementById("androidQrBox");
  const historyList = document.getElementById("historyList");

  const isWin = /windows/i.test(navigator.userAgent || "");
  let selectedDesktop = isWin ? "windows-x64" : "macos-arm64";
  let releaseData = null;

  function formatBytes(bytes) {
    if (!bytes || bytes <= 0) return "";
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }

  function renderDesktop() {
    const isMac = selectedDesktop === "macos-arm64";
    desktopTitle.textContent = isMac ? "Mac 托盘助手" : "Windows 托盘助手";
    switchBtn.textContent = isMac ? "切换到 Windows 版" : "切换到 macOS 版";

    const info = releaseData?.platforms?.[selectedDesktop]?.latest;
    if (info && info.download_url) {
      desktopBtn.textContent = isMac
        ? `下载 macOS 版 (v${info.version})`
        : `下载 Windows 版 (v${info.version})`;
      desktopBtn.href = info.download_url;
      desktopBtn.removeAttribute("aria-disabled");
      const parts = [isMac ? "Apple Silicon" : "64 位 Windows", formatBytes(info.size_bytes)];
      if (info.published_at) parts.push(info.published_at.slice(0, 10));
      desktopMeta.textContent = parts.filter(Boolean).join(" · ");
    } else {
      desktopBtn.textContent = isMac ? "macOS 版暂未发布" : "Windows 版暂未发布";
      desktopBtn.href = "#";
      desktopBtn.setAttribute("aria-disabled", "true");
      desktopMeta.textContent = "新版本构建完成后将自动出现在此处。";
    }
  }

  function renderAndroid() {
    const info = releaseData?.platforms?.android?.latest;
    if (info && info.download_url) {
      androidBtn.textContent = `下载 Android APK (v${info.version})`;
      androidBtn.href = info.download_url;
      androidBtn.removeAttribute("aria-disabled");
      const parts = [formatBytes(info.size_bytes), info.published_at ? info.published_at.slice(0, 10) : ""];
      androidMeta.textContent = parts.filter(Boolean).join(" · ");
      const qrImg = document.createElement("img");
      qrImg.src = `${basePath}/api/releases/qr?platform=android&v=${encodeURIComponent(info.version)}`;
      qrImg.alt = "扫码下载 Android APK";
      qrImg.width = 128;
      qrImg.height = 128;
      qrImg.style.display = "block";
      androidQrBox.innerHTML = "";
      androidQrBox.append(qrImg);
    } else {
      androidBtn.textContent = "Android 版暂未发布";
      androidBtn.href = "#";
      androidBtn.setAttribute("aria-disabled", "true");
      androidMeta.textContent = "推送版本标签后将自动构建并生成下载二维码。";
      androidQrBox.innerHTML = '<span class="qr-empty">暂无安装包</span>';
    }
  }

  function renderHistory() {
    historyList.innerHTML = "";
    const platforms = releaseData?.platforms || {};
    let total = 0;
    for (const key of ["macos-arm64", "windows-x64", "android"]) {
      const p = platforms[key];
      if (!p || !Array.isArray(p.history) || !p.history.length) continue;
      total += p.history.length;
      const group = document.createElement("div");
      group.className = "history-group";
      const h3 = document.createElement("h3");
      h3.textContent = p.label || key;
      group.append(h3);
      for (const item of p.history) {
        const row = document.createElement("div");
        row.className = "history-row";
        const left = document.createElement("span");
        const activeMark = item.version === p.active_version ? "（当前生效）" : "";
        left.textContent = `v${item.version}${activeMark} · ${formatBytes(item.size_bytes)} · ${(item.published_at || "").slice(0, 10)}`;
        const link = document.createElement("a");
        link.href = item.download_url;
        link.textContent = "下载";
        row.append(left, link);
        if (item.notes) {
          const notes = document.createElement("div");
          notes.className = "history-notes";
          notes.textContent = item.notes;
          row.append(notes);
        }
        group.append(row);
      }
      historyList.append(group);
    }
    if (!total) {
      const p = document.createElement("p");
      p.className = "meta-line";
      p.textContent = "尚无已发布的客户端历史版本。";
      historyList.append(p);
    }
  }

  switchBtn.addEventListener("click", () => {
    selectedDesktop = selectedDesktop === "macos-arm64" ? "windows-x64" : "macos-arm64";
    renderDesktop();
  });

  const apiFetch = window.assistantPaths?.fetch
    ? (p, opts) => window.assistantPaths.fetch(p, opts)
    : (p, opts) => fetch(`${basePath}${p}`, opts);

  apiFetch("/api/releases")
    .then(async r => {
      if (r.status === 401) {
        const data = await r.clone().json().catch(() => null);
        if (data?.detail?.code === "passcode_required") {
          const next = encodeURIComponent(location.pathname + location.search);
          location.replace(`${basePath}/login?next=${next}`);
          return null;
        }
      }
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return r.json();
    })
    .then(data => {
      if (!data) return;
      releaseData = data;
      renderDesktop();
      renderAndroid();
      renderHistory();
    })
    .catch(() => {
      desktopBtn.textContent = "版本信息读取失败";
      desktopBtn.href = "#";
      desktopBtn.setAttribute("aria-disabled", "true");
      desktopMeta.textContent = "暂时无法读取版本信息，请刷新页面重试。";
      androidBtn.textContent = "版本信息读取失败";
      androidBtn.href = "#";
      androidBtn.setAttribute("aria-disabled", "true");
      androidMeta.textContent = "暂时无法读取版本信息，请刷新页面重试。";
      historyList.innerHTML = '<p class="meta-line">暂时无法加载版本记录，请刷新重试。</p>';
    });
}, { once: true });
