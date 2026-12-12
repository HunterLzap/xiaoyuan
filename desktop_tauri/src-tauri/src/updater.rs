use crate::config::{load_config, normalize_web_url};
use crate::APP_VERSION;
use serde::Deserialize;
use sha2::{Digest, Sha256};
use std::fs::{self, File};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tauri::{AppHandle, Url};
use tauri_plugin_dialog::{DialogExt, MessageDialogButtons, MessageDialogKind};

static UPDATING: AtomicBool = AtomicBool::new(false);

#[derive(Debug, Deserialize)]
struct LatestResponse {
    latest: Option<ReleaseInfo>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct ReleaseInfo {
    #[serde(default)]
    pub version: String,
    #[serde(default)]
    pub filename: String,
    #[serde(default)]
    pub sha256: String,
    #[serde(default)]
    pub notes: String,
    #[serde(default)]
    pub download_url: String,
}

pub fn current_platform_key() -> &'static str {
    if cfg!(target_os = "macos") {
        "macos-arm64"
    } else if cfg!(target_os = "windows") {
        "windows-x64"
    } else {
        std::env::consts::OS
    }
}

pub fn parse_semver(version: &str) -> (u64, u64, u64, String) {
    let clean = version.trim().trim_start_matches('v');
    let (main, pre) = match clean.split_once('-') {
        Some((m, p)) => (m, p.to_string()),
        None => (clean, String::new()),
    };
    let mut parts = main.split('.');
    let major = parts.next().and_then(|s| s.parse::<u64>().ok()).unwrap_or(0);
    let minor = parts.next().and_then(|s| s.parse::<u64>().ok()).unwrap_or(0);
    let patch = parts.next().and_then(|s| s.parse::<u64>().ok()).unwrap_or(0);
    (major, minor, patch, pre)
}

pub fn is_newer(candidate: &str, current: &str) -> bool {
    let c = parse_semver(candidate);
    let cur = parse_semver(current);
    if (c.0, c.1, c.2) != (cur.0, cur.1, cur.2) {
        return (c.0, c.1, c.2) > (cur.0, cur.1, cur.2);
    }
    if !cur.3.is_empty() && c.3.is_empty() {
        return true;
    }
    if cur.3.is_empty() && !c.3.is_empty() {
        return false;
    }
    c.3 > cur.3
}

fn show_info_dialog(app: &AppHandle, title: &str, message: &str) {
    let _ = app
        .dialog()
        .message(message)
        .title(title)
        .kind(MessageDialogKind::Info)
        .buttons(MessageDialogButtons::Ok)
        .blocking_show();
}

fn show_confirm_update(app: &AppHandle, title: &str, message: &str) -> bool {
    app.dialog()
        .message(message)
        .title(title)
        .kind(MessageDialogKind::Info)
        .buttons(MessageDialogButtons::OkCancelCustom(
            "立即更新".to_string(),
            "稍后".to_string(),
        ))
        .blocking_show()
}

