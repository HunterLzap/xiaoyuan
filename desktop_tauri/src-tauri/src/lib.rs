mod config;
mod hud;
mod permissions;
mod sidecar;
mod tray;
mod updater;

use config::{
    desktop_user_agent, load_config, primary_config_path, save_config, webview_storage_dir,
    DesktopConfig,
};
use permissions::{check_system_permissions, open_permission_settings as open_os_perm, PermissionStatus};
use serde::{Deserialize, Serialize};
use sidecar::SidecarManager;
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;
use std::time::Duration;
use tauri::{AppHandle, Manager, RunEvent, WebviewUrl, WebviewWindow, WebviewWindowBuilder, WindowEvent};
use tauri_plugin_autostart::{MacosLauncher, ManagerExt};
use tauri_plugin_global_shortcut::ShortcutState;

pub const APP_VERSION: &str = env!("CARGO_PKG_VERSION");

static QUITTING: AtomicBool = AtomicBool::new(false);

#[derive(Debug, Serialize)]
struct SetupState {
    web_url: String,
    has_token: bool,
    default_mode: String,
    autostart: bool,
    perms: PermissionStatus,
}

#[derive(Debug, Deserialize)]
struct SaveSetupPayload {
    web_url: Option<String>,
    token: Option<String>,
    default_mode: Option<String>,
    autostart: Option<bool>,
}

#[tauri::command]
fn get_setup_state(app: AppHandle) -> SetupState {
    let cfg = load_config();
    let autostart = app.autolaunch().is_enabled().unwrap_or(cfg.autostart);
    SetupState {
        web_url: cfg.web_url.clone(),
        has_token: cfg.is_paired(),
        default_mode: cfg.default_mode,
        autostart,
        perms: check_system_permissions(),
    }
}

#[tauri::command]
fn check_permissions() -> PermissionStatus {
    check_system_permissions()
}

#[tauri::command]
fn open_permission_settings(kind: String) -> bool {
    open_os_perm(&kind)
}

#[tauri::command]
fn save_setup(app: AppHandle, payload: SaveSetupPayload) -> Result<(), String> {
    let prev = load_config();
    let next_token = payload
        .token
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_string)
        .unwrap_or(prev.token);

    let autostart_flag = payload.autostart.unwrap_or(prev.autostart);
    let updated = save_config(DesktopConfig {
        web_url: payload.web_url.unwrap_or(prev.web_url),
        token: next_token,
        node_id: prev.node_id,
        node_name: prev.node_name,
        default_mode: payload.default_mode.unwrap_or(prev.default_mode),
        idle_timeout_seconds: prev.idle_timeout_seconds,
        autostart: autostart_flag,
        show_hud: prev.show_hud,
    })?;

    if autostart_flag {
        let _ = app.autolaunch().enable();
    } else {
        let _ = app.autolaunch().disable();
    }

    if let Some(sc) = app.try_state::<SidecarManager>() {
        sc.reload();
        tray::refresh_tray(&app, &sc.current_state());
    }

    if let Some(setup_win) = app.get_webview_window("setup") {
        let _ = setup_win.hide();
    }

    let target_url = updated.workbench_url()?;
    if let Some(main_win) = app.get_webview_window("main") {
        let _ = main_win.navigate(target_url);
        let _ = main_win.unminimize();
        let _ = main_win.show();
        let _ = main_win.set_focus();
    } else {
        let _ = create_main_window(&app, &updated, true);
    }

    Ok(())
}

#[tauri::command]
fn submit_quickbar_prompt(app: AppHandle, text: String) -> Result<bool, String> {
    let prompt = text.trim();
    hide_quickbar(app.clone());
    if prompt.is_empty() {
        return Ok(false);
    }

    let cfg = load_config();
    let main_win = match app.get_webview_window("main") {
        Some(win) => win,
        None => create_main_window(&app, &cfg, true)?,
    };
    let _ = main_win.unminimize();
    let _ = main_win.show();
    let _ = main_win.set_focus();

    let js_text = serde_json::to_string(prompt).map_err(|e| e.to_string())?;
    let script = format!(
        "(() => {{\
           const text = {js_text};\
           if (typeof window.xiaoyuanSubmitPrompt === 'function') {{\
             window.xiaoyuanSubmitPrompt(text);\
             return;\
           }}\
           const box = document.getElementById('message');\
           const form = document.getElementById('chat-form');\
           if (!box || !form) return;\
           box.value = text;\
           box.dispatchEvent(new Event('input', {{ bubbles: true }}));\
           form.requestSubmit();\
         }})();"
    );
    main_win.eval(&script).map_err(|e| e.to_string())?;
    Ok(true)
}

#[tauri::command]
fn hide_quickbar(app: AppHandle) {
    if let Some(qb) = app.get_webview_window("quickbar") {
        let _ = qb.hide();
    }
}

#[tauri::command]
fn expand_main_window(app: AppHandle) {
    hide_quickbar(app.clone());
    show_main_or_setup(&app);
}

fn create_main_window(
    app: &AppHandle,
    cfg: &DesktopConfig,
    visible: bool,
) -> Result<WebviewWindow, String> {
    let url = cfg.workbench_url()?;
    let ua = desktop_user_agent(APP_VERSION);
    let data_dir = webview_storage_dir();
    WebviewWindowBuilder::new(app, "main", WebviewUrl::External(url))
        .title("小圆")
        .inner_size(1120.0, 760.0)
        .min_inner_size(820.0, 560.0)
        .center()
        .user_agent(&ua)
        .data_directory(data_dir)
        .visible(visible)
        .build()
        .map_err(|e| format!("创建主窗口失败：{e}"))
}

