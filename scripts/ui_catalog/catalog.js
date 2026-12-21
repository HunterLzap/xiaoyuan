(function () {
  "use strict";

  const DATA = window.UI_CATALOG_DATA;
  if (!DATA) return;

  const { summary, tokens, inlinePageTokens, symbols, assets, classes } = DATA;
  const classMap = new Map(classes.map((c) => [c.name, c]));

  const FLAG_META = {
    unused_css: { label: "未引用", cls: "cat-tag-warn", dot: "cat-dot-warn" },
    missing_css: { label: "缺定义", cls: "cat-tag-danger", dot: "cat-dot-danger" },
    single_use: { label: "单处引用", cls: "cat-tag-info" },
    multi_def: { label: "多处定义", cls: "cat-tag-accent", dot: "cat-dot-accent" },
    js_dynamic: { label: "JS动态", cls: "cat-tag-neutral" },
    themed: { label: "三态主题", cls: "cat-tag-ok", dot: "cat-dot-ok" },
    inline_page: { label: "独立页", cls: "cat-tag-neutral" },
  };

  const CLASS_FILTERS = [
    { id: "all", label: "全部" },
    { id: "unused_css", label: "未引用" },
    { id: "single_use", label: "单处" },
    { id: "multi_def", label: "多处" },
    { id: "missing_css", label: "缺定义" },
  ];

  // Inject real SVG sprite from app.html
  const sprite = document.getElementById("cat-svg-sprite");
  if (sprite) sprite.innerHTML = symbols.map((s) => s.markup).join("\n");

  const genEl = document.getElementById("cat-generated");
  if (genEl) genEl.textContent = summary.generatedAt.slice(5, 16);

  // Curated groups: each entry is one dedicated subpage
  const CURATED_GROUPS = [
    {
      id: "overview",
      label: "总览",
      items: [
        { id: "overview", title: "审计总览", render: renderOverview },
      ],
    },
    {
      id: "tokens",
      label: "Tokens",
      items: [
        { id: "tok-color", title: "色彩变量", render: () => renderTokenPage("color") },
        { id: "tok-shape", title: "圆角与阴影", render: () => renderTokenPage("shape") },
        { id: "tok-other", title: "字体与其它变量", render: () => renderTokenPage("other") },
        { id: "tok-all", title: "全部变量（121）", render: () => renderTokenPage("all") },
      ],
    },
    {
      id: "assets",
      label: "图标与素材",
      items: [
        { id: "icons-svg", title: `SVG 图标（${summary.totalSymbols}）`, render: renderIconsPage },
        { id: "icons-assets", title: `品牌与硬件素材（${summary.totalAssets}）`, render: renderAssetsPage },
      ],
    },
    {
      id: "controls",
      label: "按钮与表单",
      items: [
        {
          id: "btn-sticker",
          title: "贴纸按钮 btn-sticker",
          classes: ["btn-sticker", "yellow", "green", "red", "sm"],
          html: `<div class="cat-row">
            <button type="button" class="btn-sticker yellow"><svg><use href="#i-plus"/></svg><span>新对话</span></button>
            <button type="button" class="btn-sticker green"><svg><use href="#i-check"/></svg><span>确认</span></button>
            <button type="button" class="btn-sticker red"><svg><use href="#i-stop"/></svg><span>停止</span></button>
            <button type="button" class="btn-sticker yellow sm">小号按钮</button>
            <button type="button" class="btn-sticker yellow" disabled>禁用状态</button>
          </div>`,
          centered: true,
        },
        {
          id: "btn-generic",
          title: "通用按钮",
          classes: ["primary-button", "secondary-button", "danger-button", "btn-soft", "text-button"],
          html: `<div class="cat-row">
            <button type="button" class="primary-button">主操作</button>
            <button type="button" class="secondary-button">次操作</button>
            <button type="button" class="danger-button">危险操作</button>
            <button type="button" class="btn-soft sm">轻量按钮</button>
            <button type="button" class="text-button">文字按钮</button>
          </div>`,
          centered: true,
        },
        {
          id: "btn-icon",
          title: "图标按钮",
          classes: ["icon-button", "icon-btn", "mic-btn"],
          html: `<div class="cat-row">
            <button type="button" class="icon-button" aria-label="展开侧栏"><svg><use href="#i-panel"/></svg></button>
            <button type="button" class="icon-button" aria-label="更多"><svg><use href="#i-more"/></svg></button>
            <button type="button" class="icon-button" aria-label="设置"><svg><use href="#i-settings"/></svg></button>
            <button type="button" class="icon-btn mic-btn" aria-label="语音"><svg><use href="#i-mic"/></svg></button>
          </div>`,
          centered: true,
        },
        {
          id: "form-select",
          title: "下拉选择 slim-select",
          classes: ["field-row", "field-label", "slim-select"],
          html: `<div class="field-row" style="max-width:360px;width:100%;">
            <label class="field-label" for="sp-select">外观</label>
            <select id="sp-select" class="slim-select">
              <option>经典外观</option>
              <option>悬浮岛</option>
              <option>瑞士网格</option>
            </select>
          </div>`,
          centered: true,
        },
        {
          id: "form-textarea",
          title: "多行输入 textarea-box",
          classes: ["field-row", "field-label", "textarea-box"],
          html: `<div class="field-row" style="max-width:480px;width:100%;">
            <label class="field-label" for="sp-ta">系统指令</label>
            <textarea id="sp-ta" class="textarea-box" rows="4" placeholder="写清人设、语气与做事方式"></textarea>
          </div>`,
          centered: true,
        },
        {
          id: "form-range",
          title: "滑块调节 tuning",
          classes: ["voice-inline", "tuning"],
          html: `<div class="field-row" style="max-width:420px;width:100%;">
            <label class="field-label" for="sp-range">语速</label>
            <div class="voice-inline tuning">
              <input id="sp-range" type="range" min="0.5" max="2" step="0.05" value="1">
              <button type="button" class="btn-soft sm">重置</button>
            </div>
          </div>`,
          centered: true,
        },
        {
          id: "appearance-picker",
          title: "外观选择器卡片",
          classes: ["appearance-grid", "appearance-card", "appearance-swatch", "appearance-meta", "appearance-name", "appearance-desc"],
          html: `<div class="appearance-grid" role="group" aria-label="选择界面外观">
            <button type="button" class="appearance-card" data-appearance-choice="classic" aria-pressed="true">
              <div class="appearance-swatch sw-classic"><div class="appearance-swatch-bar"><span class="appearance-swatch-dot"></span><span class="appearance-swatch-line"></span></div><div class="appearance-swatch-cta"></div></div>
              <div class="appearance-meta"><span class="appearance-name">经典</span><svg class="appearance-check" aria-hidden="true"><use href="#i-check"/></svg></div>
              <span class="appearance-desc">暖黄贴纸与墨线边框</span>
            </button>
            <button type="button" class="appearance-card" data-appearance-choice="island" aria-pressed="false">
              <div class="appearance-swatch sw-island"><div class="appearance-swatch-bar"><span class="appearance-swatch-dot"></span><span class="appearance-swatch-line"></span></div><div class="appearance-swatch-cta"></div></div>
              <div class="appearance-meta"><span class="appearance-name">悬浮岛</span><svg class="appearance-check" aria-hidden="true"><use href="#i-check"/></svg></div>
              <span class="appearance-desc">无分割线与圆润悬浮胶囊</span>
            </button>
            <button type="button" class="appearance-card" data-appearance-choice="swiss" aria-pressed="false">
              <div class="appearance-swatch sw-swiss"><div class="appearance-swatch-bar"><span class="appearance-swatch-dot"></span><span class="appearance-swatch-line"></span></div><div class="appearance-swatch-cta"></div></div>
              <div class="appearance-meta"><span class="appearance-name">瑞士网格</span><svg class="appearance-check" aria-hidden="true"><use href="#i-check"/></svg></div>
              <span class="appearance-desc">锐利网格线与安全橙点缀</span>
            </button>
            <button type="button" class="appearance-card" data-appearance-choice="industrial" aria-pressed="false">
              <div class="appearance-swatch sw-industrial"><div class="appearance-swatch-bar"><span class="appearance-swatch-dot"></span><span class="appearance-swatch-line"></span></div><div class="appearance-swatch-cta"></div></div>
              <div class="appearance-meta"><span class="appearance-name">工业仪表</span><svg class="appearance-check" aria-hidden="true"><use href="#i-check"/></svg></div>
              <span class="appearance-desc">骨白面板与朱橙指示</span>
            </button>
          </div>`,
          paper: true,
        },
      ],
    },
    {
      id: "components",
      label: "已抽离组件",
      items: [
        {
          id: "ui-spb1",
          title: "拆分按钮 ui-spb1",
          classes: ["ui-spb1", "ui-spb1-grp", "ui-spb1-main", "ui-spb1-caret", "ui-spb1-menu"],
          html: `<div class="ui-spb1">
            <div class="ui-spb1-grp">
              <button type="button" class="ui-spb1-main">保存配置</button>
              <button type="button" class="ui-spb1-caret" data-demo-dd-toggle="sp-spb-menu" aria-expanded="true">▾</button>
            </div>
            <div id="sp-spb-menu" class="ui-spb1-menu">
              <button type="button">保存并应用</button>
              <button type="button">另存为预设</button>
            </div>
          </div>`,
          centered: true,
        },
        {
          id: "ui-dd1",
          title: "下拉菜单 ui-dd1",
          classes: ["ui-dd1", "ui-dd1-btn", "ui-dd1-menu", "ui-dd1-sep", "toolbar-dd-menu"],
          html: `<div class="ui-dd1 toolbar-dropdown">
            <button type="button" class="ui-dd1-btn" data-demo-dd-toggle="sp-dd-menu" aria-expanded="true">对话操作 ▾</button>
            <div id="sp-dd-menu" class="ui-dd1-menu toolbar-dd-menu" role="menu">
              <button type="button" role="menuitem"><span>重命名</span><kbd>R</kbd></button>
              <button type="button" role="menuitem"><span>导出 Markdown</span></button>
              <div class="ui-dd1-sep"></div>
              <button type="button" class="is-danger" role="menuitem"><span>删除对话</span></button>
            </div>
          </div>`,
          centered: true,
        },
        {
          id: "ic-badge",
          title: "图标徽章 ic-badge",
          classes: ["ic-badge", "blue", "green", "mint", "yellow", "neutral"],
          html: `<div class="cat-row">
            <span class="ic-badge blue"><svg><use href="#i-user"/></svg></span>
            <span class="ic-badge green"><svg><use href="#i-plug"/></svg></span>
            <span class="ic-badge mint"><svg><use href="#i-book"/></svg></span>
            <span class="ic-badge yellow"><svg><use href="#i-cpu"/></svg></span>
            <span class="ic-badge neutral"><svg><use href="#i-settings"/></svg></span>
          </div>`,
          centered: true,
        },
        {
          id: "slim-tabs",
          title: "页签栏 slim-tabs",
          classes: ["slim-tabs", "slim-tab"],
          html: `<div class="slim-tabs" role="tablist" data-demo-tabs>
            <button type="button" class="slim-tab is-active">全部 <span>12</span></button>
            <button type="button" class="slim-tab">内置 <span>6</span></button>
            <button type="button" class="slim-tab">MCP <span>4</span></button>
            <button type="button" class="slim-tab">技能 <span>2</span></button>
          </div>`,
          centered: true,
        },
        {
          id: "slim-row",
          title: "列表行 slim-row",
          classes: ["slim-row", "slim-row-main", "slim-row-title", "slim-row-desc", "slim-row-right"],
          html: `<div style="width:100%;">
            <div class="slim-row">
              <div class="slim-row-main">
                <div class="slim-row-title">个人知识库检索</div>
                <div class="slim-row-desc">从已选知识库召回相关片段</div>
              </div>
              <div class="slim-row-right"><button type="button" class="btn-soft sm">配置</button></div>
            </div>
            <div class="slim-row">
              <div class="slim-row-main">
                <div class="slim-row-title">桌面操控</div>
                <div class="slim-row-desc">截图识别与操作执行</div>
              </div>
              <div class="slim-row-right"><button type="button" class="btn-soft sm">详情</button></div>
            </div>
          </div>`,
        },
        {
          id: "voice-picker",
          title: "音色选择器 voice-picker",
          classes: ["voice-picker", "voice-picker-trigger", "voice-picker-menu", "voice-option", "voice-opt-btn"],
          html: `<div class="voice-picker" style="width:320px;max-width:100%;">
            <button type="button" class="voice-picker-trigger">
              <span class="voice-picker-value">龙安浅（默认）</span>
              <span class="voice-picker-caret" aria-hidden="true">▾</span>
            </button>
            <div class="voice-picker-menu" role="listbox">
              <div class="voice-option is-selected"><span class="voice-option-check">✓</span><span class="voice-option-label">龙安浅（默认）</span><div class="voice-option-actions"><button type="button" class="voice-opt-btn">试听</button></div></div>
              <div class="voice-option"><span class="voice-option-check"></span><span class="voice-option-label">塔菲复刻音色</span><div class="voice-option-actions"><button type="button" class="voice-opt-btn">试听</button></div></div>
            </div>
          </div>`,
          centered: true,
        },
        {
          id: "perm-popover",
          title: "权限弹层 perm-popover",
          classes: ["composer-perm-wrap", "composer-perm-pill", "composer-perm-popover", "perm-pop-head", "perm-option"],
          html: `<div class="composer-perm-wrap" data-online="true" data-mode="confirm">
            <button type="button" class="composer-perm-pill">
              <svg class="perm-pill-icon" aria-hidden="true"><use href="#i-shield"/></svg>
              <span>确认后操作</span>
              <svg class="perm-pill-chevron" aria-hidden="true"><use href="#i-chevron"/></svg>
            </button>
            <div class="composer-perm-popover" role="menu">
              <div class="perm-pop-head">电脑操控权限</div>
              <button type="button" class="perm-option" role="menuitemradio" aria-checked="true">
                <svg class="perm-opt-icon" aria-hidden="true"><use href="#i-shield"/></svg>
                <span class="perm-opt-body">确认后操作</span>
              </button>
              <button type="button" class="perm-option" role="menuitemradio" aria-checked="false">
                <svg class="perm-opt-icon" aria-hidden="true"><use href="#i-lock"/></svg>
                <span class="perm-opt-body">仅查看</span>
              </button>
            </div>
          </div>`,
          centered: true,
        },
      ],
    },
    {
      id: "chat",
      label: "布局与对话",
      items: [
        {
          id: "toolbar",
          title: "顶栏 toolbar",
          classes: ["toolbar", "toolbar-left", "toolbar-right", "toolbar-title"],
          html: `<header class="toolbar" style="width:100%;">
            <div class="toolbar-left">
              <button class="icon-button" type="button" aria-label="展开侧栏"><svg><use href="#i-panel"/></svg></button>
              <span class="toolbar-title">小圆</span>
            </div>
            <div class="toolbar-right">
              <button class="btn-sticker red ic-sm stop-all" type="button" aria-label="停止"><svg><use href="#i-stop"/></svg></button>
            </div>
          </header>`,
          paper: true,
        },
        {
          id: "sidebar",
          title: "侧栏 sidebar",
          classes: ["sidebar", "brand-band", "sidebar-footer", "footer-nav-btn"],
          html: `<aside class="sidebar">
            <div class="brand-band"><img src="../../backend/app/assets/avatar-small.svg" alt="小圆" style="width:26px;height:26px;"><strong>小圆</strong></div>
            <div style="padding:12px;"><button class="btn-sticker yellow full" type="button"><svg><use href="#i-plus"/></svg><span>新对话</span></button></div>
            <div class="sidebar-footer"><button class="footer-nav-btn" type="button"><svg><use href="#i-settings"/></svg><span>设置</span></button></div>
          </aside>`,
          paper: true,
          centered: true,
        },
        {
          id: "welcome-card",
          title: "欢迎卡 welcome-card",
          classes: ["welcome-card", "welcome-title"],
          html: `<div class="welcome-card" style="margin:0;">
            <h3 class="welcome-title" style="margin:0;">你好，有什么可以帮你的？</h3>
          </div>`,
          paper: true,
          centered: true,
        },
        {
          id: "msg-user",
          title: "用户消息 message.user",
          classes: ["message", "user", "user-text"],
          html: `<article class="message user"><div class="user-text">帮我打开记事本并写上今天的待办</div></article>`,
          paper: true,
        },
        {
          id: "msg-assistant",
          title: "助手消息 message.assistant",
          classes: ["message", "msg-assistant-row", "card-assistant", "card-assistant-head", "capsule-row", "capsule", "assistant-content"],
          html: `<article class="message assistant">
            <div class="msg-assistant-row">
              <div class="xy-avatar msg"><img src="../../backend/app/assets/avatar-small.svg" alt="小圆" width="32" height="32"></div>
              <div class="card-assistant">
                <div class="card-assistant-head">
                  <div class="capsule-row"><span class="capsule green">已调用 3 个工具</span></div>
                </div>
                <div class="assistant-content">
                  <p style="margin:0;">已准备打开记事本，等待你的确认。</p>
                </div>
              </div>
            </div>
          </article>`,
          paper: true,
        },
        {
          id: "tool-pills",
          title: "工具胶囊 tool-pills",
          classes: ["tool-pills", "tool-pill", "tool-pill-dot", "tool-pill-done", "tool-pill-running", "tool-pill-error"],
          html: `<div class="tool-pills">
            <span class="tool-pill tool-pill-done"><i class="tool-pill-dot"></i>desktop_open</span>
            <span class="tool-pill tool-pill-running"><i class="tool-pill-dot"></i>desktop_gui_action</span>
            <span class="tool-pill tool-pill-error"><i class="tool-pill-dot"></i>web_search</span>
          </div>`,
          centered: true,
        },
        {
          id: "approval-card",
          title: "确认卡 approval-card",
          classes: ["approval-card", "approval-card-head", "approval-pending", "approval-approved", "approval-denied", "approval-expired"],
          html: `<div class="cat-grid-2">
            <div class="approval-card approval-pending"><div class="approval-card-head"><strong>电脑操作</strong><span class="approval-status-badge">待确认</span></div><div class="approval-summary">打开记事本并写入文本</div><div class="approval-actions"><button class="btn-sticker green sm">允许本次</button><button class="btn-sticker red sm">拒绝</button></div></div>
            <div class="approval-card approval-approved"><div class="approval-card-head"><strong>电脑操作</strong><span class="approval-status-badge">已允许</span></div><div class="approval-summary">已获得本轮执行授权</div></div>
            <div class="approval-card approval-denied"><div class="approval-card-head"><strong>电脑操作</strong><span class="approval-status-badge">已拒绝</span></div><div class="approval-summary">操作已取消</div></div>
            <div class="approval-card approval-expired"><div class="approval-card-head"><strong>电脑操作</strong><span class="approval-status-badge">已过期</span></div><div class="approval-summary">确认窗口已结束</div></div>
          </div>`,
          paper: true,
        },
        {
          id: "composer-box",
          title: "输入框 composer-box",
          classes: ["composer-wrap", "composer-box", "send-btn"],
          html: `<div class="composer-wrap">
            <form class="composer-box" onsubmit="return false;">
              <button type="button" class="icon-btn mic-btn" aria-label="语音输入"><svg><use href="#i-mic"/></svg></button>
              <textarea rows="1" placeholder="说点什么，或输入指令…"></textarea>
              <button class="btn-sticker yellow send-btn" type="submit" aria-label="发送"><svg><use href="#i-arrow"/></svg></button>
            </form>
          </div>`,
          paper: true,
        },
      ],
    },
    {
      id: "voice",
      label: "语音、卡片与弹窗",
      items: [
        {
          id: "voice-orb",
          title: "状态球 voice-orb",
          classes: ["voice-orb", "hw-orb"],
          html: `<div class="voice-orb hw-orb" data-state="idle" style="position:relative;width:96px;height:96px;display:flex;align-items:center;justify-content:center;">
            <div role="img" aria-label="待机表情" style="width:64px;height:64px;background:url('../../backend/app/assets/hw_sprites/idle.png') 0 0 / 400% 400% no-repeat;image-rendering:pixelated;"></div>
          </div>`,
          centered: true,
          paper: true,
        },
        {
          id: "voice-dock",
          title: "语音底栏 voice-dock",
          classes: ["voice-dock", "voice-dock-btn", "voice-record", "voice-cancel-btn", "voice-mute-btn"],
          html: `<div class="voice-dock" style="position:static;transform:none;">
            <button type="button" class="voice-dock-btn voice-cancel-btn" aria-label="取消"><svg><use href="#i-close"/></svg></button>
            <button type="button" class="voice-record" aria-label="开始对话"><span class="voice-record-label">开始对话</span></button>
            <button type="button" class="voice-dock-btn voice-mute-btn" aria-label="静音"><svg><use href="#i-mic"/></svg></button>
          </div>`,
          centered: true,
          paper: true,
        },
        {
          id: "card-soft",
          title: "设置卡片 card-soft",
          classes: ["card-soft", "card-soft-head", "card-soft-title", "card-soft-body", "header-btn"],
          html: `<section class="card-soft" style="width:100%;max-width:460px;">
            <div class="card-soft-head"><h3 class="card-soft-title"><span class="ic-badge blue"><svg><use href="#i-user"/></svg></span>基本设定</h3><button type="button" class="btn-soft sm header-btn">操作</button></div>
            <div class="card-soft-body"><div class="small-note">卡片主体区域</div></div>
          </section>`,
          centered: true,
          paper: true,
        },
        {
          id: "hw-hero-row",
          title: "硬件状态卡 hw-hero-row",
          classes: ["hw-hero-row", "hw-mini-box", "hw-mini-screen", "hw-hero-text"],
          html: `<div class="card-soft" style="padding:16px;width:100%;max-width:420px;">
            <div class="hw-hero-row">
              <div class="hw-mini-box"><div class="hw-mini-screen"><div role="img" aria-label="AtomS3R" style="width:32px;height:32px;background:url('../../backend/app/assets/hw_sprites/idle.png') 0 0 / 400% 400% no-repeat;image-rendering:pixelated;"></div></div></div>
              <div class="hw-hero-text"><strong>AtomS3R</strong><div class="small-note">固件状态卡片</div></div>
            </div>
          </div>`,
          centered: true,
          paper: true,
        },
        {
          id: "dialog",
          title: "确认弹窗 dialog",
          classes: ["dialog-actions"],
          html: `<button type="button" class="secondary-button" data-demo-dialog="cat-demo-dialog">打开确认弹窗</button>`,
          centered: true,
        },
      ],
    },
    {
      id: "standalone",
      label: "独立页样式",
      items: [
        {
          id: "dl-card",
          title: "download.html 卡片",
          classes: ["android-card", "cta-primary", "cta-secondary", "qr-box"],
          html: `<div class="cat-standalone-card">
            <strong style="font-size:16px;">获取应用</strong>
            <div class="cat-muted" style="font-size:13px;">与工作台共享外观</div>
            <div class="cat-row"><button type="button" class="cat-standalone-cta">下载客户端</button></div>
          </div>`,
          paper: true,
          centered: true,
        },
        {
          id: "login-card",
          title: "login.html 卡片",
          classes: ["card", "logo"],
          html: `<div class="cat-standalone-card">
            <strong style="font-size:16px;">访问验证</strong>
            <input class="cat-search" type="password" placeholder="访问口令" style="height:38px;">
            <div class="cat-row"><button type="button" class="cat-standalone-cta">进入</button></div>
          </div>`,
          paper: true,
          centered: true,
        },
        {
          id: "dl-tokens",
          title: "download.html 变量",
          render: () => renderInlineTokenPage("download.html"),
        },
        {
          id: "login-tokens",
          title: "login.html 变量",
          render: () => renderInlineTokenPage("login.html"),
        },
      ],
    },
  ];

  // Build flat lookup map for curated pages
  const curatedMap = new Map();
  CURATED_GROUPS.forEach((g) => {
    g.items.forEach((it) => {
      curatedMap.set(it.id, { ...it, groupId: g.id, groupLabel: g.label });
    });
  });

  // State
  let activePageId = readHashPage() || "overview";
  let classFilter = "all";
  let searchQuery = "";
  const collapsedGroups = new Set(["all-classes"]); // collapse 720-item group by default until searched or opened

  const sidebarEl = document.getElementById("cat-sidebar");
  const searchEl = document.getElementById("cat-search");
  const pageEl = document.getElementById("cat-page");
  const bcGroupEl = document.getElementById("cat-bc-group");
  const bcTitleEl = document.getElementById("cat-bc-title");
  const canvasEl = document.getElementById("cat-canvas");
  const totalBadgeEl = document.getElementById("cat-total-badge");

  const curatedCount = Array.from(curatedMap.values()).length;
  if (totalBadgeEl) totalBadgeEl.textContent = `${curatedCount + classes.length} 项`;

  // Appearance & viewport controls
  function setAppearance(mode) {
    document.documentElement.dataset.appearance = mode;
    document.querySelectorAll("[data-cat-appearance]").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.catAppearance === mode));
    });
    document.querySelectorAll("[data-appearance-choice]").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.appearanceChoice === mode));
    });
    try { localStorage.setItem("cat.appearance", mode); } catch (_) {}
    refreshComputedInspector();
  }
  document.querySelectorAll("[data-cat-appearance]").forEach((b) => {
    b.addEventListener("click", () => setAppearance(b.dataset.catAppearance));
  });
  document.querySelectorAll("[data-cat-viewport]").forEach((b) => {
    b.addEventListener("click", () => {
      document.querySelectorAll("[data-cat-viewport]").forEach((x) => {
        x.setAttribute("aria-pressed", String(x === b));
      });
      canvasEl.classList.toggle("is-mobile", b.dataset.catViewport === "mobile");
    });
  });
  try {
    const saved = localStorage.getItem("cat.appearance");
    if (saved === "classic" || saved === "island" || saved === "swiss" || saved === "industrial") setAppearance(saved);
  } catch (_) {}

  function readHashPage() {
    const m = location.hash.match(/^#page=([^&]+)$/);
    return m ? decodeURIComponent(m[1]) : "";
  }

  function getFilteredClasses() {
    const q = searchQuery.trim().toLowerCase();
    return classes.filter((c) => {
      if (classFilter !== "all" && !c.flags.includes(classFilter)) return false;
      if (q && !c.name.toLowerCase().includes(q)) return false;
      return true;
    });
  }

  function renderSidebar() {
    const q = searchQuery.trim().toLowerCase();
    const parts = [];

    for (const g of CURATED_GROUPS) {
      const items = q
        ? g.items.filter(
            (it) =>
              it.title.toLowerCase().includes(q) ||
              (it.classes || []).some((c) => c.toLowerCase().includes(q))
          )
        : g.items;
      if (q && !items.length) continue;
      const collapsed = !q && collapsedGroups.has(g.id);
      const listHtml = items
        .map(
          (it) => `
        <button type="button" class="cat-nav-item${activePageId === it.id ? " is-active" : ""}" data-page="${escapeAttr(it.id)}">
          <span class="cat-nav-item-label">${escapeHtml(it.title)}</span>
        </button>`
        )
        .join("");
      parts.push(`
        <div class="cat-group${collapsed ? " is-collapsed" : ""}" data-group="${g.id}">
          <button type="button" class="cat-group-btn" data-toggle-group="${g.id}">
            <span>${g.label}</span>
            <span class="cat-group-arrow">▾</span>
          </button>
          <div class="cat-group-list">${listHtml}</div>
        </div>`);
    }

    // All 720 CSS classes group
    const filteredClasses = getFilteredClasses();
    const isClsActive = activePageId.startsWith("cls:");
    const clsCollapsed = !q && !isClsActive && classFilter === "all" && collapsedGroups.has("all-classes");
    const filterRow = CLASS_FILTERS.map(
      (f) => `<button type="button" class="cat-mini-pill${classFilter === f.id ? " is-active" : ""}" data-cls-filter="${f.id}">${f.label}</button>`
    ).join("");
    const clsItems = filteredClasses.length
      ? filteredClasses
          .map((c) => {
            const dot = c.flags.includes("missing_css")
              ? "cat-dot-danger"
              : c.flags.includes("unused_css")
              ? "cat-dot-warn"
              : c.flags.includes("multi_def")
              ? "cat-dot-accent"
              : "";
            const pid = "cls:" + c.name;
            return `
        <button type="button" class="cat-nav-item is-mono${activePageId === pid ? " is-active" : ""}" data-page="${escapeAttr(pid)}" title=".${escapeAttr(c.name)}">
          <span class="cat-nav-item-label">.${escapeHtml(c.name)}</span>
          ${dot ? `<span class="cat-nav-dot ${dot}"></span>` : ""}
        </button>`;
          })
          .join("")
      : `<div class="cat-empty">无匹配类名</div>`;

    parts.push(`
      <div class="cat-group${clsCollapsed ? " is-collapsed" : ""}" data-group="all-classes">
        <button type="button" class="cat-group-btn" data-toggle-group="all-classes">
          <span>全量类名（${filteredClasses.length}）</span>
          <span class="cat-group-arrow">▾</span>
        </button>
        <div class="cat-group-list">
          <div class="cat-filter-row">${filterRow}</div>
          ${clsItems}
        </div>
      </div>`);

    sidebarEl.innerHTML = parts.join("");
  }

  sidebarEl.addEventListener("click", (e) => {
    const toggle = e.target.closest("[data-toggle-group]");
    if (toggle) {
      const gid = toggle.dataset.toggleGroup;
      if (collapsedGroups.has(gid)) collapsedGroups.delete(gid);
      else collapsedGroups.add(gid);
      toggle.closest(".cat-group")?.classList.toggle("is-collapsed");
      return;
    }
    const fbtn = e.target.closest("[data-cls-filter]");
    if (fbtn) {
      classFilter = fbtn.dataset.clsFilter;
      collapsedGroups.delete("all-classes");
      renderSidebar();
      return;
    }
    const item = e.target.closest("[data-page]");
    if (item) {
      selectPage(item.dataset.page);
    }
  });

  searchEl.addEventListener("input", () => {
    searchQuery = searchEl.value;
    renderSidebar();
  });

  // Keyboard up/down navigation in sidebar
  document.addEventListener("keydown", (e) => {
    if (e.target.tagName === "INPUT" || e.target.tagName === "TEXTAREA" || e.target.tagName === "SELECT") return;
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    const btns = Array.from(sidebarEl.querySelectorAll(".cat-nav-item")).filter(
      (b) => b.offsetParent !== null
    );
    if (!btns.length) return;
    const idx = btns.findIndex((b) => b.dataset.page === activePageId);
    const next = e.key === "ArrowDown" ? Math.min(btns.length - 1, idx + 1) : Math.max(0, idx - 1);
    if (next !== idx && btns[next]) {
      e.preventDefault();
      selectPage(btns[next].dataset.page);
      btns[next].scrollIntoView({ block: "nearest" });
    }
  });

  function selectPage(pageId) {
    if (pageId.startsWith("cls:") && !classMap.has(pageId.slice(4))) pageId = "overview";
    if (!pageId.startsWith("cls:") && !curatedMap.has(pageId)) pageId = "overview";
    activePageId = pageId;
    location.hash = "page=" + encodeURIComponent(pageId);

    if (pageId.startsWith("cls:")) collapsedGroups.delete("all-classes");

    renderSidebar();
    canvasEl.scrollTop = 0;

    if (pageId.startsWith("cls:")) {
      const clsName = pageId.slice(4);
      bcGroupEl.textContent = "全量类名";
      bcTitleEl.textContent = "." + clsName;
      bcTitleEl.className = "cat-bc-title cat-mono";
      renderClassInspector(clsName);
    } else {
      const entry = curatedMap.get(pageId);
      bcGroupEl.textContent = entry.groupLabel;
      bcTitleEl.textContent = entry.title;
      bcTitleEl.className = "cat-bc-title";
      if (entry.render) {
        entry.render();
      } else {
        renderSpecimenPage(entry);
      }
    }
    bindPageInteractions();
  }

  function bindPageInteractions() {
    pageEl.querySelectorAll("[data-appearance-choice]").forEach((btn) => {
      btn.setAttribute("aria-pressed", String(btn.dataset.appearanceChoice === document.documentElement.dataset.appearance));
      btn.addEventListener("click", () => setAppearance(btn.dataset.appearanceChoice));
    });
    pageEl.querySelectorAll("[data-jump-page]").forEach((btn) => {
      btn.addEventListener("click", () => selectPage(btn.dataset.jumpPage));
    });
    pageEl.querySelectorAll("[data-jump-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        classFilter = btn.dataset.jumpFilter;
        collapsedGroups.delete("all-classes");
        renderSidebar();
        const first = getFilteredClasses()[0];
        if (first) selectPage("cls:" + first.name);
      });
    });
    pageEl.querySelectorAll("[data-demo-dd-toggle]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = document.getElementById(btn.dataset.demoDdToggle);
        if (!target) return;
        const open = target.hidden;
        target.hidden = !open;
        btn.setAttribute("aria-expanded", String(open));
      });
    });
    pageEl.querySelectorAll("[data-demo-tabs]").forEach((bar) => {
      bar.addEventListener("click", (e) => {
        const tab = e.target.closest(".slim-tab");
        if (!tab) return;
        bar.querySelectorAll(".slim-tab").forEach((t) => t.classList.remove("is-active"));
        tab.classList.add("is-active");
      });
    });
    pageEl.querySelectorAll("[data-demo-dialog]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const d = document.getElementById(btn.dataset.demoDialog);
        if (d && typeof d.showModal === "function") d.showModal();
      });
    });
    pageEl.querySelectorAll("[data-copy-icon]").forEach((btn) => {
      btn.addEventListener("click", () => {
        navigator.clipboard?.writeText(`<svg><use href="#${btn.dataset.copyIcon}"/></svg>`).then(() => {
          btn.classList.add("is-copied");
          setTimeout(() => btn.classList.remove("is-copied"), 800);
        }).catch(() => {});
      });
    });
  }

  document.querySelectorAll("[data-demo-close]").forEach((btn) => {
    btn.addEventListener("click", () => btn.closest("dialog")?.close());
  });

  // ---- Page renderers ----

  function renderSpecimenPage(entry) {
    const stageCls = [
      "cat-stage-box",
      entry.paper ? "is-paper" : "",
      entry.centered ? "is-centered" : "",
    ].filter(Boolean).join(" ");

    const chips = (entry.classes || [])
      .map((name) => {
        const info = classMap.get(name);
        const defs = info ? info.defCount : 0;
        return `<button type="button" class="cat-chip-link" data-jump-page="cls:${escapeAttr(name)}">.${escapeHtml(name)} <span class="cat-muted">${defs}</span></button>`;
      })
      .join("");

    pageEl.innerHTML = `
      <div class="${stageCls}">${entry.html}</div>
      ${
        chips
          ? `<div class="cat-meta-card">
              <div class="cat-meta-head"><span>关联类名</span></div>
              <div class="cat-row">${chips}</div>
            </div>`
          : ""
      }`;
  }

  function renderOverview() {
    const metrics = [
      { label: "CSS 类总数", value: summary.totalClasses, filter: "all" },
      { label: "已定义类", value: summary.definedClasses, filter: "all" },
      { label: "未引用", value: summary.unusedCss, tone: "warn", filter: "unused_css" },
      { label: "单处引用", value: summary.singleUse, filter: "single_use" },
      { label: "多处定义", value: summary.multiDef, tone: "accent", filter: "multi_def" },
      { label: "缺 CSS 定义", value: summary.missingCss, tone: "danger", filter: "missing_css" },
      { label: "设计变量", value: summary.totalTokens, page: "tok-all" },
      { label: "SVG 图标", value: summary.totalSymbols, page: "icons-svg" },
    ];
    const metricHtml = metrics
      .map((m) => {
        const attr = m.page
          ? `data-jump-page="${m.page}"`
          : `data-jump-filter="${m.filter}"`;
        return `<button type="button" class="cat-metric${m.tone ? " tone-" + m.tone : ""}" ${attr}>
          <div class="cat-metric-val">${m.value}</div>
          <div class="cat-metric-lbl">${m.label}</div>
        </button>`;
      })
      .join("");

    const fileRows = summary.cssFiles
      .map(
        (f) => `<tr>
          <td class="cat-mono">${f.label}</td>
          <td>${(f.bytes / 1024).toFixed(1)} KB</td>
          <td>${f.lines}</td>
          <td>${f.classes}</td>
        </tr>`
      )
      .join("");

    const top = [...classes].sort((a, b) => b.defCount - a.defCount).slice(0, 12);
    const hotHtml = top
      .map(
        (c) => `<button type="button" class="cat-hotspot" data-jump-page="cls:${escapeAttr(c.name)}">
          <span class="cat-mono">.${escapeHtml(c.name)}</span>
          <span class="cat-hotspot-n">${c.defCount}</span>
        </button>`
      )
      .join("");

    pageEl.innerHTML = `
      <div class="cat-metrics">${metricHtml}</div>
      <div class="cat-grid-2">
        <div class="cat-meta-card">
          <div class="cat-meta-head"><span>样式文件体量</span></div>
          <div class="cat-table-wrap">
            <table class="cat-table">
              <thead><tr><th>文件</th><th>大小</th><th>行数</th><th>类数</th></tr></thead>
              <tbody>${fileRows}</tbody>
            </table>
          </div>
        </div>
        <div class="cat-meta-card">
          <div class="cat-meta-head"><span>重复定义热点</span></div>
          <div class="cat-hotspots">${hotHtml}</div>
        </div>
      </div>`;
  }

  function renderTokenPage(kind) {
    const isColor = (t) =>
      /^(#|rgb|hsl|color-mix)/i.test((t.classic || t.island || t.swiss || t.industrial || "").trim());
    const isShape = (t) => /radius|shadow|border|line|width|space|gap/i.test(t.name);

    const list = tokens.filter((t) => {
      if (kind === "color") return isColor(t);
      if (kind === "shape") return !isColor(t) && isShape(t);
      if (kind === "other") return !isColor(t) && !isShape(t);
      return true;
    });

    const rows = list
      .map(
        (t) => `<tr>
          <td class="cat-mono">${escapeHtml(t.name)}</td>
          <td>${renderSwatch(t.classic)}</td>
          <td>${renderSwatch(t.island)}</td>
          <td>${renderSwatch(t.swiss)}</td>
          <td>${renderSwatch(t.industrial)}</td>
        </tr>`
      )
      .join("");

    pageEl.innerHTML = `
      <div class="cat-table-wrap">
        <table class="cat-table">
          <thead><tr><th>变量</th><th>classic</th><th>island</th><th>swiss</th><th>industrial</th></tr></thead>
          <tbody>${rows || `<tr><td colspan="4" class="cat-empty">暂无</td></tr>`}</tbody>
        </table>
      </div>`;
  }

  function renderInlineTokenPage(pageName) {
    const modes = inlinePageTokens[pageName] || {};
    const names = Array.from(
      new Set([
        ...Object.keys(modes.classic || {}),
        ...Object.keys(modes.island || {}),
        ...Object.keys(modes.swiss || {}),
        ...Object.keys(modes.industrial || {}),
      ])
    ).sort();
    const rows = names
      .map(
        (n) => `<tr>
          <td class="cat-mono">${escapeHtml(n)}</td>
          <td>${renderSwatch(modes.classic?.[n] || "")}</td>
          <td>${renderSwatch(modes.island?.[n] || modes.classic?.[n] || "")}</td>
          <td>${renderSwatch(modes.swiss?.[n] || modes.classic?.[n] || "")}</td>
          <td>${renderSwatch(modes.industrial?.[n] || modes.classic?.[n] || "")}</td>
        </tr>`
      )
      .join("");
    pageEl.innerHTML = `
      <div class="cat-table-wrap">
        <table class="cat-table">
          <thead><tr><th>变量</th><th>classic</th><th>island</th><th>swiss</th><th>industrial</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>`;
  }

  function renderIconsPage() {
    pageEl.innerHTML = `
      <div class="cat-icons-grid">
        ${symbols
          .map(
            (s) => `<button type="button" class="cat-icon-tile" data-copy-icon="${escapeAttr(s.id)}" title="复制 #${escapeAttr(s.id)}">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><use href="#${escapeAttr(s.id)}"/></svg>
              <span class="cat-mono">${escapeHtml(s.id)}</span>
            </button>`
          )
          .join("")}
      </div>`;
  }

  function renderAssetsPage() {
    pageEl.innerHTML = `
      <div class="cat-assets-grid">
        ${assets
          .map(
            (a) => `<div class="cat-asset-tile">
              <div class="cat-asset-preview"><img src="../../backend/app/${escapeAttr(a.path)}" alt="${escapeAttr(a.name)}" loading="lazy"></div>
              <div class="cat-asset-name cat-mono" title="${escapeAttr(a.path)}">${escapeHtml(a.name)}</div>
              <div class="cat-muted" style="font-size:11px;">${(a.size / 1024).toFixed(1)} KB</div>
            </div>`
          )
          .join("")}
      </div>`;
  }

  function renderClassInspector(clsName) {
    const info = classMap.get(clsName);
    if (!info) return;

    const badges = info.flags
      .map((f) => {
        const meta = FLAG_META[f];
        return meta ? `<span class="cat-tag ${meta.cls}">${meta.label}</span>` : "";
      })
      .join("");

    const formatLocs = (arr) =>
      arr && arr.length
        ? arr
            .map(
              (item) => `<div class="cat-mono" style="line-height:1.6;">
                <strong>${escapeHtml(item.file)}</strong>
                <span class="cat-muted">L${item.lines.slice(0, 12).join(", ")}${item.lines.length > 12 ? `…+${item.lines.length - 12}` : ""}</span>
              </div>`
            )
            .join("")
        : `<span class="cat-muted">无</span>`;

    // Find curated specimens referencing this class
    const related = Array.from(curatedMap.values()).filter((it) =>
      (it.classes || []).includes(clsName)
    );
    const relatedHtml = related.length
      ? `<div class="cat-meta-card">
          <div class="cat-meta-head"><span>所属标本页</span></div>
          <div class="cat-row">${related.map((r) => `<button type="button" class="cat-chip-link" data-jump-page="${escapeAttr(r.id)}">${escapeHtml(r.title)}</button>`).join("")}</div>
        </div>`
      : "";

    pageEl.innerHTML = `
      <div class="cat-stage-box is-paper is-centered">
        <div id="cat-live-sample" class="${escapeAttr(clsName)}">示例内容 .${escapeHtml(clsName)}</div>
      </div>

      ${relatedHtml}

      <div class="cat-meta-card">
        <div class="cat-meta-head">
          <span>状态与计算样式</span>
          <div class="cat-tags">${badges || `<span class="cat-tag">常规</span>`}</div>
        </div>
        <div class="cat-table-wrap">
          <table class="cat-table">
            <thead><tr><th>属性</th><th>当前外观值</th></tr></thead>
            <tbody id="cat-computed-body"></tbody>
          </table>
        </div>
      </div>

      <div class="cat-grid-2">
        <div class="cat-meta-card">
          <div class="cat-meta-head"><span>定义位置</span><span>${info.defCount}</span></div>
          ${formatLocs(info.defs)}
        </div>
        <div class="cat-meta-card">
          <div class="cat-meta-head"><span>引用位置</span><span>${info.refCount}</span></div>
          ${formatLocs([...info.htmlRefs, ...info.jsRefs])}
        </div>
      </div>`;

    refreshComputedInspector();
  }

  function refreshComputedInspector() {
    const sample = document.getElementById("cat-live-sample");
    const tbody = document.getElementById("cat-computed-body");
    if (!sample || !tbody) return;
    const cs = getComputedStyle(sample);
    const props = [
      "display",
      "color",
      "backgroundColor",
      "border",
      "borderRadius",
      "boxShadow",
      "fontSize",
      "fontWeight",
      "padding",
      "gap",
    ];
    tbody.innerHTML = props
      .map((p) => `<tr><td class="cat-mono">${p}</td><td class="cat-mono">${escapeHtml(cs[p] || "")}</td></tr>`)
      .join("");
  }

  function renderSwatch(val) {
    if (!val) return `<span class="cat-muted">—</span>`;
    const isColor = /^(#|rgb|hsl|color-mix)/i.test(val.trim());
    const sw = isColor ? `<span class="cat-swatch" style="background:${escapeAttr(val)}"></span>` : "";
    return `<div class="cat-tok-val">${sw}<span class="cat-mono">${escapeHtml(val)}</span></div>`;
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (ch) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch])
    );
  }
  function escapeAttr(s) {
    return escapeHtml(s);
  }

  window.addEventListener("hashchange", () => {
    const next = readHashPage();
    if (next && next !== activePageId) selectPage(next);
  });

  // Boot
  selectPage(activePageId);
})();
