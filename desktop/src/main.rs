//! CraftBot desktop app.
//!
//! A native window and tray around the CraftBot agent. The window shows the
//! UI the running agent serves; before CraftBot is installed or while it is
//! stopped, it shows the app's own page (ui/), which installs and starts it
//! with the setup window's pipeline (launcher/core).
//!
//! Threads: Tauri's event loop owns the window and tray; a poll thread
//! watches CraftBot's state files (agent.rs); one job thread at a time runs
//! install, start, stop or restart.

#![cfg_attr(all(windows, not(debug_assertions)), windows_subsystem = "windows")]

mod agent;
mod location;
mod login;
mod permissions;
mod setup;
mod shell;
mod tray;

use agent::Agent;
use launcher_core::{logger, payload};
use location::Args;
use tauri::{Manager, RunEvent, WindowEvent};

fn main() {
    logger::log("──────────────────────────────────────────────");
    logger::log(&format!(
        "desktop app {} for CraftBot {} starting ({} {})",
        env!("CARGO_PKG_VERSION"),
        payload::VERSION,
        std::env::consts::OS,
        std::env::consts::ARCH
    ));

    let args = Args::parse(std::env::args_os().skip(1));
    let location = location::resolve(&args);
    match &location {
        Some(loc) => logger::log(&format!("driving {}", loc.dir.display())),
        None => logger::log("CraftBot is not installed"),
    }
    let hidden = args.hidden;

    let app = tauri::Builder::default()
        // First: a second launch hands its arguments over and exits.
        .plugin(tauri_plugin_single_instance::init(|app, argv, _cwd| {
            let args = Args::parse(argv.into_iter().skip(1).map(Into::into));
            if let Some(loc) = args.location() {
                location::remember(&loc);
                app.state::<Agent>().set_location(loc);
            }
            if !args.hidden {
                shell::show(app);
            }
        }))
        .plugin(
            tauri_plugin_window_state::Builder::default()
                .with_state_flags(
                    tauri_plugin_window_state::StateFlags::all()
                        - tauri_plugin_window_state::StateFlags::VISIBLE,
                )
                .build(),
        )
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_dialog::init())
        .manage(Agent::new(location, hidden))
        .invoke_handler(tauri::generate_handler![
            setup::state,
            setup::primary,
            setup::choose_location,
            setup::open_log,
        ])
        .setup(move |app| {
            shell::create(app.handle(), hidden)?;
            login::refresh();
            if let Err(e) = tray::create(app.handle()) {
                // No tray (a desktop without one): closing the window
                // must then quit, or the app would be unreachable.
                logger::log(&format!("no tray: {e}"));
                app.manage(NoTray);
            }
            agent::spawn(app.handle().clone());
            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                if window.app_handle().try_state::<NoTray>().is_none() {
                    // Hide, don't quit: the tray brings it back.
                    api.prevent_close();
                    let _ = window.hide();
                }
            }
        })
        .build(tauri::generate_context!())
        .unwrap_or_else(|e| {
            logger::log(&format!("could not start: {e}"));
            eprintln!("CraftBot could not start: {e}");
            std::process::exit(1);
        });

    app.run(|app, event| match event {
        #[cfg(target_os = "macos")]
        RunEvent::Reopen { .. } => shell::show(app),
        RunEvent::Exit => logger::log("desktop app closed"),
        _ => {
            let _ = app;
        }
    });
}

/// Marker: the tray could not be created.
struct NoTray;
