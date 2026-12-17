use serde::{Deserialize, Serialize};
use serde_json::json;
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;
use tauri::AppHandle;

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

#[cfg(target_os = "windows")]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct NodeState {
    pub connected: bool,
    pub control_mode: String,
    pub paused: bool,
    pub node_name: String,
    pub paired: bool,
    pub last_error: String,
}

impl Default for NodeState {
    fn default() -> Self {
        Self {
            connected: false,
            control_mode: "confirm".to_string(),
            paused: false,
            node_name: String::new(),
            paired: false,
            last_error: String::new(),
        }
    }
}

#[derive(Debug, Deserialize)]
struct SidecarEvent {
    #[serde(default)]
    event: String,
    #[serde(default)]
    connected: bool,
    #[serde(default)]
    control_mode: String,
    #[serde(default)]
    paused: bool,
    #[serde(default)]
    node_name: String,
    #[serde(default)]
    paired: bool,
    #[serde(default)]
    last_error: String,
    #[serde(default)]
    op: String,
    #[serde(default)]
    label: String,
    #[serde(default)]
    tone: String,
    #[serde(default)]
    rect: Option<[f64; 4]>,
}

#[derive(Clone)]
pub struct SidecarManager {
    state: Arc<Mutex<NodeState>>,
    stdin_tx: Arc<Mutex<Option<ChildStdin>>>,
    child: Arc<Mutex<Option<Child>>>,
    stopping: Arc<AtomicBool>,
}

impl SidecarManager {
    pub fn new(initial_mode: &str, paired: bool) -> Self {
        Self {
            state: Arc::new(Mutex::new(NodeState {
                connected: false,
                control_mode: initial_mode.to_string(),
                paused: false,
                node_name: String::new(),
                paired,
                last_error: String::new(),
            })),
            stdin_tx: Arc::new(Mutex::new(None)),
            child: Arc::new(Mutex::new(None)),
            stopping: Arc::new(AtomicBool::new(false)),
        }
    }

    pub fn current_state(&self) -> NodeState {
        self.state
            .lock()
            .map(|g| g.clone())
            .unwrap_or_default()
    }

    pub fn start(&self, app: AppHandle, config_path: PathBuf) {
        self.stopping.store(false, Ordering::SeqCst);
        let mgr = self.clone();

        thread::spawn(move || {
            let mut backoff_secs: u64 = 2;
            while !mgr.stopping.load(Ordering::SeqCst) {
                let Some((prog, args)) = locate_sidecar_command(&config_path) else {
                    if let Ok(mut st) = mgr.state.lock() {
                        st.connected = false;
                        st.last_error = "未找到 xiaoyuan-node 进程组件".to_string();
                    }
                    crate::tray::refresh_tray(&app, &mgr.current_state());
                    sleep_interruptible(&mgr.stopping, 5);
                    continue;
                };

                let mut cmd = Command::new(&prog);
                cmd.args(&args)
                    .stdin(Stdio::piped())
                    .stdout(Stdio::piped())
                    .stderr(Stdio::null());
                #[cfg(target_os = "windows")]
                {
                    cmd.creation_flags(CREATE_NO_WINDOW);
                }

                let Ok(mut spawned) = cmd.spawn() else {
                    if let Ok(mut st) = mgr.state.lock() {
                        st.connected = false;
                        st.last_error = "无法启动 xiaoyuan-node".to_string();
                    }
                    crate::tray::refresh_tray(&app, &mgr.current_state());
                    sleep_interruptible(&mgr.stopping, backoff_secs);
                    backoff_secs = (backoff_secs * 2).min(15);
                    continue;
                };

                let child_stdin = spawned.stdin.take();
                let child_stdout = spawned.stdout.take();
                if let Ok(mut guard) = mgr.stdin_tx.lock() {
                    *guard = child_stdin;
                }
                if let Ok(mut guard) = mgr.child.lock() {
                    *guard = Some(spawned);
                }
                backoff_secs = 2;

                if let Some(stdout) = child_stdout {
                    let reader = BufReader::new(stdout);
                    for line in reader.lines() {
                        if mgr.stopping.load(Ordering::SeqCst) {
                            break;
                        }
                        let Ok(text) = line else {
                            break;
                        };
                        let trimmed = text.trim();
                        if trimmed.is_empty() {
                            continue;
                        }
                        if let Ok(ev) = serde_json::from_str::<SidecarEvent>(trimmed) {
                            if ev.event == "state" {
                                let updated = NodeState {
                                    connected: ev.connected,
                                    control_mode: if ev.control_mode.is_empty() {
                                        "confirm".to_string()
                                    } else {
                                        ev.control_mode
                                    },
                                    paused: ev.paused,
                                    node_name: ev.node_name,
                                    paired: ev.paired,
                                    last_error: ev.last_error,
                                };
                                if let Ok(mut st) = mgr.state.lock() {
                                    *st = updated.clone();
                                }
                                crate::tray::refresh_tray(&app, &updated);
                            } else if ev.event == "hud" {
                                crate::hud::emit_hud(
                                    &app,
                                    crate::hud::HudPayload {
                                        op: if ev.op.is_empty() { "status".to_string() } else { ev.op },
                                        label: ev.label,
                                        tone: if ev.tone.is_empty() { "active".to_string() } else { ev.tone },
                                        rect: ev.rect,
                                    },
                                );
                            }
                        }
                    }
                }

                // Child exited or pipe closed: clean handles and mark disconnected.
                if let Ok(mut guard) = mgr.stdin_tx.lock() {
                    *guard = None;
                }
                if let Ok(mut guard) = mgr.child.lock() {
                    if let Some(mut proc_handle) = guard.take() {
                        let _ = proc_handle.wait();
                    }
                }
                if let Ok(mut st) = mgr.state.lock() {
                    st.connected = false;
                }
                crate::hud::emit_hud(
                    &app,
                    crate::hud::HudPayload {
                        op: "hide".to_string(),
                        label: String::new(),
                        tone: "idle".to_string(),
                        rect: None,
                    },
                );
                crate::tray::refresh_tray(&app, &mgr.current_state());

                if mgr.stopping.load(Ordering::SeqCst) {
                    break;
                }
                sleep_interruptible(&mgr.stopping, backoff_secs);
                backoff_secs = (backoff_secs * 2).min(15);
            }
        });
    }

