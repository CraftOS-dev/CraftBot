//! Open at Login: the app starts at sign-in, in the tray (`--hidden`).
//!
//! The entry is the app's own, named apart from the one CraftBot writes to
//! start the agent at login (craftbot.py: "CraftBot" in the Windows Run key,
//! com.craftbot.agent on macOS, craftbot.service on Linux), so turning one
//! off never touches the other.

use auto_launch::{AutoLaunch, AutoLaunchBuilder};

/// The Windows Run value and Linux autostart file; the macOS LaunchAgent
/// label. Uninstalling removes the Windows one: Tauri's uninstaller (it is
/// the product name there, tauri.windows.conf.json) and
/// packaging/windows/hooks.nsh.
#[cfg(not(target_os = "macos"))]
const NAME: &str = "CraftBot Desktop";
#[cfg(target_os = "macos")]
const NAME: &str = "dev.craftos.craftbot";

fn entry() -> Result<AutoLaunch, String> {
    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    // An AppImage runs from a temporary mount: start the file itself.
    #[cfg(target_os = "linux")]
    let exe = std::env::var_os("APPIMAGE")
        .map(std::path::PathBuf::from)
        .unwrap_or(exe);
    let mut builder = AutoLaunchBuilder::new();
    builder
        .set_app_name(NAME)
        .set_app_path(&command_path(&exe.to_string_lossy()))
        .set_args(&["--hidden"]);
    // Never the machine-wide key, even when the app runs elevated.
    #[cfg(windows)]
    builder.set_windows_enable_mode(auto_launch::WindowsEnableMode::CurrentUser);
    builder.build().map_err(|e| e.to_string())
}

/// The Run value and the autostart file's Exec line are split on spaces
/// ("C:\Users\Ada Lovelace\..."); a LaunchAgent takes the path as one
/// argument already.
fn command_path(path: &str) -> String {
    if cfg!(target_os = "macos") {
        path.to_string()
    } else {
        format!("\"{path}\"")
    }
}

pub fn is_on() -> bool {
    entry()
        .and_then(|e| e.is_enabled().map_err(|e| e.to_string()))
        .unwrap_or(false)
}

pub fn set(on: bool) -> Result<(), String> {
    let entry = entry()?;
    if on { entry.enable() } else { entry.disable() }.map_err(|e| e.to_string())
}

/// An app that moved (an update, another AppImage) points its entry at
/// where it runs now. Release builds only: a development build must not
/// take over the installed app's entry.
pub fn refresh() {
    if cfg!(not(debug_assertions)) && is_on() {
        let _ = set(true);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn paths_with_spaces_stay_one_argument() {
        let path = "/home/Ada Lovelace/CraftBot.AppImage";
        if cfg!(target_os = "macos") {
            assert_eq!(command_path(path), path);
        } else {
            assert_eq!(command_path(path), format!("\"{path}\""));
        }
    }
}
