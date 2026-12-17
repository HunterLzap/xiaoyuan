use crate::config::{load_config, save_config};
use crate::sidecar::{NodeState, SidecarManager};
use crate::APP_VERSION;
use tauri::image::Image;
use tauri::menu::{CheckMenuItem, Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::TrayIconBuilder;
#[cfg(not(target_os = "macos"))]
use tauri::tray::{MouseButton, MouseButtonState, TrayIconEvent};
use tauri::{AppHandle, Manager, Wry};
use tauri_plugin_autostart::ManagerExt;

pub const TRAY_ID: &str = "main-tray";

pub struct TrayHandles {
    pub status_item: MenuItem<Wry>,
    pub mode_off: CheckMenuItem<Wry>,
    pub mode_confirm: CheckMenuItem<Wry>,
    pub mode_auto: CheckMenuItem<Wry>,
    pub pause_item: MenuItem<Wry>,
    pub autostart_item: CheckMenuItem<Wry>,
}

fn mode_label(mode: &str) -> &'static str {
    match mode {
        "off" => "关闭",
        "confirm" => "需确认（10 分钟闲置回关）",
        "auto" => "自由操控",
        _ => "需确认",
    }
}

fn format_status(state: &NodeState) -> String {
    if !state.paired {
        return "电脑操控：未配对".to_string();
    }
    if !state.connected {
        return "电脑操控：未连接".to_string();
    }
    let base = format!("电脑操控：{}", mode_label(&state.control_mode));
    if state.paused {
        format!("{base} · 已暂停")
    } else {
        base
    }
}

pub fn setup_tray(app: &AppHandle) -> tauri::Result<()> {
    let initial_state = app
        .try_state::<SidecarManager>()
        .map(|s| s.current_state())
        .unwrap_or_default();
    let autostart_enabled = app.autolaunch().is_enabled().unwrap_or(false);

    let quickbar_label = if cfg!(target_os = "macos") {
        "呼出快捷悬浮条 (⌥Space)"
    } else {
        "呼出快捷悬浮条 (Alt+Shift+Space)"
    };

    let status_item = MenuItem::with_id(app, "status", format_status(&initial_state), false, None::<&str>)?;
    let sep1 = PredefinedMenuItem::separator(app)?;
    let show_main = MenuItem::with_id(app, "show_main", "打开小圆工作台", true, None::<&str>)?;
    let toggle_quickbar = MenuItem::with_id(app, "toggle_quickbar", quickbar_label, true, None::<&str>)?;
    let sep2 = PredefinedMenuItem::separator(app)?;

    let mode_off = CheckMenuItem::with_id(
        app,
        "mode_off",
        "关闭操控",
        true,
        initial_state.connected && initial_state.control_mode == "off",
        None::<&str>,
    )?;
    let mode_confirm = CheckMenuItem::with_id(
        app,
        "mode_confirm",
        "需确认（10 分钟闲置回关）",
        true,
        initial_state.connected && initial_state.control_mode == "confirm",
        None::<&str>,
    )?;
    let mode_auto = CheckMenuItem::with_id(
        app,
        "mode_auto",
        "自由操控",
        true,
        initial_state.connected && initial_state.control_mode == "auto",
        None::<&str>,
    )?;
    let pause_item = MenuItem::with_id(
        app,
        "toggle_pause",
        if initial_state.paused {
            "继续操控"
        } else {
            "暂停操控（人工接管）"
        },
        true,
        None::<&str>,
    )?;
    let abort_label = if cfg!(target_os = "macos") {
        "紧急停止操控 (⌃⌥Esc)"
    } else {
        "紧急停止操控 (Ctrl+Alt+Esc)"
    };
    let abort_item = MenuItem::with_id(app, "abort", abort_label, true, None::<&str>)?;
    let sep3 = PredefinedMenuItem::separator(app)?;

    let autostart_item = CheckMenuItem::with_id(
        app,
        "autostart",
        "开机自动启动",
        true,
        autostart_enabled,
        None::<&str>,
    )?;
    let check_update = MenuItem::with_id(
        app,
        "check_update",
        format!("检查更新 (v{APP_VERSION})…"),
        true,
        None::<&str>,
    )?;
    let open_setup = MenuItem::with_id(app, "open_setup", "连接与权限设置…", true, None::<&str>)?;
    let sep4 = PredefinedMenuItem::separator(app)?;
    let quit_item = MenuItem::with_id(app, "quit", "退出小圆", true, None::<&str>)?;

    let menu = Menu::with_items(
        app,
        &[
            &status_item,
            &sep1,
            &show_main,
            &toggle_quickbar,
            &sep2,
            &mode_off,
            &mode_confirm,
            &mode_auto,
            &pause_item,
            &abort_item,
            &sep3,
            &autostart_item,
            &check_update,
            &open_setup,
            &sep4,
            &quit_item,
        ],
    )?;

    app.manage(TrayHandles {
        status_item,
        mode_off,
        mode_confirm,
        mode_auto,
        pause_item,
        autostart_item,
    });

    #[cfg(target_os = "macos")]
    let icon = Image::from_bytes(include_bytes!("../icons/tray-macos.png"))?;
    #[cfg(not(target_os = "macos"))]
    let icon = Image::from_bytes(include_bytes!("../icons/tray.png"))?;

    let mut builder = TrayIconBuilder::with_id(TRAY_ID)
        .icon(icon)
        .tooltip(format_status(&initial_state))
        .menu(&menu)
        .show_menu_on_left_click(cfg!(target_os = "macos"))
        .on_menu_event(|app_handle, event| {
            handle_menu_event(app_handle, event.id.as_ref());
        });

    #[cfg(target_os = "macos")]
    {
        builder = builder.icon_as_template(true);
    }

    #[cfg(not(target_os = "macos"))]
    {
        builder = builder.on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                crate::show_main_or_setup(tray.app_handle());
            }
        });
    }

    let _ = builder.build(app)?;
    Ok(())
}