    fn send_json(&self, payload: serde_json::Value) {
        if let Ok(mut guard) = self.stdin_tx.lock() {
            if let Some(stdin) = guard.as_mut() {
                if let Ok(line) = serde_json::to_string(&payload) {
                    let _ = stdin.write_all(line.as_bytes());
                    let _ = stdin.write_all(b"\n");
                    let _ = stdin.flush();
                }
            }
        }
    }

    pub fn set_mode(&self, mode: &str) {
        if let Ok(mut st) = self.state.lock() {
            st.control_mode = mode.to_string();
            if mode == "off" {
                st.paused = false;
            }
        }
        self.send_json(json!({ "cmd": "set_mode", "mode": mode }));
    }

    pub fn set_paused(&self, paused: bool) {
        if let Ok(mut st) = self.state.lock() {
            st.paused = paused;
        }
        self.send_json(json!({ "cmd": "set_paused", "paused": paused }));
    }

    pub fn abort(&self) {
        if let Ok(mut st) = self.state.lock() {
            st.control_mode = "off".to_string();
            st.paused = false;
        }
        self.send_json(json!({ "cmd": "abort" }));
    }

    pub fn reload(&self) {
        self.send_json(json!({ "cmd": "reload" }));
    }

    pub fn stop(&self) {
        self.stopping.store(true, Ordering::SeqCst);
        self.send_json(json!({ "cmd": "stop" }));
        // Dropping stdin closes the pipe and triggers EOF shutdown in desktop_node/sidecar.py.
        if let Ok(mut guard) = self.stdin_tx.lock() {
            *guard = None;
        }
        if let Ok(mut guard) = self.child.lock() {
            if let Some(mut proc_handle) = guard.take() {
                for _ in 0..10 {
                    if let Ok(Some(_)) = proc_handle.try_wait() {
                        return;
                    }
                    thread::sleep(Duration::from_millis(120));
                }
                let _ = proc_handle.kill();
                let _ = proc_handle.wait();
            }
        }
    }
}

fn sleep_interruptible(stopping: &AtomicBool, seconds: u64) {
    let steps = seconds.saturating_mul(5);
    for _ in 0..steps {
        if stopping.load(Ordering::SeqCst) {
            return;
        }
        thread::sleep(Duration::from_millis(200));
    }
}

fn locate_sidecar_command(config_path: &Path) -> Option<(String, Vec<String>)> {
    let cfg_arg = config_path.to_string_lossy().to_string();
    let bin_name = if cfg!(target_os = "windows") {
        "xiaoyuan-node.exe"
    } else {
        "xiaoyuan-node"
    };

    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            let sibling = dir.join(bin_name);
            if sibling.is_file() {
                return Some((
                    sibling.to_string_lossy().to_string(),
                    vec!["--config".to_string(), cfg_arg],
                ));
            }
            #[cfg(target_os = "macos")]
            {
                let res_bin = dir.join("..").join("Resources").join(bin_name);
                if res_bin.is_file() {
                    return Some((
                        res_bin.to_string_lossy().to_string(),
                        vec!["--config".to_string(), cfg_arg],
                    ));
                }
            }
        }
    }

    // Local development fallback when running via `cargo tauri dev`.
    let py = if cfg!(target_os = "windows") {
        "python"
    } else {
        "python3"
    };
    Some((
        py.to_string(),
        vec![
            "-m".to_string(),
            "desktop_node.sidecar".to_string(),
            "--config".to_string(),
            cfg_arg,
        ],
    ))
}