fn ensure_quickbar_window(app: &AppHandle) -> Option<WebviewWindow> {
    if let Some(qb) = app.get_webview_window("quickbar") {
        return Some(qb);
    }
    WebviewWindowBuilder::new(app, "quickbar", WebviewUrl::App("quickbar.html".into()))
        .title("小圆快捷条")
        .inner_size(620.0, 74.0)
        .decorations(false)
        .always_on_top(true)
        .resizable(false)
        .skip_taskbar(true)
        .center()
        .visible(false)
        .build()
        .ok()
}

pub fn open_setup_window(app: &AppHandle) {
    if let Some(win) = app.get_webview_window("setup") {
        let _ = win.unminimize();
        let _ = win.show();
        let _ = win.set_focus();
        let _ = win.eval("window.location.reload();");
        return;
    }
    let _ = WebviewWindowBuilder::new(app, "setup", WebviewUrl::App("setup.html".into()))
        .title("连接小圆工作台")
        .inner_size(520.0, 660.0)
        .resizable(false)
        .center()
        .visible(true)
        .build();
}

pub fn show_main_or_setup(app: &AppHandle) {
    if let Some(main_win) = app.get_webview_window("main") {
        let _ = main_win.unminimize();
        let _ = main_win.show();
        let _ = main_win.set_focus();
        return;
    }
    let cfg = load_config();
    if cfg.is_paired() {
        let _ = create_main_window(app, &cfg, true);
    } else {
        open_setup_window(app);
    }
}

pub fn toggle_quickbar(app: &AppHandle) {
    let Some(qb) = ensure_quickbar_window(app) else {
        show_main_or_setup(app);
        return;
    };
    if qb.is_visible().unwrap_or(false) {
        let _ = qb.hide();
    } else {
        let _ = qb.center();
        let _ = qb.show();
        let _ = qb.set_focus();
        let _ = qb.eval("window.focusQuickbar && window.focusQuickbar();");
    }
}

pub fn quit_application(app: &AppHandle) {
    QUITTING.store(true, Ordering::SeqCst);
    if let Some(sc) = app.try_state::<SidecarManager>() {
        sc.stop();
    }
    app.exit(0);
}

pub fn run() {
    let initial_cfg = load_config();
    let sidecar_mgr = SidecarManager::new(&initial_cfg.default_mode, initial_cfg.is_paired());

    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_autostart::init(MacosLauncher::LaunchAgent, None))
        .manage(sidecar_mgr.clone())
        .invoke_handler(tauri::generate_handler![
            get_setup_state,
            check_permissions,
            open_permission_settings,
            save_setup,
            submit_quickbar_prompt,
            hide_quickbar,
            expand_main_window,
        ])
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                if !QUITTING.load(Ordering::SeqCst) {
                    api.prevent_close();
                    let _ = window.hide();
                }
            }
        })
        .setup(move |app| {
            let handle = app.handle();
            let cfg = load_config();

            // Register OS-appropriate global shortcuts:
            // Quick Bar (Option+Space on macOS, Alt+Shift+Space on Windows) + Global Abort (Ctrl+Alt+Esc).
            let quickbar_hotkey = if cfg!(target_os = "macos") {
                "Alt+Space"
            } else {
                "Alt+Shift+Space"
            };
            let abort_hotkey = "Control+Alt+Escape";
            if let Ok(shortcut_builder) = tauri_plugin_global_shortcut::Builder::new()
                .with_shortcuts([quickbar_hotkey, abort_hotkey])
            {
                let plugin = shortcut_builder
                    .with_handler(|app_handle, shortcut, event| {
                        if event.state() != ShortcutState::Pressed {
                            return;
                        }
                        if shortcut.key == tauri_plugin_global_shortcut::Code::Escape {
                            if let Some(sidecar) = app_handle.try_state::<SidecarManager>() {
                                sidecar.abort();
                                tray::refresh_tray(app_handle, &sidecar.current_state());
                            }
                            hud::emit_hud(
                                app_handle,
                                hud::HudPayload {
                                    op: "hide".to_string(),
                                    label: String::new(),
                                    tone: "idle".to_string(),
                                    rect: None,
                                },
                            );
                        } else {
                            toggle_quickbar(app_handle);
                        }
                    })
                    .build();
                let _ = handle.plugin(plugin);
            }

            let _ = ensure_quickbar_window(handle);
            if cfg.is_paired() {
                let _ = create_main_window(handle, &cfg, true);
            } else {
                open_setup_window(handle);
            }

            tray::setup_tray(handle)?;

            if let Some(sc) = handle.try_state::<SidecarManager>() {
                sc.start(handle.clone(), primary_config_path());
            }

            // Silent update check 10 seconds after launch.
            let update_handle = handle.clone();
            thread::spawn(move || {
                thread::sleep(Duration::from_secs(10));
                if !QUITTING.load(Ordering::SeqCst) {
                    updater::check_update_async(update_handle, true);
                }
            });

            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building Xiaoyuan Tauri application");

    app.run(|app_handle, event| match event {
        #[cfg(target_os = "macos")]
        RunEvent::Reopen {
            has_visible_windows,
            ..
        } => {
            if !has_visible_windows {
                show_main_or_setup(app_handle);
            }
        }
        RunEvent::Exit => {
            QUITTING.store(true, Ordering::SeqCst);
            if let Some(sc) = app_handle.try_state::<SidecarManager>() {
                sc.stop();
            }
        }
        _ => {}
    });
}
