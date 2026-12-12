use serde::{Deserialize, Serialize};
use std::fs;
use std::path::{Path, PathBuf};
use tauri::Url;

pub const DEFAULT_WEB_URL: &str = "https://ryan406.online/xiaoyuan/";

fn default_web_url() -> String {
    DEFAULT_WEB_URL.to_string()
}

fn default_mode() -> String {
    "confirm".to_string()
}

fn default_idle_timeout() -> f64 {
    600.0
}

fn default_true() -> bool {
    true
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DesktopConfig {
    #[serde(default = "default_web_url")]
    pub web_url: String,
    #[serde(default)]
    pub token: String,
    #[serde(default)]
    pub node_id: String,
    #[serde(default)]
    pub node_name: String,
    #[serde(default = "default_mode", alias = "control_mode")]
    pub default_mode: String,
    #[serde(default = "default_idle_timeout")]
    pub idle_timeout_seconds: f64,
    #[serde(default)]
    pub autostart: bool,
    #[serde(default = "default_true")]
    pub show_hud: bool,
}

impl Default for DesktopConfig {
    fn default() -> Self {
        Self {
            web_url: default_web_url(),
            token: String::new(),
            node_id: String::new(),
            node_name: String::new(),
            default_mode: default_mode(),
            idle_timeout_seconds: default_idle_timeout(),
            autostart: false,
            show_hud: true,
        }
    }
}

impl DesktopConfig {
    pub fn is_paired(&self) -> bool {
        !self.token.trim().is_empty()
    }

    pub fn normalized(self) -> Self {
        let mode = self.default_mode.trim().to_ascii_lowercase();
        let clean_mode = match mode.as_str() {
            "off" | "confirm" | "auto" => mode,
            _ => "confirm".to_string(),
        };
        let idle = if self.idle_timeout_seconds.is_finite() {
            self.idle_timeout_seconds.clamp(30.0, 3600.0)
        } else {
            600.0
        };
        Self {
            web_url: normalize_web_url(&self.web_url),
            token: self.token.trim().to_string(),
            node_id: self.node_id.trim().chars().take(64).collect(),
            node_name: self.node_name.trim().chars().take(80).collect(),
            default_mode: clean_mode,
            idle_timeout_seconds: idle,
            autostart: self.autostart,
            show_hud: self.show_hud,
        }
    }

    pub fn workbench_url(&self) -> Result<Url, String> {
        let mut parsed = Url::parse(&normalize_web_url(&self.web_url))
            .map_err(|e| format!("无效的工作台地址：{e}"))?;
        let has_flag = parsed
            .query_pairs()
            .any(|(k, _)| k == "desktop_shell");
        if !has_flag {
            parsed.query_pairs_mut().append_pair("desktop_shell", "1");
        }
        Ok(parsed)
    }
}

pub fn normalize_web_url(raw: &str) -> String {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return DEFAULT_WEB_URL.to_string();
    }
    let candidate = if trimmed.contains("://") {
        trimmed.to_string()
    } else {
        format!("https://{trimmed}")
    };
    let Ok(mut parsed) = Url::parse(&candidate) else {
        return DEFAULT_WEB_URL.to_string();
    };
    let scheme = parsed.scheme();
    if (scheme != "http" && scheme != "https") || parsed.host_str().is_none() {
        return DEFAULT_WEB_URL.to_string();
    }
    parsed.set_query(None);
    parsed.set_fragment(None);
    let path = parsed.path().to_string();
    if path.is_empty() {
        parsed.set_path("/");
    } else if !path.ends_with('/') {
        parsed.set_path(&format!("{path}/"));
    }
    parsed.to_string()
}

pub fn config_dir() -> PathBuf {
    dirs::home_dir()
        .unwrap_or_else(|| PathBuf::from("."))
        .join(".xiaoyuan")
}

pub fn primary_config_path() -> PathBuf {
    config_dir().join("desktop_client.json")
}

pub fn legacy_alt_config_path() -> PathBuf {
    dirs::home_dir()
        .unwrap_or_else(|| PathBuf::from("."))
        .join(".xiaoyuan-desktop")
        .join("config.json")
}

pub fn webview_storage_dir() -> PathBuf {
    let dir = config_dir().join("webview_storage");
    let _ = fs::create_dir_all(&dir);
    dir
}

pub fn load_config() -> DesktopConfig {
    let primary = primary_config_path();
    let target = if primary.is_file() {
        primary
    } else {
        let alt = legacy_alt_config_path();
        if alt.is_file() {
            alt
        } else {
            primary
        }
    };
    load_config_from(&target)
}

pub fn load_config_from(path: &Path) -> DesktopConfig {
    let Ok(text) = fs::read_to_string(path) else {
        return DesktopConfig::default();
    };
    serde_json::from_str::<DesktopConfig>(&text)
        .map(DesktopConfig::normalized)
        .unwrap_or_default()
}

pub fn save_config(cfg: DesktopConfig) -> Result<DesktopConfig, String> {
    let clean = cfg.normalized();
    let path = primary_config_path();
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| format!("无法创建配置目录：{e}"))?;
    }
    let tmp = path.with_extension("json.tmp");
    let mut payload =
        serde_json::to_string_pretty(&clean).map_err(|e| format!("序列化配置失败：{e}"))?;
    payload.push('\n');
    fs::write(&tmp, payload.as_bytes()).map_err(|e| format!("写入配置文件失败：{e}"))?;
    set_private_permissions(&tmp);
    fs::rename(&tmp, &path).map_err(|e| format!("保存配置文件失败：{e}"))?;
    set_private_permissions(&path);
    Ok(clean)
}

#[cfg(unix)]
fn set_private_permissions(path: &Path) {
    use std::os::unix::fs::PermissionsExt;
    let _ = fs::set_permissions(path, fs::Permissions::from_mode(0o600));
}

#[cfg(not(unix))]
fn set_private_permissions(_path: &Path) {}

pub fn desktop_user_agent(version: &str) -> String {
    #[cfg(target_os = "macos")]
    {
        format!(
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) XiaoyuanDesktop/{version}"
        )
    }
    #[cfg(not(target_os = "macos"))]
    {
        format!(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36 XiaoyuanDesktop/{version}"
        )
    }
}