pub fn check_update_async(app: AppHandle, silent: bool) {
    if UPDATING
        .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
        .is_err()
    {
        return;
    }

    thread::spawn(move || {
        struct Guard;
        impl Drop for Guard {
            fn drop(&mut self) {
                UPDATING.store(false, Ordering::SeqCst);
            }
        }
        let _guard = Guard;

        let cfg = load_config();
        let root = normalize_web_url(&cfg.web_url)
            .trim_end_matches('/')
            .to_string();
        if root.is_empty() {
            return;
        }
        let plat = current_platform_key();
        let url = format!("{root}/api/releases/latest?platform={plat}");
        let Ok(client) = reqwest::blocking::Client::builder()
            .timeout(Duration::from_secs(12))
            .user_agent(format!("XiaoyuanDesktop/{APP_VERSION}"))
            .build()
        else {
            return;
        };

        let mut req = client.get(&url);
        if !cfg.token.trim().is_empty() {
            req = req.header("Authorization", format!("Bearer {}", cfg.token.trim()));
        }

        let resp = match req.send() {
            Ok(r) => r,
            Err(err) => {
                if !silent {
                    show_info_dialog(&app, "小圆", &format!("检查更新失败：{err}"));
                }
                return;
            }
        };

        if resp.status().as_u16() == 401 {
            if !silent {
                show_info_dialog(
                    &app,
                    "小圆",
                    "检查更新需要先完成配对，请打开「连接与权限设置…」填入配对令牌。",
                );
            }
            return;
        }
        if !resp.status().is_success() {
            if !silent {
                show_info_dialog(
                    &app,
                    "小圆",
                    &format!("检查更新失败（HTTP {}），请稍后重试。", resp.status().as_u16()),
                );
            }
            return;
        }

        let parsed = match resp.json::<LatestResponse>() {
            Ok(data) => data,
            Err(_) => {
                if !silent {
                    show_info_dialog(&app, "小圆", "检查更新返回数据格式异常，请稍后重试。");
                }
                return;
            }
        };

        let Some(release) = parsed.latest else {
            if !silent {
                show_info_dialog(&app, "小圆", &format!("当前已是最新版本 (v{APP_VERSION})。"));
            }
            return;
        };

        if !is_newer(&release.version, APP_VERSION) {
            if !silent {
                show_info_dialog(&app, "小圆", &format!("当前已是最新版本 (v{APP_VERSION})。"));
            }
            return;
        }

        let notes = release.notes.trim();
        let prompt = if notes.is_empty() {
            format!("发现小圆新版本 v{}\n\n是否立即下载并更新？", release.version)
        } else {
            format!(
                "发现小圆新版本 v{}\n\n{}\n\n是否立即下载并更新？",
                release.version, notes
            )
        };

        if !show_confirm_update(&app, "小圆更新", &prompt) {
            return;
        }

        match download_and_verify(&cfg.web_url, &release, &cfg.token) {
            Ok(pkg_path) => match apply_update_and_restart(&pkg_path) {
                Ok(true) => {
                    crate::quit_application(&app);
                }
                Ok(false) => {
                    show_info_dialog(
                        &app,
                        "小圆",
                        &format!("已下载 v{} 至 {}", release.version, pkg_path.display()),
                    );
                }
                Err(err) => {
                    show_info_dialog(&app, "小圆", &format!("自动更新失败：{err}"));
                }
            },
            Err(err) => {
                show_info_dialog(&app, "小圆", &format!("下载更新包失败：{err}"));
            }
        }
    });
}

fn download_and_verify(web_url: &str, release: &ReleaseInfo, token: &str) -> Result<PathBuf, String> {
    if release.download_url.trim().is_empty() {
        return Err("更新包缺少下载地址".to_string());
    }
    let full_url = if release.download_url.starts_with("http://")
        || release.download_url.starts_with("https://")
    {
        release.download_url.clone()
    } else {
        let base = Url::parse(&normalize_web_url(web_url))
            .map_err(|e| format!("无效的服务地址：{e}"))?;
        let origin = format!(
            "{}://{}{}",
            base.scheme(),
            base.host_str().unwrap_or_default(),
            base.port().map(|p| format!(":{p}")).unwrap_or_default()
        );
        format!("{origin}{}", release.download_url)
    };

    let stamp = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis())
        .unwrap_or(0);
    let stage_root = std::env::temp_dir().join(format!("xiaoyuan-update-{stamp}"));
    fs::create_dir_all(&stage_root).map_err(|e| format!("创建临时目录失败：{e}"))?;

    let safe_name = Path::new(&release.filename)
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or("xiaoyuan-update.zip");
    let out_file = stage_root.join(safe_name);

    let client = reqwest::blocking::Client::builder()
        .timeout(Duration::from_secs(180))
        .user_agent(format!("XiaoyuanDesktop/{APP_VERSION}"))
        .build()
        .map_err(|e| format!("创建下载客户端失败：{e}"))?;

    let mut req = client.get(&full_url);
    if !token.trim().is_empty() {
        req = req.header("Authorization", format!("Bearer {}", token.trim()));
    }
    let mut resp = req.send().map_err(|e| format!("下载请求失败：{e}"))?;
    if !resp.status().is_success() {
        return Err(format!("下载返回 HTTP {}", resp.status().as_u16()));
    }

    let mut fh = File::create(&out_file).map_err(|e| format!("创建临时文件失败：{e}"))?;
    let mut hasher = Sha256::new();
    let mut buf = [0u8; 65536];
    loop {
        let n = resp.read(&mut buf).map_err(|e| format!("读取下载流失败：{e}"))?;
        if n == 0 {
            break;
        }
        fh.write_all(&buf[..n]).map_err(|e| format!("写入更新包失败：{e}"))?;
        hasher.update(&buf[..n]);
    }
    fh.flush().map_err(|e| format!("刷新更新包失败：{e}"))?;

    let actual = hex::encode(hasher.finalize());
    let expected = release.sha256.trim().to_ascii_lowercase();
    if !expected.is_empty() && actual != expected {
        let _ = fs::remove_file(&out_file);
        return Err("更新包 SHA-256 校验失败，已中止安装".to_string());
    }
    Ok(out_file)
}