fn handle_menu_event(app: &AppHandle, id: &str) {
    match id {
        "show_main" => crate::show_main_or_setup(app),
        "toggle_quickbar" => crate::toggle_quickbar(app),
        "mode_off" => {
            if let Some(sidecar) = app.try_state::<SidecarManager>() {
                sidecar.set_mode("off");
                refresh_tray(app, &sidecar.current_state());
            }
        }
        "mode_confirm" => {
            if let Some(sidecar) = app.try_state::<SidecarManager>() {
                sidecar.set_mode("confirm");
                refresh_tray(app, &sidecar.current_state());
            }
        }
        "mode_auto" => {
            if let Some(sidecar) = app.try_state::<SidecarManager>() {
                sidecar.set_mode("auto");
                refresh_tray(app, &sidecar.current_state());
            }
        }
        "toggle_pause" => {
            if let Some(sidecar) = app.try_state::<SidecarManager>() {
                let next_paused = !sidecar.current_state().paused;
                sidecar.set_paused(next_paused);
                refresh_tray(app, &sidecar.current_state());
            }
        }
        "abort" => {
            if let Some(sidecar) = app.try_state::<SidecarManager>() {
                sidecar.abort();
                refresh_tray(app, &sidecar.current_state());
            }
            crate::hud::emit_hud(
                app,
                crate::hud::HudPayload {
                    op: "hide".to_string(),
                    label: String::new(),
                    tone: "idle".to_string(),
                    rect: None,
                },
            );
        }
        "autostart" => {
            let currently_enabled = app.autolaunch().is_enabled().unwrap_or(false);
            let next_enabled = !currently_enabled;
            let res = if next_enabled {
                app.autolaunch().enable()
            } else {
                app.autolaunch().disable()
            };
            if res.is_ok() {
                let mut cfg = load_config();
                cfg.autostart = next_enabled;
                let _ = save_config(cfg);
            }
            if let Some(sidecar) = app.try_state::<SidecarManager>() {
                refresh_tray(app, &sidecar.current_state());
            }
        }
        "check_update" => {
            crate::updater::check_update_async(app.clone(), false);
        }
        "open_setup" => {
            crate::open_setup_window(app);
        }
        "quit" => {
            crate::quit_application(app);
        }
        _ => {}
    }
}

pub fn refresh_tray(app: &AppHandle, state: &NodeState) {
    let status_text = format_status(state);
    if let Some(handles) = app.try_state::<TrayHandles>() {
        let _ = handles.status_item.set_text(&status_text);
        let _ = handles
            .mode_off
            .set_checked(state.connected && state.control_mode == "off");
        let _ = handles
            .mode_confirm
            .set_checked(state.connected && state.control_mode == "confirm");
        let _ = handles
            .mode_auto
            .set_checked(state.connected && state.control_mode == "auto");
        let _ = handles.pause_item.set_text(if state.paused {
            "继续操控"
        } else {
            "暂停操控（人工接管）"
        });
        let auto_on = app.autolaunch().is_enabled().unwrap_or(false);
        let _ = handles.autostart_item.set_checked(auto_on);
    }
    if let Some(tray) = app.tray_by_id(TRAY_ID) {
        let _ = tray.set_tooltip(Some(&status_text));
    }
}
