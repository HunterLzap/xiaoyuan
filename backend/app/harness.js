/* Minimalist unified frontend controller for Capabilities (Builtin/HTTP/MCP/Skills), Memories, and Eval. */
(() => {
  const $ = (id) => document.getElementById(id);
  const apiUrl = (path) => (window.assistantPaths && typeof window.assistantPaths.path === "function" ? window.assistantPaths.path(path) : path);
  const confirmAction = (opts) => (typeof window.appConfirm === "function" ? window.appConfirm(opts) : Promise.resolve(window.confirm(typeof opts === "string" ? opts : opts.message)));

  async function apiJson(path, options = {}) {
    const method = (options.method || "GET").toUpperCase();
    const headers = { ...(options.headers || {}) };
    if (method !== "GET" && method !== "HEAD") {
      headers["X-Local-Settings"] = "1";
      if (options.body && !headers["Content-Type"]) {
        headers["Content-Type"] = "application/json";
      }
    }
    const doFetch = window.assistantPaths && typeof window.assistantPaths.fetch === "function"
      ? (p, opts) => window.assistantPaths.fetch(p, opts)
      : (p, opts) => fetch(apiUrl(p), opts);
    const resp = await doFetch(path, { ...options, method, headers });
    if (resp.status === 204) return null;
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      const msg = (data && data.detail && data.detail.message) || data.message || `请求失败 (${resp.status})`;
      throw new Error(msg);
    }
    return data;
  }

  function h(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function iconSvg(symbolId) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("aria-hidden", "true");
    const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    use.setAttribute("href", `#${symbolId}`);
    svg.append(use);
    return svg;
  }

  function showCapNotice(text, isError = false) {
    const el = $("harness-cap-notice");
    if (!el) return;
    if (!text) {
      el.hidden = true;
      el.textContent = "";
      return;
    }
    el.hidden = false;
    el.textContent = text;
    el.classList.toggle("is-error", isError);
  }

  // Global floating row menu ("···")
  let activeMenuEl = null;
  function closeAllMenus() {
    if (activeMenuEl) {
      activeMenuEl.remove();
      activeMenuEl = null;
    }
    const addMenu = $("cap-add-menu");
    const addBtn = $("cap-add-trigger");
    if (addMenu && !addMenu.hidden) {
      addMenu.hidden = true;
      if (addBtn) addBtn.setAttribute("aria-expanded", "false");
    }
  }

  function openRowMenu(anchorBtn, items) {
    closeAllMenus();
    const menu = h("div", "slim-dropdown slim-floating-menu");
    menu.setAttribute("role", "menu");
    for (const item of items) {
      if (item.href) {
        const a = h("a", item.danger ? "is-danger" : "", item.label);
        a.href = item.href;
        if (item.download) a.download = item.download;
        a.setAttribute("role", "menuitem");
        a.addEventListener("click", () => closeAllMenus());
        menu.append(a);
      } else {
        const btn = h("button", item.danger ? "is-danger" : "", item.label);
        btn.type = "button";
        btn.setAttribute("role", "menuitem");
        btn.addEventListener("click", () => {
          closeAllMenus();
          item.onClick();
        });
        menu.append(btn);
      }
    }
    document.body.append(menu);
    const rect = anchorBtn.getBoundingClientRect();
    const mw = menu.offsetWidth || 136;
    const mh = menu.offsetHeight || 120;
    const left = Math.min(Math.max(8, rect.right - mw), window.innerWidth - mw - 8);
    const top = rect.bottom + 4 + mh > window.innerHeight ? Math.max(8, rect.top - mh - 4) : rect.bottom + 4;
    menu.style.left = `${left}px`;
    menu.style.top = `${top}px`;
    activeMenuEl = menu;
  }

  document.addEventListener("click", (e) => {
    if (activeMenuEl && !activeMenuEl.contains(e.target) && !e.target.closest(".slim-more-trigger")) {
      activeMenuEl.remove();
      activeMenuEl = null;
    }
    const wrap = $("cap-add-menu-wrap");
    if (wrap && !wrap.contains(e.target)) {
      const m = $("cap-add-menu");
      if (m) m.hidden = true;
      if ($("cap-add-trigger")) $("cap-add-trigger").setAttribute("aria-expanded", "false");
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeAllMenus();
  });

  // ------------------------------------------------------------------
  // 1. Unified Minimalist Capabilities List (Builtin + HTTP + MCP + Skills)
  // ------------------------------------------------------------------
  const BUILTIN_META = {
    web_search: { label: "联网搜索", desc: "搜索实时新闻、价格与公开网页资料", icon: "i-search" },
    desktop_control: { label: "个人电脑操控", desc: "查看屏幕与控件树，按确认规则操控键鼠和应用", icon: "i-laptop" },
    search_m5stack: { label: "M5Stack 资料", desc: "检索 M5Stack 官方硬件、引脚与 SDK 文档", icon: "i-book" },
  };
  const BUILTIN_HIDDEN = new Set(["get_weather", "search_personal_knowledge"]);

  async function saveRealtimeFlag(patch) {
    const cur = await apiJson("/api/settings");
    const payload = {
      voice_mode: cur.voice_mode || "realtime",
      rt_provider: cur.rt_provider || "bailian",
      rt_endpoint: cur.rt_endpoint || "",
      rt_workspace: cur.rt_workspace || "",
      rt_model: cur.rt_model || "qwen-audio-3.1-realtime-flash",
      rt_voice: cur.rt_voice || "Tina",
      rt_asr_model: cur.rt_asr_model || "whisper-1",
      rt_silence_gate_rms: Number(cur.rt_silence_gate_rms ?? 120),
      rt_defer_response_until_transcript: Boolean(cur.rt_defer_response_until_transcript),
      rt_ack_enabled: cur.rt_ack_enabled !== false,
      ...patch,
    };
    await apiJson("/api/settings/connections", { method: "PUT", body: JSON.stringify(payload) });
  }

  let builtinTools = [];
  let rtSettings = { rt_defer_response_until_transcript: false, rt_ack_enabled: true, rt_ack_status: "" };
  let mcpServers = [];
  let skills = [];
  let activeCapFilter = "all";
  let capSearchQuery = "";

  async function loadAllCapabilities() {
    const list = $("cap-unified-list");
    if (!list) return;
    try {
      const [toolsRes, mcpRes, skillsRes, settingsRes] = await Promise.all([
        apiJson("/api/tools").catch(() => ({ tools: [] })),
        apiJson("/api/mcp/servers").catch(() => ({ servers: [] })),
        apiJson("/api/skills").catch(() => ({ skills: [] })),
        apiJson("/api/settings").catch(() => ({})),
      ]);
      builtinTools = (Array.isArray(toolsRes.tools) ? toolsRes.tools : []).filter((t) => !BUILTIN_HIDDEN.has(t.name));
      rtSettings = {
        rt_defer_response_until_transcript: Boolean(settingsRes.rt_defer_response_until_transcript),
        rt_ack_enabled: settingsRes.rt_ack_enabled !== false,
        rt_ack_status: $("rt-ack-status")?.textContent?.trim() || "",
      };
      mcpServers = Array.isArray(mcpRes.servers) ? mcpRes.servers : [];
      skills = Array.isArray(skillsRes.skills) ? skillsRes.skills : [];
      renderUnifiedCapabilities();
    } catch (err) {
      list.replaceChildren(h("p", "slim-empty", err.message || "加载失败"));
    }
  }

  function makeToggle(checked, ariaLabel, onChange) {
    const label = h("label", "switch");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.checked = Boolean(checked);
    input.setAttribute("aria-label", ariaLabel);
    input.addEventListener("change", () => onChange(input));
    label.append(input, h("span", "switch-track"));
    return label;
  }

  function makeMoreBtn(ariaLabel, getMenuItems) {
    const btn = h("button", "icon-button slim-more-trigger");
    btn.type = "button";
    btn.setAttribute("aria-label", ariaLabel);
    btn.append(iconSvg("i-more"));
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      openRowMenu(btn, getMenuItems());
    });
    return btn;
  }

  function renderUnifiedCapabilities() {
    const list = $("cap-unified-list");
    if (!list) return;

    const rows = [];
    for (const t of builtinTools) {
      const isHttp = t.kind === "http";
      const meta = BUILTIN_META[t.name] || { label: t.name, desc: t.description || "", icon: "i-wrench" };
      rows.push({
        group: "builtin",
        icon: isHttp ? "i-wrench" : meta.icon,
        name: meta.label,
        desc: isHttp ? (t.description || t.url || "自定义 HTTP 接口") : meta.desc,
        source: isHttp ? "接口" : "内置",
        enabled: Boolean(t.enabled),
        onToggle: async (input) => {
          try {
            await apiJson(`/api/tools/${encodeURIComponent(t.name)}/enabled`, {
              method: "PUT",
              body: JSON.stringify({ enabled: input.checked }),
            });
            t.enabled = input.checked;
          } catch (err) {
            input.checked = !input.checked;
            showCapNotice(err.message || "切换失败", true);
          }
        },
        menuItems: () => {
          if (isHttp) {
            return [
              { label: "编辑接口", onClick: () => $("tool-new")?.click() },
              {
                label: "删除",
                danger: true,
                onClick: async () => {
                  if (!(await confirmAction({ title: "删除接口", message: `确定删除接口「${t.name}」？`, confirmText: "删除", danger: true }))) return;
                  await apiJson(`/api/tools/${encodeURIComponent(t.name)}`, { method: "DELETE" });
                  await loadAllCapabilities();
                },
              },
            ];
          }
          if (t.name === "desktop_control") {
            return [
              { label: "管理电脑设备", onClick: () => document.querySelector('#settings-nav [data-view="devices"]')?.click() },
              { label: "配置操控模型", onClick: () => document.querySelector('#settings-nav [data-view="connections"]')?.click() },
            ];
          }
          return [];
        },
      });
    }

    rows.push({
      group: "builtin",
      icon: "i-cpu",
      name: "按需加载工具",
      desc: "语音对话先等完整转写再按需加载工具",
      source: "内置",
      enabled: Boolean(rtSettings.rt_defer_response_until_transcript),
      onToggle: async (input) => {
        try {
          await saveRealtimeFlag({ rt_defer_response_until_transcript: input.checked });
          rtSettings.rt_defer_response_until_transcript = input.checked;
          if ($("rt_defer_response_until_transcript")) $("rt_defer_response_until_transcript").checked = input.checked;
        } catch (err) {
          input.checked = !input.checked;
          showCapNotice(err.message || "保存失败", true);
        }
      },
      menuItems: () => [],
    });

    rows.push({
      group: "builtin",
      icon: "i-mic",
      name: "工具等待播报首响",
      desc: rtSettings.rt_ack_status || "执行耗时工具时先播报简短过渡语",
      source: "内置",
      enabled: Boolean(rtSettings.rt_ack_enabled),
      onToggle: async (input) => {
        try {
          await saveRealtimeFlag({ rt_ack_enabled: input.checked });
          rtSettings.rt_ack_enabled = input.checked;
          if ($("rt_ack_enabled")) $("rt_ack_enabled").checked = input.checked;
        } catch (err) {
          input.checked = !input.checked;
          showCapNotice(err.message || "保存失败", true);
        }
      },
      menuItems: () => [
        {
          label: "生成首响缓存",
          onClick: () => {
            const btn = $("rt-ack-generate");
            if (btn) {
              btn.disabled = false;
              btn.click();
              showCapNotice("正在生成首响缓存…");
            }
          },
        },
      ],
    });

    for (const srv of mcpServers) {
      const statusText = srv.status === "connected" ? `MCP · ${srv.enabled_tool_count}/${srv.tool_count}` : (srv.status === "error" ? "MCP · 异常" : "MCP");
      rows.push({
        group: "mcp",
        icon: "i-plug",
        name: srv.name,
        desc: srv.description || srv.url,
        source: statusText,
        enabled: Boolean(srv.enabled),
        onToggle: async (input) => {
          try {
            await apiJson(`/api/mcp/servers/${encodeURIComponent(srv.server_id)}/enabled`, {
              method: "PUT",
              body: JSON.stringify({ enabled: input.checked }),
            });
            srv.enabled = input.checked;
          } catch (err) {
            input.checked = !input.checked;
            showCapNotice(err.message || "切换失败", true);
          }
        },
        menuItems: () => {
          const items = [
            {
              label: "同步工具",
              onClick: async () => {
                try {
                  await apiJson(`/api/mcp/servers/${encodeURIComponent(srv.server_id)}/sync`, { method: "POST" });
                  showCapNotice(`已同步 ${srv.name}`);
                } catch (err) {
                  showCapNotice(err.message || "同步失败", true);
                }
                await loadAllCapabilities();
              },
            },
          ];
          if (srv.tools && srv.tools.length) {
            items.push({ label: `工具权限 (${srv.tools.length})`, onClick: () => openMcpToolsDialog(srv) });
          }
          items.push(
            { label: "编辑", onClick: () => openMcpDialog(srv) },
            {
              label: "删除",
              danger: true,
              onClick: async () => {
                if (!(await confirmAction({ title: "删除 MCP", message: `确定删除 MCP「${srv.name}」？`, confirmText: "删除", danger: true }))) return;
                await apiJson(`/api/mcp/servers/${encodeURIComponent(srv.server_id)}`, { method: "DELETE" });
                await loadAllCapabilities();
              },
            },
          );
          return items;
        },
      });
    }

    for (const sk of skills) {
      rows.push({
        group: "skills",
        icon: "i-book",
        name: sk.name,
        desc: sk.description,
        source: sk.builtin ? "内置" : "个人",
        enabled: Boolean(sk.enabled),
        onToggle: async (input) => {
          try {
            await apiJson(`/api/skills/${encodeURIComponent(sk.skill_id)}/enabled`, {
              method: "PUT",
              body: JSON.stringify({ enabled: input.checked }),
            });
            sk.enabled = input.checked;
          } catch (err) {
            input.checked = !input.checked;
            showCapNotice(err.message || "切换失败", true);
          }
        },
        menuItems: () => [
          { label: "编辑", onClick: () => openSkillDialog(sk) },
          { label: "导出 .md", href: apiUrl(`/api/skills/${encodeURIComponent(sk.skill_id)}/export-md`), download: `${sk.slug}.SKILL.md` },
          {
            label: "删除",
            danger: true,
            onClick: async () => {
              if (!(await confirmAction({ title: "删除技能", message: `确定删除技能「${sk.name}」？`, confirmText: "删除", danger: true }))) return;
              await apiJson(`/api/skills/${encodeURIComponent(sk.skill_id)}`, { method: "DELETE" });
              await loadAllCapabilities();
            },
          },
        ],
      });
    }

    if ($("cap-count-all")) $("cap-count-all").textContent = String(rows.length);
    if ($("cap-count-builtin")) $("cap-count-builtin").textContent = String(builtinTools.length + 2);
    if ($("cap-count-mcp")) $("cap-count-mcp").textContent = String(mcpServers.length);
    if ($("cap-count-skills")) $("cap-count-skills").textContent = String(skills.length);

    const q = capSearchQuery.trim().toLowerCase();
    const visible = rows.filter((r) => {
      if (activeCapFilter !== "all" && r.group !== activeCapFilter) return false;
      if (q && !r.name.toLowerCase().includes(q) && !r.desc.toLowerCase().includes(q)) return false;
      return true;
    });

    if (!visible.length) {
      list.replaceChildren(h("p", "slim-empty", q ? "没有匹配的能力" : "暂无项目，可点击右上角「添加」"));
      return;
    }

    const frag = document.createDocumentFragment();
    for (const item of visible) {
      const row = h("div", "slim-row");
      row.setAttribute("role", "listitem");
      const iconBox = h("span", "slim-row-icon");
      iconBox.append(iconSvg(item.icon));
      const main = h("div", "slim-row-main");
      main.append(h("div", "slim-row-title", item.name));
      main.append(h("div", "slim-row-desc", item.desc));
      const right = h("div", "slim-row-right");
      right.append(h("span", "slim-row-meta", item.source));
      right.append(makeToggle(item.enabled, `启用 ${item.name}`, item.onToggle));
      const items = item.menuItems();
      if (items.length) {
        right.append(makeMoreBtn(`${item.name} 更多操作`, item.menuItems));
      } else {
        right.append(h("span", "slim-more-spacer"));
      }
      row.append(iconBox, main, right);
      frag.append(row);
    }
    list.replaceChildren(frag);
  }

  if ($("cap-filter-bar")) {
    $("cap-filter-bar").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-cap-filter]");
      if (!btn) return;
      activeCapFilter = btn.dataset.capFilter || "all";
      for (const el of $("cap-filter-bar").querySelectorAll("[data-cap-filter]")) {
        el.classList.toggle("is-active", el === btn);
      }
      renderUnifiedCapabilities();
    });
  }
  if ($("cap-search-input")) {
    $("cap-search-input").addEventListener("input", (e) => {
      capSearchQuery = e.target.value || "";
      renderUnifiedCapabilities();
    });
  }
  if ($("cap-add-trigger") && $("cap-add-menu")) {
    $("cap-add-trigger").addEventListener("click", (e) => {
      e.stopPropagation();
      const menu = $("cap-add-menu");
      const next = menu.hidden;
      closeAllMenus();
      menu.hidden = !next;
      $("cap-add-trigger").setAttribute("aria-expanded", String(next));
    });
  }
  if ($("cap-add-http-btn")) {
    $("cap-add-http-btn").addEventListener("click", () => {
      closeAllMenus();
      $("tool-new")?.click();
    });
  }

  // ------------------------------------------------------------------
  // 2. MCP Dialogs
  // ------------------------------------------------------------------
  function openMcpDialog(srv = null) {
    closeAllMenus();
    const dlg = $("mcp-server-dialog");
    if (!dlg) return;
    $("mcp-dialog-title").textContent = srv ? "编辑 MCP" : "接入 MCP";
    $("mcp-edit-id").value = srv ? srv.server_id : "";
    $("mcp-name").value = srv ? srv.name : "";
    $("mcp-url").value = srv ? srv.url : "";
    $("mcp-desc").value = srv ? (srv.description || "") : "";
    $("mcp-auth-token").value = "";
    $("mcp-auth-header").value = srv ? (srv.auth_header || "Authorization") : "Authorization";
    $("mcp-auth-scheme").value = srv ? (srv.auth_scheme || "Bearer") : "Bearer";
    $("mcp-timeout").value = srv ? String(srv.timeout_seconds || 25) : "25";
    $("mcp-clear-auth").checked = false;
    $("mcp-clear-auth-row").hidden = !(srv && srv.auth_configured);
    $("mcp-form-status").textContent = "";
    dlg.showModal();
  }

  function openMcpToolsDialog(srv) {
    const dlg = $("mcp-tools-dialog");
    const box = $("mcp-tools-dialog-list");
    if (!dlg || !box) return;
    $("mcp-tools-dialog-title").textContent = `${srv.name} · 工具权限`;
    const frag = document.createDocumentFragment();
    for (const t of srv.tools || []) {
      const row = h("div", "slim-row");
      const main = h("div", "slim-row-main");
      main.append(h("div", "slim-row-title", t.remote_name));
      if (t.description) main.append(h("div", "slim-row-desc", t.description));
      const select = document.createElement("select");
      select.className = "slim-select";
      const autoLabel = t.inferred_permission === "read" ? "默认放行" : "默认确认";
      for (const [val, label] of [["auto", autoLabel], ["read", "始终放行"], ["write", "强制确认"], ["disabled", "禁用"]]) {
        const opt = document.createElement("option");
        opt.value = val;
        opt.textContent = label;
        if (t.policy === val) opt.selected = true;
        select.append(opt);
      }
      select.addEventListener("change", async () => {
        await apiJson(`/api/mcp/servers/${encodeURIComponent(srv.server_id)}/tools/${encodeURIComponent(t.remote_name)}`, {
          method: "PUT",
          body: JSON.stringify({ policy: select.value }),
        });
        await loadAllCapabilities();
      });
      row.append(main, select);
      frag.append(row);
    }
    box.replaceChildren(frag);
    dlg.showModal();
  }

  if ($("mcp-tools-close")) $("mcp-tools-close").addEventListener("click", () => $("mcp-tools-dialog")?.close());
  if ($("mcp-add-btn")) $("mcp-add-btn").addEventListener("click", () => openMcpDialog(null));
  if ($("mcp-dialog-cancel")) $("mcp-dialog-cancel").addEventListener("click", () => $("mcp-server-dialog")?.close());
  if ($("mcp-server-form")) {
    $("mcp-server-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const status = $("mcp-form-status");
      const submit = $("mcp-dialog-submit");
      const editId = $("mcp-edit-id").value.trim();
      const existingSrv = mcpServers.find((s) => s.server_id === editId);
      const payload = {
        name: $("mcp-name").value.trim(),
        url: $("mcp-url").value.trim(),
        description: $("mcp-desc").value.trim(),
        auth_header: $("mcp-auth-header").value.trim() || "Authorization",
        auth_scheme: $("mcp-auth-scheme").value || "Bearer",
        auth_token: $("mcp-auth-token").value.trim() || null,
        clear_auth: $("mcp-clear-auth").checked,
        timeout_seconds: Number($("mcp-timeout").value || 25),
        enabled: existingSrv ? Boolean(existingSrv.enabled) : true,
      };
      submit.disabled = true;
      status.textContent = "正在保存…";
      try {
        const saved = editId
          ? await apiJson(`/api/mcp/servers/${encodeURIComponent(editId)}`, { method: "PUT", body: JSON.stringify(payload) })
          : await apiJson("/api/mcp/servers", { method: "POST", body: JSON.stringify(payload) });
        status.textContent = "正在同步…";
        try {
          await apiJson(`/api/mcp/servers/${encodeURIComponent(saved.server_id)}/sync`, { method: "POST" });
          showCapNotice(`已接入 ${saved.name}`);
        } catch (syncErr) {
          showCapNotice(`已保存 ${saved.name}，同步失败：${syncErr.message}`, true);
        }
        $("mcp-server-dialog").close();
        await loadAllCapabilities();
      } catch (err) {
        status.textContent = err.message || "保存失败";
      } finally {
        submit.disabled = false;
      }
    });
  }

  // ------------------------------------------------------------------
  // 3. Skill Dialogs
  // ------------------------------------------------------------------
  function openSkillDialog(sk = null) {
    closeAllMenus();
    const dlg = $("skill-editor-dialog");
    if (!dlg) return;
    $("skill-dialog-title").textContent = sk ? "编辑技能" : "新建技能";
    $("skill-edit-id").value = sk ? sk.skill_id : "";
    $("skill-name").value = sk ? sk.name : "";
    $("skill-desc").value = sk ? sk.description : "";
    $("skill-tags").value = sk ? (sk.tags || []).join(", ") : "";
    $("skill-content").value = sk ? sk.content : "";
    $("skill-form-status").textContent = "";
    dlg.showModal();
  }

  if ($("skill-add-btn")) $("skill-add-btn").addEventListener("click", () => openSkillDialog(null));
  if ($("skill-dialog-cancel")) $("skill-dialog-cancel").addEventListener("click", () => $("skill-editor-dialog")?.close());
  if ($("skill-import-btn") && $("skill-import-file")) {
    $("skill-import-btn").addEventListener("click", () => {
      closeAllMenus();
      $("skill-import-file").click();
    });
    $("skill-import-file").addEventListener("change", async (e) => {
      const file = e.target.files && e.target.files[0];
      e.target.value = "";
      if (!file) return;
      try {
        const text = await file.text();
        const imported = await apiJson("/api/skills/import-md", {
          method: "POST",
          body: JSON.stringify({ markdown: text, filename: file.name, enabled: true }),
        });
        showCapNotice(`已导入 ${imported.name}`);
        await loadAllCapabilities();
      } catch (err) {
        showCapNotice(err.message || "导入失败", true);
      }
    });
  }
  if ($("skill-editor-form")) {
    $("skill-editor-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const status = $("skill-form-status");
      const editId = $("skill-edit-id").value.trim();
      const tags = $("skill-tags").value.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
      const existingSkill = skills.find((s) => s.skill_id === editId);
      const payload = {
        name: $("skill-name").value.trim(),
        description: $("skill-desc").value.trim(),
        tags,
        content: $("skill-content").value.trim(),
        enabled: existingSkill ? Boolean(existingSkill.enabled) : true,
      };
      status.textContent = "正在保存…";
      try {
        if (editId) {
          await apiJson(`/api/skills/${encodeURIComponent(editId)}`, { method: "PUT", body: JSON.stringify(payload) });
        } else {
          await apiJson("/api/skills", { method: "POST", body: JSON.stringify(payload) });
        }
        $("skill-editor-dialog").close();
        await loadAllCapabilities();
      } catch (err) {
        status.textContent = err.message || "保存失败";
      }
    });
  }

  // ------------------------------------------------------------------
  // 4. Minimalist Long-term Memory (Settings -> Assistant)
  // ------------------------------------------------------------------
  let memories = [];
  let memoryExpanded = false;

  async function loadMemories() {
    const list = $("memory-list");
    if (!list) return;
    try {
      const data = await apiJson("/api/memories");
      memories = Array.isArray(data.memories) ? data.memories : [];
      if ($("memory-count-badge")) $("memory-count-badge").textContent = String(memories.length);
      if ($("memory-auto-extract")) $("memory-auto-extract").checked = Boolean(data.auto_extract_enabled);
      renderMemories();
    } catch (err) {
      list.replaceChildren(h("p", "slim-empty", err.message || "加载失败"));
    }
  }

  function renderMemories() {
    const list = $("memory-list");
    const moreBtn = $("memory-expand-btn");
    if (!list) return;
    if (!memories.length) {
      list.replaceChildren(h("p", "slim-empty", "暂无长期记忆"));
      if (moreBtn) moreBtn.hidden = true;
      return;
    }
    const visible = memoryExpanded ? memories : memories.slice(0, 5);
    const frag = document.createDocumentFragment();
    for (const item of visible) {
      const row = h("div", "slim-row slim-row-compact");
      const main = h("div", "slim-row-main");
      main.append(h("div", "slim-row-text", item.content));
      const right = h("div", "slim-row-right");
      right.append(h("span", "slim-row-meta", item.category_label || item.category));
      right.append(makeMoreBtn("记忆操作", () => [
        { label: "编辑", onClick: () => openMemoryDialog(item) },
        {
          label: "删除",
          danger: true,
          onClick: async () => {
            await apiJson(`/api/memories/${encodeURIComponent(item.memory_id)}`, { method: "DELETE" });
            await loadMemories();
          },
        },
      ]));
      row.append(main, right);
      frag.append(row);
    }
    list.replaceChildren(frag);
    if (moreBtn) {
      moreBtn.hidden = memories.length <= 5;
      moreBtn.textContent = memoryExpanded ? "收起" : `展开全部 (${memories.length})`;
    }
  }

  if ($("memory-expand-btn")) {
    $("memory-expand-btn").addEventListener("click", () => {
      memoryExpanded = !memoryExpanded;
      renderMemories();
    });
  }

  function openMemoryDialog(item = null) {
    const dlg = $("memory-editor-dialog");
    if (!dlg) return;
    $("memory-dialog-title").textContent = item ? "编辑记忆" : "添加记忆";
    $("memory-edit-id").value = item ? item.memory_id : "";
    $("memory-category").value = item ? item.category : "preference";
    $("memory-content").value = item ? item.content : "";
    $("memory-form-status").textContent = "";
    dlg.showModal();
  }

  if ($("memory-add-btn")) $("memory-add-btn").addEventListener("click", () => openMemoryDialog(null));
  if ($("memory-dialog-cancel")) $("memory-dialog-cancel").addEventListener("click", () => $("memory-editor-dialog")?.close());
  if ($("memory-auto-extract")) {
    $("memory-auto-extract").addEventListener("change", async (e) => {
      try {
        await apiJson("/api/memories/settings", {
          method: "PUT",
          body: JSON.stringify({ auto_extract_enabled: e.target.checked }),
        });
      } catch {
        e.target.checked = !e.target.checked;
      }
    });
  }
  if ($("memory-editor-form")) {
    $("memory-editor-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const status = $("memory-form-status");
      const editId = $("memory-edit-id").value.trim();
      const payload = {
        category: $("memory-category").value,
        content: $("memory-content").value.trim(),
        source: "manual",
      };
      status.textContent = "正在保存…";
      try {
        if (editId) {
          await apiJson(`/api/memories/${encodeURIComponent(editId)}`, { method: "PUT", body: JSON.stringify(payload) });
        } else {
          await apiJson("/api/memories", { method: "POST", body: JSON.stringify(payload) });
        }
        $("memory-editor-dialog").close();
        await loadMemories();
      } catch (err) {
        status.textContent = err.message || "保存失败";
      }
    });
  }

  // ------------------------------------------------------------------
  // 5. Decision Judge Config (Settings -> Model) & Minimalist Eval Panel
  // ------------------------------------------------------------------
  let judgeConfig = null;

  function syncModelDrawerSummaries() {
    const rtVal = $("rt_model")?.value.trim() || "未配置";
    const preset = $("desktop-planner-preset");
    const manual = $("desktop_planner_model");
    const deskVal = preset
      ? (preset.value === "__manual__" ? (manual?.value.trim() || "手动") : (preset.value || "视觉自动"))
      : "视觉自动";
    if ($("drawer-rt-summary")) {
      $("drawer-rt-summary").textContent = `${rtVal} · ${deskVal}`;
    }
  }

  if ($("rt_silence_gate_rms")) {
    $("rt_silence_gate_rms").addEventListener("change", async (e) => {
      const val = Number(e.target.value || 120);
      try {
        await saveRealtimeFlag({ rt_silence_gate_rms: val });
      } catch {}
    });
  }

  function updateJudgeUI(cfg) {
    judgeConfig = cfg;
    const summary = $("drawer-judge-summary");
    const pill = $("eval-judge-pill");
    if (summary) {
      summary.textContent = cfg.ready ? cfg.model : (cfg.enabled ? `${cfg.model} · 待填 Key` : "未启用");
    }
    if (pill) {
      pill.textContent = cfg.ready ? `裁判 · ${cfg.model}` : "未配裁判 · 去设置";
    }
    if ($("judge-enabled")) $("judge-enabled").checked = Boolean(cfg.enabled);
    if ($("judge-endpoint")) $("judge-endpoint").value = cfg.endpoint || "https://tokendance.space/gateway/typesafe/v1/systemone";
    const preset = $("judge-model-preset");
    const custom = $("judge-model-custom");
    if (preset && custom) {
      if (["bocha-jev-v1", "ateve-jev-v1"].includes(cfg.model)) {
        preset.value = cfg.model;
        custom.hidden = true;
        custom.value = "";
      } else {
        preset.value = "__manual__";
        custom.hidden = false;
        custom.value = cfg.model || "";
      }
    }
    if ($("judge-key-state")) {
      $("judge-key-state").textContent = cfg.api_key_configured
        ? "已保存独立 Key"
        : (cfg.fallback_key_available ? "已自动复用 TokenDance Key" : "尚未配置 Key");
    }
  }

  async function loadJudgeConfig() {
    try {
      const cfg = await apiJson("/api/eval/judge");
      updateJudgeUI(cfg);
    } catch {}
  }

  function currentJudgePayload() {
    const preset = $("judge-model-preset");
    const custom = $("judge-model-custom");
    const model = preset && preset.value === "__manual__" ? (custom?.value.trim() || "bocha-jev-v1") : (preset?.value || "bocha-jev-v1");
    return {
      enabled: Boolean($("judge-enabled")?.checked),
      endpoint: ($("judge-endpoint")?.value || "").trim() || "https://tokendance.space/gateway/typesafe/v1/systemone",
      model,
      api_key: ($("judge-api-key")?.value || "").trim() || null,
    };
  }

  if ($("judge-model-preset")) {
    $("judge-model-preset").addEventListener("change", () => {
      const isManual = $("judge-model-preset").value === "__manual__";
      if ($("judge-model-custom")) $("judge-model-custom").hidden = !isManual;
    });
  }
  if ($("judge-save-btn")) {
    $("judge-save-btn").addEventListener("click", async () => {
      const st = $("judge-status");
      st.textContent = "保存中…";
      try {
        const saved = await apiJson("/api/eval/judge", { method: "PUT", body: JSON.stringify(currentJudgePayload()) });
        if ($("judge-api-key")) $("judge-api-key").value = "";
        updateJudgeUI(saved);
        st.textContent = "已保存";
      } catch (err) {
        st.textContent = err.message || "保存失败";
      }
    });
  }
  if ($("judge-test-btn")) {
    $("judge-test-btn").addEventListener("click", async () => {
      const st = $("judge-status");
      st.textContent = "测试中…";
      try {
        const res = await apiJson("/api/eval/judge/test", { method: "POST", body: JSON.stringify(currentJudgePayload()) });
        st.textContent = `连接成功 · ${res.elapsed_ms}ms${res.sample_score != null ? ` · 样例得分 ${res.sample_score}%` : ""}`;
      } catch (err) {
        st.textContent = err.message || "测试失败";
      }
    });
  }
  if ($("eval-judge-pill")) {
    $("eval-judge-pill").addEventListener("click", () => {
      document.querySelector('#settings-nav [data-view="connections"]')?.click();
      const drawer = $("judge-model-panel");
      if (drawer) {
        drawer.open = true;
        drawer.scrollIntoView({ behavior: "smooth", block: "center" });
      }
    });
  }
  if ($("rt_model")) $("rt_model").addEventListener("input", syncModelDrawerSummaries);
  if ($("desktop-planner-preset")) $("desktop-planner-preset").addEventListener("change", syncModelDrawerSummaries);
  if ($("desktop_planner_model")) $("desktop_planner_model").addEventListener("input", syncModelDrawerSummaries);

  let evalCases = [];
  let evalRuns = [];
  let activeEvalRunId = null;
  let evalPollTimer = null;

  function showEvalNotice(text, isError = false) {
    const el = $("eval-notice");
    if (!el) return;
    if (!text) {
      el.hidden = true;
      el.textContent = "";
      return;
    }
    el.hidden = false;
    el.textContent = text;
    el.classList.toggle("is-error", isError);
  }

  function drawEvalTrend(runs) {
    const canvas = $("eval-trend-canvas");
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.clientWidth || 260;
    const hPx = canvas.clientHeight || 56;
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(hPx * dpr);
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, w, hPx);

    const finished = [...runs].filter((r) => r.status !== "running").reverse().slice(-12);
    const padX = 10;
    const padY = 10;
    const plotW = Math.max(20, w - padX * 2);
    const plotH = Math.max(16, hPx - padY * 2);

    ctx.strokeStyle = "rgba(120, 120, 120, 0.18)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(padX, padY + plotH);
    ctx.lineTo(w - padX, padY + plotH);
    ctx.stroke();

    if (!finished.length) return;

    const accent = getComputedStyle(document.documentElement).getPropertyValue("--accent").trim() || "#111111";
    const step = finished.length > 1 ? plotW / (finished.length - 1) : 0;
    const points = finished.map((r, i) => ({
      x: finished.length > 1 ? padX + i * step : padX + plotW / 2,
      y: padY + plotH * (1 - Math.max(0, Math.min(100, Number(r.pass_rate || 0))) / 100),
    }));

    ctx.strokeStyle = accent;
    ctx.lineWidth = 2;
    ctx.beginPath();
    points.forEach((pt, i) => {
      if (i === 0) ctx.moveTo(pt.x, pt.y);
      else ctx.lineTo(pt.x, pt.y);
    });
    ctx.stroke();

    ctx.fillStyle = accent;
    for (const pt of points) {
      ctx.beginPath();
      ctx.arc(pt.x, pt.y, 3, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  async function loadEvalData() {
    if (!$("insights-panel-eval")) return;
    try {
      const cat = $("eval-category-filter") ? $("eval-category-filter").value : "";
      const [casesData, runsData] = await Promise.all([
        apiJson(`/api/eval/cases${cat ? `?category=${encodeURIComponent(cat)}` : ""}`),
        apiJson("/api/eval/runs?limit=20"),
      ]);
      evalCases = Array.isArray(casesData.cases) ? casesData.cases : [];
      evalRuns = Array.isArray(runsData.runs) ? runsData.runs : [];
      renderEvalCases();
      renderEvalHistory();
      drawEvalTrend(evalRuns);
      if (evalRuns.length) {
        updateEvalMetrics(evalRuns[0]);
        await loadEvalRunDetail(evalRuns[0].run_id);
      }
    } catch (err) {
      showEvalNotice(err.message || "加载评测失败", true);
    }
  }

  function updateEvalMetrics(run) {
    if (!run) return;
    if ($("eval-stat-rate")) $("eval-stat-rate").textContent = `${Number(run.pass_rate || 0).toFixed(1)}%`;
    if ($("eval-stat-ratio")) $("eval-stat-ratio").textContent = `${run.passed || 0}/${run.total || 0}`;
    if ($("eval-stat-ms")) $("eval-stat-ms").textContent = `${run.avg_elapsed_ms || 0}ms`;
    if ($("eval-stat-tokens")) $("eval-stat-tokens").textContent = String(run.total_tokens || 0);
  }

  function formatEvalDiagnostic(r, detail) {
    const t = r.trace || {};
    const lines = [
      `## 评测用例：${r.case_name}（${r.passed ? "通过" : "未通过"}）`,
      `- 模型：${detail?.model || "—"} · 耗时 ${r.elapsed_ms}ms · ${r.tokens || 0} tok`,
    ];
    if (t.prompt) lines.push(`- 提问：${t.prompt}`);
    if (t.rubric) lines.push(`- 验收标准：${t.rubric}`);
    if (Array.isArray(t.hard_checks) && t.hard_checks.length) {
      lines.push("- 硬指标：");
      for (const hc of t.hard_checks) {
        lines.push(`  - [${hc.passed ? "✓" : "✗"}] ${hc.label}：${hc.detail || ""}`);
      }
    }
    const calls = Array.isArray(t.tool_calls) ? t.tool_calls : [];
    if (calls.length || t.native_search) {
      lines.push("- 工具轨迹：");
      if (t.native_search) lines.push(`  - 原生联网检索（来源 ${t.sources_count || 0} 条）`);
      for (const c of calls) {
        const argStr = c.request?.arguments ? JSON.stringify(c.request.arguments) : "{}";
        lines.push(`  - ${c.tool_name} [${c.status}${c.error_code ? ` / ${c.error_code}` : ""}] ${c.elapsed_ms || 0}ms args=${argStr}`);
      }
    }
    const replyText = t.reply || r.output_preview || "";
    if (replyText) lines.push(`- 助手回复：\n${replyText}`);
    if (r.detail) lines.push(`- 裁判结论：${r.detail}`);
    return lines.join("\n");
  }

  function buildEvalDetailBody(r, detail) {
    const body = h("div", "eval-result-detail");
    const t = r.trace || {};
    const addBlock = (label, contentNode) => {
      const block = h("div", "eval-detail-block");
      block.append(h("div", "eval-detail-label", label), contentNode);
      body.append(block);
    };
    if (t.prompt) addBlock("提问", h("div", "eval-detail-text", t.prompt));
    if (t.rubric) addBlock("验收标准", h("div", "eval-detail-text", t.rubric));
    if (Array.isArray(t.hard_checks) && t.hard_checks.length) {
      const list = h("div", "eval-check-list");
      for (const hc of t.hard_checks) {
        const item = h("div", `eval-check-item ${hc.passed ? "is-ok" : "is-err"}`);
        item.append(
          h("span", "eval-check-mark", hc.passed ? "✓" : "✗"),
          h("span", "eval-check-text", `${hc.label}：${hc.detail || ""}`),
        );
        list.append(item);
      }
      addBlock("硬指标核验", list);
    }
    const calls = Array.isArray(t.tool_calls) ? t.tool_calls : [];
    if (calls.length || t.native_search) {
      const list = h("div", "eval-tool-list");
      if (t.native_search) {
        list.append(h("div", "eval-tool-item", `原生联网检索 · 来源 ${t.sources_count || 0} 条`));
      }
      for (const c of calls) {
        const argStr = c.request?.arguments ? JSON.stringify(c.request.arguments) : "";
        const statusTag = c.error_code === "confirmation_required" ? "拦截待确认" : (c.status || "ok");
        const text = `${c.tool_name} · ${statusTag} · ${c.elapsed_ms || 0}ms${argStr && argStr !== "{}" ? ` · ${argStr}` : ""}`;
        list.append(h("div", `eval-tool-item ${c.error_code === "confirmation_required" ? "is-warn" : ""}`, text));
      }
      addBlock("工具调用轨迹", list);
    }
    const replyText = t.reply || r.output_preview || "";
    if (replyText) {
      addBlock("助手回复", h("pre", "eval-detail-reply", replyText));
    }
    if (t.judge) {
      const j = t.judge;
      const th = j.thresholds || { solved: 75, no_hallucination: 80, clear_concise: 75, avg: 80 };
      const summary = `准确 ${j.solved ?? "—"}%（≥${th.solved}%） · 真实 ${j.no_hallucination ?? "—"}%（≥${th.no_hallucination}%） · 清晰 ${j.clear_concise ?? "—"}%（≥${th.clear_concise}%） · 均分 ${j.avg ?? "—"}%（≥${th.avg}%）`;
      addBlock(`裁判标准（${j.model || "Jev"}）`, h("div", "eval-detail-text", summary));
    }
    const actions = h("div", "eval-detail-actions");
    const copyBtn = h("button", "btn-soft sm", "复制诊断");
    copyBtn.type = "button";
    copyBtn.addEventListener("click", async () => {
      const text = formatEvalDiagnostic(r, detail);
      try {
        await navigator.clipboard.writeText(text);
        copyBtn.textContent = "已复制";
        setTimeout(() => { copyBtn.textContent = "复制诊断"; }, 1400);
      } catch {
        showEvalNotice("复制失败，请手动选中复制", true);
      }
    });
    actions.append(copyBtn);
    body.append(actions);
    return body;
  }

  async function loadEvalRunDetail(runId) {
    const view = $("eval-results-view");
    if (!view || !runId) return;
    try {
      const detail = await apiJson(`/api/eval/runs/${encodeURIComponent(runId)}`);
      updateEvalMetrics(detail);
      const results = Array.isArray(detail.results) ? detail.results : [];
      if (!results.length) {
        view.replaceChildren(h("p", "slim-empty", detail.status === "running" ? "正在运行…" : "暂无结果"));
        return;
      }
      const frag = document.createDocumentFragment();
      for (const r of results) {
        const item = h("details", "eval-result-item");
        const summary = h("summary", "slim-row slim-row-compact eval-result-summary");
        const dot = h("span", r.passed ? "slim-dot is-ok" : "slim-dot is-err");
        const main = h("div", "slim-row-main");
        main.append(h("div", "slim-row-title", r.case_name));
        if (r.detail) main.append(h("div", "slim-row-desc", r.detail));
        const right = h("div", "slim-row-right");
        right.append(
          h("span", "slim-row-meta", r.tokens ? `${r.elapsed_ms}ms · ${r.tokens} tok` : `${r.elapsed_ms}ms`),
          h("span", "eval-result-caret", "▾"),
        );
        summary.append(dot, main, right);
        item.append(summary, buildEvalDetailBody(r, detail));
        frag.append(item);
      }
      view.replaceChildren(frag);
    } catch (err) {
      view.replaceChildren(h("p", "slim-empty", err.message || "读取失败"));
    }
  }

  function renderEvalCases() {
    const view = $("eval-cases-view");
    if (!view) return;
    if (!evalCases.length) {
      view.replaceChildren(h("p", "slim-empty", "暂无考题"));
      return;
    }
    const frag = document.createDocumentFragment();
    for (const c of evalCases) {
      const row = h("div", "slim-row slim-row-compact");
      const main = h("div", "slim-row-main");
      main.append(h("div", "slim-row-title", c.name));
      main.append(h("div", "slim-row-desc", c.prompt));
      const right = h("div", "slim-row-right");
      right.append(h("span", "slim-row-meta", c.category));
      right.append(makeMoreBtn("考题操作", () => [
        { label: "编辑", onClick: () => openEvalCaseDialog(c) },
        {
          label: "删除",
          danger: true,
          onClick: async () => {
            if (!(await confirmAction({ title: "删除考题", message: `确定删除考题「${c.name}」？`, confirmText: "删除", danger: true }))) return;
            await apiJson(`/api/eval/cases/${encodeURIComponent(c.case_id)}`, { method: "DELETE" });
            await loadEvalData();
          },
        },
      ]));
      row.append(main, right);
      frag.append(row);
    }
    view.replaceChildren(frag);
  }

  function renderEvalHistory() {
    const view = $("eval-history-view");
    if (!view) return;
    if (!evalRuns.length) {
      view.replaceChildren(h("p", "slim-empty", "暂无历史"));
      return;
    }
    const frag = document.createDocumentFragment();
    for (const r of evalRuns) {
      const row = h("div", "slim-row slim-row-compact");
      const main = h("div", "slim-row-main");
      main.append(h("div", "slim-row-title", `${Number(r.pass_rate || 0).toFixed(1)}% · ${r.passed}/${r.total}`));
      main.append(h("div", "slim-row-desc", `${r.model || r.mode} · ${(r.started_at || "").slice(0, 19).replace("T", " ")}`));
      const btn = h("button", "text-button", "查看");
      btn.type = "button";
      btn.addEventListener("click", async () => {
        showEvalSubview("results");
        await loadEvalRunDetail(r.run_id);
      });
      row.append(main, btn);
      frag.append(row);
    }
    view.replaceChildren(frag);
  }

  function showEvalSubview(name) {
    for (const key of ["results", "cases", "history"]) {
      const el = $(`eval-${key}-view`);
      if (el) el.hidden = key !== name;
    }
    if ($("eval-subview-bar")) {
      for (const btn of $("eval-subview-bar").querySelectorAll("[data-eval-subview]")) {
        btn.classList.toggle("is-active", btn.dataset.evalSubview === name);
      }
    }
  }

  if ($("eval-subview-bar")) {
    $("eval-subview-bar").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-eval-subview]");
      if (btn) showEvalSubview(btn.dataset.evalSubview);
    });
  }
  if ($("eval-category-filter")) $("eval-category-filter").addEventListener("change", loadEvalData);

  async function pollEvalRun(runId) {
    clearTimeout(evalPollTimer);
    try {
      const detail = await apiJson(`/api/eval/runs/${encodeURIComponent(runId)}`);
      await loadEvalRunDetail(runId);
      if (detail.status === "running") {
        evalPollTimer = setTimeout(() => pollEvalRun(runId), 800);
      } else {
        activeEvalRunId = null;
        if ($("eval-run-btn")) $("eval-run-btn").disabled = false;
        if ($("eval-cancel-btn")) $("eval-cancel-btn").hidden = true;
        showEvalNotice(`评测完成：${detail.passed}/${detail.total} · ${detail.pass_rate}%`);
        await loadEvalData();
      }
    } catch (err) {
      activeEvalRunId = null;
      if ($("eval-run-btn")) $("eval-run-btn").disabled = false;
      if ($("eval-cancel-btn")) $("eval-cancel-btn").hidden = true;
      showEvalNotice(err.message || "读取进度失败", true);
    }
  }

  if ($("eval-run-btn")) {
    $("eval-run-btn").addEventListener("click", async () => {
      const category = $("eval-category-filter") ? ($("eval-category-filter").value || null) : null;
      const judgeNote = judgeConfig && judgeConfig.ready ? `并使用 ${judgeConfig.model} 自动打分` : "（未启用决策裁判，将仅检查关键词）";
      if (!(await confirmAction({ title: "开始评测", message: `将调用当前对话模型运行评测${judgeNote}。`, confirmText: "开始评测" }))) return;
      $("eval-run-btn").disabled = true;
      if ($("eval-cancel-btn")) $("eval-cancel-btn").hidden = false;
      showEvalNotice("");
      showEvalSubview("results");
      try {
        const run = await apiJson("/api/eval/runs", {
          method: "POST",
          body: JSON.stringify({ mode: "live", category }),
        });
        activeEvalRunId = run.run_id;
        pollEvalRun(run.run_id);
      } catch (err) {
        $("eval-run-btn").disabled = false;
        if ($("eval-cancel-btn")) $("eval-cancel-btn").hidden = true;
        showEvalNotice(err.message || "启动失败", true);
      }
    });
  }

  if ($("eval-cancel-btn")) {
    $("eval-cancel-btn").addEventListener("click", async () => {
      if (!activeEvalRunId) return;
      await apiJson(`/api/eval/runs/${encodeURIComponent(activeEvalRunId)}/cancel`, { method: "POST" }).catch(() => {});
    });
  }

  function openEvalCaseDialog(c = null, presetPrompt = "") {
    const dlg = $("eval-case-dialog");
    if (!dlg) return;
    $("eval-case-dialog-title").textContent = c ? "编辑考题" : "新建考题";
    $("eval-case-edit-id").value = c ? c.case_id : "";
    $("eval-case-name").value = c ? c.name : (presetPrompt ? presetPrompt.slice(0, 24) : "");
    $("eval-case-category").value = c ? c.category : (presetPrompt ? "regression" : "custom");
    $("eval-case-prompt").value = c ? c.prompt : presetPrompt;
    $("eval-case-keywords").value = c && c.expected && Array.isArray(c.expected.expected_keywords)
      ? c.expected.expected_keywords.join(", ") : "";
    $("eval-case-status").textContent = "";
    dlg.showModal();
  }

  if ($("eval-add-case-btn")) $("eval-add-case-btn").addEventListener("click", () => openEvalCaseDialog(null));
  if ($("eval-case-cancel")) $("eval-case-cancel").addEventListener("click", () => $("eval-case-dialog")?.close());
  if ($("insights-save-eval-btn")) {
    $("insights-save-eval-btn").addEventListener("click", () => {
      openEvalCaseDialog(null, String(window.__xiaoyuanLastInsightPrompt || "").trim());
    });
  }
  if ($("eval-case-form")) {
    $("eval-case-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const status = $("eval-case-status");
      const editId = $("eval-case-edit-id").value.trim();
      const keywords = $("eval-case-keywords").value.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
      const payload = {
        name: $("eval-case-name").value.trim(),
        category: $("eval-case-category").value,
        prompt: $("eval-case-prompt").value.trim(),
        rule_check: "custom_live",
        expected: keywords.length ? { expected_keywords: keywords } : {},
        enabled: true,
      };
      status.textContent = "正在保存…";
      try {
        if (editId) {
          await apiJson(`/api/eval/cases/${encodeURIComponent(editId)}`, { method: "PUT", body: JSON.stringify(payload) });
        } else {
          await apiJson("/api/eval/cases", { method: "POST", body: JSON.stringify(payload) });
        }
        $("eval-case-dialog").close();
        await loadEvalData();
      } catch (err) {
        status.textContent = err.message || "保存失败";
      }
    });
  }

  // ------------------------------------------------------------------
  // 6. Lifecycle hooks
  // ------------------------------------------------------------------
  window.addEventListener("xiaoyuan:insight-tab", (e) => {
    if (e.detail && e.detail.tab === "eval") {
      loadJudgeConfig();
      loadEvalData();
    }
  });

  const nav = $("settings-nav");
  if (nav) {
    nav.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-view]");
      if (!btn) return;
      if (btn.dataset.view === "role") loadMemories();
      if (btn.dataset.view === "capabilities") loadAllCapabilities();
      if (btn.dataset.view === "connections") {
        loadJudgeConfig();
        setTimeout(syncModelDrawerSummaries, 120);
      }
    });
  }
  if ($("settings-button")) $("settings-button").addEventListener("click", () => { loadMemories(); loadJudgeConfig(); });
  if ($("capability-refresh")) $("capability-refresh").addEventListener("click", loadAllCapabilities);

  const themeObserver = new MutationObserver(() => {
    if (evalRuns.length) drawEvalTrend(evalRuns);
  });
  themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ["data-appearance"] });

  loadAllCapabilities();
  loadMemories();
  loadJudgeConfig();
  setTimeout(syncModelDrawerSummaries, 400);
})();
