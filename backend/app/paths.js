(function () {
  "use strict";
  const baseMeta = document.querySelector('meta[name="app-base-path"]');
  const basePath = (baseMeta?.content || "").replace(/\/$/, "");
  function markDesktopShell() {
    try {
      const qs = new URLSearchParams(location.search);
      const isShell = document.documentElement.dataset.desktopShell === "1"
        || qs.get("desktop_shell") === "1"
        || Boolean(window.pywebview)
        || /XiaoyuanDesktop/i.test(navigator.userAgent || "")
        || sessionStorage.getItem("xiaoyuan.desktopShell") === "1";
      if (isShell) {
        document.documentElement.dataset.desktopShell = "1";
        sessionStorage.setItem("xiaoyuan.desktopShell", "1");
      }
      const isAndroid = document.documentElement.dataset.androidShell === "1"
        || Boolean(window.XiaoyuanAndroid)
        || /XiaoyuanAndroid/i.test(navigator.userAgent || "")
        || sessionStorage.getItem("xiaoyuan.androidShell") === "1";
      if (isAndroid) {
        document.documentElement.dataset.androidShell = "1";
        sessionStorage.setItem("xiaoyuan.androidShell", "1");
      }
    } catch { /* ignore */ }
  }
  markDesktopShell();
  window.addEventListener("pywebviewready", markDesktopShell, { once: true });
  function path(value) {
    if (!value.startsWith("/") || value.startsWith("//")) throw new Error("需要应用内路径");
    if (basePath && (value === basePath || value.startsWith(basePath + "/"))) return value;
    return basePath + value;
  }
  function localLink(value) {
    const url = new URL(value, location.origin);
    if (url.origin === "null" || url.origin !== location.origin || url.username || url.password) return null;
    url.pathname = path(url.pathname);
    return url;
  }
  async function apiFetch(value, options) {
    const resolved = path(value);
    const res = await fetch(resolved, options);
    if (res.status === 401 && !resolved.endsWith("/api/auth/login") && location.pathname !== path("/login")) {
      const data = await res.clone().json().catch(() => null);
      if (data?.detail?.code === "passcode_required") {
        const next = encodeURIComponent(location.pathname + location.search);
        location.replace(`${path("/login")}?next=${next}`);
      }
    }
    return res;
  }
  window.assistantPaths = Object.freeze({
    path,
    localLink,
    routePath: () => basePath ? location.pathname.slice(basePath.length) || "/" : location.pathname,
    fetch: apiFetch,
  });
})();
