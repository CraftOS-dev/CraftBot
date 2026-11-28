//! The tray (menu bar on macOS): CraftBot's state and controls while the
//! window is closed. Closing the window only hides it; the agent keeps
//! working (schedules, proactive tasks) whether or not the app is open.

use crate::agent::{self, Agent, Phase, Task};
use crate::{login, shell};
use launcher_core::logger;
use std::sync::Mutex;
use tauri::menu::{CheckMenuItem, Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, Wry};
use tauri_plugin_opener::OpenerExt;

struct Items {
    status: MenuItem<Wry>,
    browser: MenuItem<Wry>,
    start: MenuItem<Wry>,
    stop: MenuItem<Wry>,
    restart: MenuItem<Wry>,
    login: CheckMenuItem<Wry>,
    /// What the items last showed, so an unchanged state is not re-sent.
    shown: Mutex<Option<(Phase, bool)>>,
}

pub fn create(app: &AppHandle) -> tauri::Result<()> {
    let status = MenuItem::with_id(app, "status", "Not running", false, None::<&str>)?;
    let open = MenuItem::with_id(app, "open", "Open CraftBot", true, None::<&str>)?;
    let browser = MenuItem::with_id(app, "browser", "Open in Browser", false, None::<&str>)?;
    let start = MenuItem::with_id(app, "start", "Start", false, None::<&str>)?;
    let stop = MenuItem::with_id(app, "stop", "Stop", false, None::<&str>)?;
    let restart = MenuItem::with_id(app, "restart", "Restart", false, None::<&str>)?;
    let login = CheckMenuItem::with_id(
        app,
        "login",
        "Open at Login",
        true,
        login::is_on(),
        None::<&str>,
    )?;
    let log = MenuItem::with_id(app, "log", "Open Log", true, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quit", "Quit", true, None::<&str>)?;
    let menu = Menu::with_items(
        app,
        &[
            &status,
            &PredefinedMenuItem::separator(app)?,
            &open,
            &browser,
            &PredefinedMenuItem::separator(app)?,
            &start,
            &stop,
            &restart,
            &PredefinedMenuItem::separator(app)?,
            &login,
            &log,
            &quit,
        ],
    )?;

    let mut builder = TrayIconBuilder::with_id("craftbot")
        .tooltip("CraftBot")
        .menu(&menu)
        // Windows: a click opens the window, the menu is on right click.
        // macOS menu bar items open their menu on click, as expected there.
        .show_menu_on_left_click(cfg!(target_os = "macos"))
        .on_menu_event(|app, event| on_menu(app, event.id().as_ref()))
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                shell::show(tray.app_handle());
            }
        });
    if let Some(icon) = app.default_window_icon() {
        builder = builder.icon(icon.clone());
    }
    builder.build(app)?;

    app.manage(Items {
        status,
        browser,
        start,
        stop,
        restart,
        login,
        shown: Mutex::new(None),
    });
    Ok(())
}

fn on_menu(app: &AppHandle, id: &str) {
    match id {
        "open" => shell::show(app),
        "browser" => {
            let url = app.state::<Agent>().ui_url();
            if let Err(e) = app.opener().open_url(&url, None::<&str>) {
                logger::log(&format!("could not open the browser: {e}"));
            }
        }
        "start" => agent::run(app, Task::Start),
        "stop" => agent::run(app, Task::Stop),
        "restart" => agent::run(app, Task::Restart),
        "login" => {
            let items = app.state::<Items>();
            // The click has already flipped the check mark.
            let on = items.login.is_checked().unwrap_or(false);
            match login::set(on) {
                Ok(()) => logger::log(&format!("open at login: {on}")),
                Err(e) => logger::log(&format!("could not change open at login: {e}")),
            }
            let _ = items.login.set_checked(login::is_on());
        }
        "log" => {
            let path = app.state::<Agent>().log_file();
            if let Err(e) = app.opener().open_path(path.to_string_lossy(), None::<&str>) {
                logger::log(&format!("could not open the log: {e}"));
            }
        }
        "quit" => {
            logger::log("quit from the tray; CraftBot itself keeps running");
            app.exit(0);
        }
        _ => {}
    }
}

/// Reflect CraftBot's state in the menu.
pub fn update(app: &AppHandle, phase: Phase, busy: bool) {
    let Some(items) = app.try_state::<Items>() else {
        return;
    };
    {
        let mut shown = items.shown.lock().unwrap_or_else(|e| e.into_inner());
        if *shown == Some((phase, busy)) {
            return;
        }
        *shown = Some((phase, busy));
    }
    let label = match phase {
        Phase::NotInstalled => "Not installed",
        Phase::Stopped => "Not running",
        Phase::Starting => "Starting…",
        Phase::Running => "Running",
    };
    let running = phase == Phase::Running;
    let up = matches!(phase, Phase::Running | Phase::Starting);
    let _ = items.status.set_text(if busy { "Working…" } else { label });
    let _ = items.browser.set_enabled(running);
    let _ = items.start.set_enabled(phase == Phase::Stopped && !busy);
    let _ = items.stop.set_enabled(up && !busy);
    let _ = items.restart.set_enabled(running && !busy);
}