#[cfg(target_os = "macos")]
fn find_macos_app_bundle(executable: &Path) -> Option<PathBuf> {
    for parent in executable.ancestors() {
        if parent.extension().and_then(|e| e.to_str()) == Some("app") {
            return Some(parent.to_path_buf());
        }
    }
    None
}

#[cfg(target_os = "macos")]
fn find_first_app_in_dir(dir: &Path) -> Option<PathBuf> {
    let entries = fs::read_dir(dir).ok()?;
    for entry in entries.flatten() {
        let path = entry.path();
        if path.is_dir() {
            if path.extension().and_then(|e| e.to_str()) == Some("app") {
                return Some(path);
            }
            if let Some(found) = find_first_app_in_dir(&path) {
                return Some(found);
            }
        }
    }
    None
}

#[cfg(target_os = "macos")]
fn apply_update_and_restart(package_path: &Path) -> Result<bool, String> {
    use std::os::unix::fs::PermissionsExt;

    let stage_root = package_path
        .parent()
        .ok_or_else(|| "无效更新目录".to_string())?;
    let extract_dir = stage_root.join("extracted");
    if extract_dir.exists() {
        let _ = fs::remove_dir_all(&extract_dir);
    }
    fs::create_dir_all(&extract_dir).map_err(|e| format!("创建解压目录失败：{e}"))?;
    let pid = std::process::id();

    let exe = std::env::current_exe().map_err(|e| format!("获取当前路径失败：{e}"))?;
    let Some(current_app) = find_macos_app_bundle(&exe) else {
        return Ok(false);
    };
    let status = Command::new("ditto")
        .args(["-x", "-k"])
        .arg(package_path)
        .arg(&extract_dir)
        .status()
        .map_err(|e| format!("解压更新包失败：{e}"))?;
    if !status.success() {
        return Err("ditto 解压更新包失败".to_string());
    }
    let Some(new_app) = find_first_app_in_dir(&extract_dir) else {
        return Err("更新压缩包中未找到 .app 应用".to_string());
    };
    let app_name = current_app
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or("Xiaoyuan.app");
    let backup_app = current_app
        .parent()
        .unwrap_or_else(|| Path::new("/Applications"))
        .join(format!(".{app_name}.bak-{pid}"));
    let helper = stage_root.join("apply_update.sh");
    let script = format!(
        "#!/bin/sh\n\
         CUR=\"{}\"\n\
         NEW=\"{}\"\n\
         BAK=\"{}\"\n\
         STAGE=\"{}\"\n\
         i=0\n\
         while kill -0 {pid} 2>/dev/null && [ \"$i\" -lt 100 ]; do sleep 0.3; i=$((i+1)); done\n\
         rm -rf \"$BAK\"\n\
         if [ -e \"$CUR\" ]; then\n\
           mv \"$CUR\" \"$BAK\" || exit 1\n\
         fi\n\
         if mv \"$NEW\" \"$CUR\"; then\n\
           rm -rf \"$BAK\"\n\
           open -n \"$CUR\"\n\
           rm -rf \"$STAGE\"\n\
         else\n\
           if [ -e \"$BAK\" ] && [ ! -e \"$CUR\" ]; then\n\
             mv \"$BAK\" \"$CUR\"\n\
           fi\n\
           exit 1\n\
         fi\n",
        current_app.display(),
        new_app.display(),
        backup_app.display(),
        stage_root.display(),
    );
    fs::write(&helper, script.as_bytes()).map_err(|e| format!("写入更新脚本失败：{e}"))?;
    let _ = fs::set_permissions(&helper, fs::Permissions::from_mode(0o700));
    Command::new("/bin/sh")
        .arg(&helper)
        .spawn()
        .map_err(|e| format!("启动更新脚本失败：{e}"))?;
    Ok(true)
}

