//! Commands for the app's own page (ui/index.html). Only that page can call
//! them: Tauri refuses commands from a remote origin, and CraftBot's UI is
//! one, without a capability that names them.

use crate::agent::{self, Agent, Phase, Task, View};
use crate::shell;
use launcher_core::logger;
use std::path::PathBuf;
use tauri::{AppHandle, Manager, State};
use tauri_plugin_dialog::DialogExt;
use tauri_plugin_opener::OpenerExt;

#[tauri::command]
pub fn state(agent: State<'_, Agent>) -> View {
    agent.view()
}

/// The page's main button: install, finish a failed setup, or start.
#[tauri::command]
pub fn primary(app: AppHandle) {
    let view = app.state::<Agent>().view();
    match view.phase {
        Phase::NotInstalled if view.setup_failed => agent::run(&app, Task::Repair),
        Phase::NotInstalled => agent::run(&app, Task::Install),
        Phase::Stopped => agent::run(&app, Task::Start),
        Phase::Running => {
            let url = app.state::<Agent>().open_ui();
            shell::show_ui(&app, &url)
        }
        Phase::Starting => {}
    }
}

#[tauri::command]
pub fn choose_location(app: AppHandle) {
    let start_in = PathBuf::from(app.state::<Agent>().view().install_dir);
    let start_in = start_in.parent().map(PathBuf::from).unwrap_or(start_in);
    let handle = app.clone();
    app.dialog()
        .file()
        .set_title("Choose where to install CraftBot")
        .set_directory(start_in)
        .pick_folder(move |picked| {
            let Some(picked) = picked.and_then(|p| p.into_path().ok()) else {
                return;
            };
            handle.state::<Agent>().set_target(install_dir_in(picked));
        });
}

#[tauri::command]
pub fn open_log(app: AppHandle) {
    let path = app.state::<Agent>().log_file();
    if let Err(e) = app.opener().open_path(path.to_string_lossy(), None::<&str>) {
        logger::log(&format!("could not open the log: {e}"));
    }
}

/// A picked parent folder gets a CraftBot folder of its own, so an install
/// never scatters itself through, say, Documents.
fn install_dir_in(picked: PathBuf) -> PathBuf {
    let named = picked
        .file_name()
        .and_then(|n| n.to_str())
        .map(|n| n.eq_ignore_ascii_case("craftbot"))
        .unwrap_or(false);
    if named {
        picked
    } else {
        picked.join("CraftBot")
    }
}

#[cfg(test)]
mod tests {
    use super::install_dir_in;
    use std::path::PathBuf;

    #[test]
    fn a_parent_folder_gets_its_own_craftbot_folder() {
        assert_eq!(
            install_dir_in(PathBuf::from("/home/a/Documents")),
            PathBuf::from("/home/a/Documents/CraftBot")
        );
        assert_eq!(
            install_dir_in(PathBuf::from("/opt/craftbot")),
            PathBuf::from("/opt/craftbot")
        );
    }
}
