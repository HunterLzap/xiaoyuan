use serde::Serialize;
use tauri::{AppHandle, Emitter, Manager, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

pub const HUD_WINDOW_LABEL: &str = "hud";

#[derive(Debug, Clone, Serialize)]
pub struct HudPayload {
    pub op: String,
    pub label: String,
    pub tone: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub rect: Option<[f64; 4]>,
}

pub fn ensure_hud_window(app: &AppHandle) -> Option<WebviewWindow> {
    if let Some(win) = app.get_webview_window(HUD_WINDOW_LABEL) {
        return Some(win);
    }

    let (pos_x, pos_y, width, height) = app
        .primary_monitor()
        .ok()
        .flatten()
        .map(|m| {
            let scale = m.scale_factor().max(1.0);
            let pos = m.position();
            let size = m.size();
            (
                pos.x as f64 / scale,
                pos.y as f64 / scale,
                size.width as f64 / scale,
                size.height as f64 / scale,
            )
        })
        .unwrap_or((0.0, 0.0, 1440.0, 900.0));

    let builder = WebviewWindowBuilder::new(
        app,
        HUD_WINDOW_LABEL,
        WebviewUrl::App("hud.html".into()),
    )
    .title("")
    .position(pos_x, pos_y)
    .inner_size(width, height)
    .transparent(true)
    .decorations(false)
    .shadow(false)
    .always_on_top(true)
    .skip_taskbar(true)
    .resizable(false)
    .focused(false)
    .visible(false)
    .visible_on_all_workspaces(true);

    let win = match builder.build() {
        Ok(w) => w,
        Err(err) => {
            eprintln!("[xiaoyuan-hud] create failed: {err}");
            return None;
        }
    };

    let _ = win.set_ignore_cursor_events(true);
    let _ = win.set_content_protected(true);
    Some(win)
}

pub fn emit_hud(app: &AppHandle, payload: HudPayload) {
    if payload.op == "hide" {
        if let Some(win) = app.get_webview_window(HUD_WINDOW_LABEL) {
            let _ = win.emit("hud-event", &payload);
            let _ = win.hide();
        }
        return;
    }

    if let Some(win) = ensure_hud_window(app) {
        let _ = win.set_ignore_cursor_events(true);
        let _ = win.set_content_protected(true);
        let _ = win.show();
        let _ = win.emit("hud-event", &payload);
    }
}