#[cfg(target_os = "windows")]
fn apply_update_and_restart(package_path: &Path) -> Result<bool, String> {
    use std::os::windows::process::CommandExt;
    use zip::ZipArchive;

    let stage_root = package_path
        .parent()
        .ok_or_else(|| "无效更新目录".to_string())?;
    let extract_dir = stage_root.join("extracted");
    if extract_dir.exists() {
        let _ = fs::remove_dir_all(&extract_dir);
    }
    fs::create_dir_all(&extract_dir).map_err(|e| format!("创建解压目录失败：{e}"))?;
    let pid = std::process::id();

    let exe = std::env::current_exe().map_err(|e| format!("获取当前路径失败：{e}"))?;
    let Some(install_dir) = exe.parent() else {
        return Ok(false);
    };
    let zip_file = File::open(package_path).map_err(|e| format!("打开更新包失败：{e}"))?;
    let mut archive =
        ZipArchive::new(zip_file).map_err(|e| format!("解析 zip 更新包失败：{e}"))?;
    for i in 0..archive.len() {
        let mut entry = archive
            .by_index(i)
            .map_err(|e| format!("读取 zip 条目失败：{e}"))?;
        let Some(enclosed) = entry.enclosed_name().map(|p| p.to_path_buf()) else {
            continue;
        };
        let out_path = extract_dir.join(enclosed);
        if entry.is_dir() {
            fs::create_dir_all(&out_path).map_err(|e| format!("创建目录失败：{e}"))?;
        } else {
            if let Some(p) = out_path.parent() {
                fs::create_dir_all(p).map_err(|e| format!("创建目录失败：{e}"))?;
            }
            let mut out_f =
                File::create(&out_path).map_err(|e| format!("解压文件失败：{e}"))?;
            std::io::copy(&mut entry, &mut out_f)
                .map_err(|e| format!("写出解压文件失败：{e}"))?;
        }
    }

    let new_exe = find_file_named(&extract_dir, "xiaoyuan.exe")
        .ok_or_else(|| "更新压缩包中未找到 Xiaoyuan.exe".to_string())?;
    let new_sidecar = find_file_named(&extract_dir, "xiaoyuan-node.exe");
    let cur_sidecar = install_dir.join("xiaoyuan-node.exe");

    let sidecar_move = if let Some(ref sc) = new_sidecar {
        format!(
            "set /a SC_TRIES=0\r\n\
             :retry_sc\r\n\
             move /Y \"{}\" \"{}\" >nul 2>&1\r\n\
             if errorlevel 1 (\r\n\
               set /a SC_TRIES+=1\r\n\
               if !SC_TRIES! LSS 10 (\r\n\
                 timeout /t 1 /nobreak >nul\r\n\
                 goto retry_sc\r\n\
               )\r\n\
             )\r\n",
            sc.display(),
            cur_sidecar.display()
        )
    } else {
        String::new()
    };

    let helper = stage_root.join("apply_update.bat");
    let script = format!(
        "@echo off\r\n\
         setlocal enabledelayedexpansion\r\n\
         set PID={pid}\r\n\
         set \"NEW_EXE={}\"\r\n\
         set \"CUR_EXE={}\"\r\n\
         set \"STAGE={}\"\r\n\
         set /a WAIT_TRIES=0\r\n\
         :wait_exit\r\n\
         tasklist /FI \"PID eq %PID%\" 2>nul | find \"%PID%\" >nul\r\n\
         if not errorlevel 1 (\r\n\
           set /a WAIT_TRIES+=1\r\n\
           if !WAIT_TRIES! LSS 40 (\r\n\
             timeout /t 1 /nobreak >nul\r\n\
             goto wait_exit\r\n\
           )\r\n\
         )\r\n\
         {sidecar_move}\
         set /a MOVE_TRIES=0\r\n\
         :retry_move\r\n\
         move /Y \"%NEW_EXE%\" \"%CUR_EXE%\" >nul 2>&1\r\n\
         if errorlevel 1 (\r\n\
           set /a MOVE_TRIES+=1\r\n\
           if !MOVE_TRIES! LSS 10 (\r\n\
             timeout /t 1 /nobreak >nul\r\n\
             goto retry_move\r\n\
           )\r\n\
         )\r\n\
         start \"\" \"%CUR_EXE%\"\r\n\
         rmdir /S /Q \"%STAGE%\" >nul 2>&1\r\n",
        new_exe.display(),
        exe.display(),
        stage_root.display(),
    );
    fs::write(&helper, script.as_bytes()).map_err(|e| format!("写入更新脚本失败：{e}"))?;
    Command::new("cmd")
        .args(["/c"])
        .arg(&helper)
        .creation_flags(0x0800_0000)
        .spawn()
        .map_err(|e| format!("启动更新脚本失败：{e}"))?;
    Ok(true)
}

#[cfg(not(any(target_os = "macos", target_os = "windows")))]
fn apply_update_and_restart(_package_path: &Path) -> Result<bool, String> {
    Ok(false)
}

#[cfg(target_os = "windows")]
fn find_file_named(dir: &Path, lower_name: &str) -> Option<PathBuf> {
    let entries = fs::read_dir(dir).ok()?;
    for entry in entries.flatten() {
        let path = entry.path();
        if path.is_file() {
            if let Some(name) = path.file_name().and_then(|n| n.to_str()) {
                if name.eq_ignore_ascii_case(lower_name) {
                    return Some(path);
                }
            }
        } else if path.is_dir() {
            if let Some(found) = find_file_named(&path, lower_name) {
                return Some(found);
            }
        }
    }
    None
}
