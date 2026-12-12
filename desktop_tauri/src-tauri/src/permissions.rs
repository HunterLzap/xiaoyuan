use serde::Serialize;

#[derive(Debug, Clone, Serialize)]
pub struct PermissionStatus {
    pub platform: String,
    pub accessibility: bool,
    pub screen_recording: bool,
}

#[cfg(target_os = "macos")]
#[link(name = "ApplicationServices", kind = "framework")]
extern "C" {
    fn AXIsProcessTrusted() -> bool;
}

#[cfg(target_os = "macos")]
#[link(name = "CoreGraphics", kind = "framework")]
extern "C" {
    fn CGPreflightScreenCaptureAccess() -> bool;
}

pub fn check_system_permissions() -> PermissionStatus {
    #[cfg(target_os = "macos")]
    {
        let accessibility = unsafe { AXIsProcessTrusted() };
        let screen_recording = unsafe { CGPreflightScreenCaptureAccess() };
        PermissionStatus {
            platform: "macos".to_string(),
            accessibility,
            screen_recording,
        }
    }
    #[cfg(target_os = "windows")]
    {
        PermissionStatus {
            platform: "windows".to_string(),
            accessibility: true,
            screen_recording: true,
        }
    }
    #[cfg(not(any(target_os = "macos", target_os = "windows")))]
    {
        PermissionStatus {
            platform: std::env::consts::OS.to_string(),
            accessibility: false,
            screen_recording: false,
        }
    }
}

pub fn open_permission_settings(kind: &str) -> bool {
    #[cfg(target_os = "macos")]
    {
        let target = match kind {
            "accessibility" => {
                "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
            }
            "screen_recording" => {
                "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"
            }
            "microphone" => {
                "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone"
            }
            _ => return false,
        };
        std::process::Command::new("open")
            .arg(target)
            .spawn()
            .is_ok()
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = kind;
        false
    }
}
