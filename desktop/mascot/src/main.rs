//! The CraftBot mascot on the desktop.
//!
//! One see-through window that stays above the others, shows the page
//! CraftBot serves for it (`/desktop.html`) and lets clicks beside the
//! mascot through. CraftBot starts this program when the user turns the
//! mascot on and it ends when they turn it off, or when CraftBot is gone.
//! It has no window list entry, no tray icon and no settings of its own:
//! the page has all of that from CraftBot.
//!
//! Only one runs: a second start hands over its CraftBot and exits. When it
//! was another build (CraftBot was updated), that one takes over.

#![cfg_attr(all(windows, not(debug_assertions)), windows_subsystem = "windows")]

mod motion;
mod place;
mod snip;
mod system;
mod window;

use launcher_core::{logger, state};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant, SystemTime};
use tauri::{AppHandle, Manager, Url};

/// CraftBot restarts (an update, a setting) in less than this.
const GONE_AFTER: Duration = Duration::from_secs(30);

/// Which CraftBot the mascot belongs to.
#[derive(Debug, Clone, PartialEq)]
pub struct Host {
    pub url: Url,
    pub state_root: PathBuf,
}

impl Host {
    fn parse(args: impl Iterator<Item = String>) -> Option<Self> {
        let (mut url, mut state_root) = (None, None);
        for arg in args {
            if let Some(v) = arg.strip_prefix("--url=") {
                url = Url::parse(v).ok().filter(is_loopback);
            } else if let Some(v) = arg.strip_prefix("--state-root=") {
                state_root = Some(PathBuf::from(v));
            }
        }
        Some(Self {
            url: url?,
            state_root: state_root?,
        })
    }

    fn page(&self) -> Url {
        let mut url = self.url.clone();
        url.set_path("/desktop.html");
        url
    }

    fn runs(&self) -> bool {
        state::read_pid(&self.state_root.join("craftbot.pid")).is_some_and(state::pid_alive)
    }
}

/// The page may move the window and take the keyboard, so it must be
/// CraftBot's own.
fn is_loopback(url: &Url) -> bool {
    url.scheme() == "http" && matches!(url.host_str(), Some("localhost" | "127.0.0.1" | "[::1]"))
}

/// A build of this program: its file, and when that was written.
#[derive(Debug, Clone, PartialEq)]
struct Build(PathBuf, Option<SystemTime>);

impl Build {
    fn of(path: &Path) -> Self {
        Self(
            path.canonicalize().unwrap_or_else(|_| path.into()),
            path.metadata().and_then(|m| m.modified()).ok(),
        )
    }
}

/// Start that program in place of this one, which its page may not fit.
fn give_way(app: AppHandle, argv: Vec<String>, host: Host) {
    std::thread::spawn(move || {
        // The start that told of it has the lock open until it ends, and the
        // lock cannot be freed while its own message is handled.
        std::thread::sleep(Duration::from_millis(700));
        let this = app.clone();
        let _ = app.run_on_main_thread(move || {
            tauri_plugin_single_instance::destroy(&this);
            match std::process::Command::new(&argv[0])
                .args(&argv[1..])
                .spawn()
            {
                Ok(_) => {
                    logger::log("mascot: another build takes over");
                    this.exit(0);
                }
                Err(e) => {
                    logger::log(&format!("mascot: another build did not start: {e}"));
                    window::show(&this, host);
                }
            }
        });
    });
}

fn main() {
    let own = Build::of(&std::env::current_exe().unwrap_or_default());
    let Some(host) = Host::parse(std::env::args().skip(1)) else {
        eprintln!("usage: craftbot-mascot --url=http://localhost:PORT --state-root=DIR");
        std::process::exit(2);
    };
    logger::log(&format!("mascot: starting for {}", host.url));

    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(
            move |app, argv, _cwd| {
                let Some(host) = Host::parse(argv.iter().skip(1).cloned()) else {
                    return;
                };
                if Build::of(Path::new(&argv[0])) != own {
                    give_way(app.clone(), argv, host);
                } else {
                    logger::log(&format!("mascot: now for {}", host.url));
                    window::show(app, host);
                }
            },
        ))
        .plugin(window::shortcut_plugin())
        .plugin(tauri_plugin_opener::init())
        .manage(window::Mascot::new(host.clone()))
        .invoke_handler(tauri::generate_handler![
            window::loaded,
            window::ready,
            window::shapes,
            window::grab,
            window::release,
            window::keyboard,
            window::options,
            window::idle,
            window::snip,
            window::leave,
        ])
        .setup(move |app| {
            // No icon in the Dock, and no menu bar of its own.
            #[cfg(target_os = "macos")]
            app.set_activation_policy(tauri::ActivationPolicy::Accessory);
            window::create(app.handle())?;
            window::show(app.handle(), host);
            window::watch(app.handle().clone());
            watch_craftbot(app.handle().clone());
            Ok(())
        })
        .build(tauri::generate_context!())
        .unwrap_or_else(|e| {
            logger::log(&format!("mascot: could not start: {e}"));
            eprintln!("craftbot-mascot: {e}");
            std::process::exit(1);
        });
    app.run(|_, event| {
        if let tauri::RunEvent::Exit = event {
            logger::log("mascot: closed");
        }
    });
}

/// End with CraftBot, however it ended.
fn watch_craftbot(app: AppHandle) {
    std::thread::spawn(move || {
        let mut seen = Instant::now();
        loop {
            std::thread::sleep(Duration::from_secs(2));
            if app.state::<window::Mascot>().host().runs() {
                seen = Instant::now();
            } else if seen.elapsed() > GONE_AFTER {
                logger::log("mascot: CraftBot is gone");
                app.exit(0);
                return;
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    fn host(args: &[&str]) -> Option<Host> {
        Host::parse(args.iter().map(|a| a.to_string()))
    }

    #[test]
    fn it_needs_both_a_craftbot_url_and_its_state_root() {
        let ok = host(&["--url=http://localhost:7925", "--state-root=/tmp/x"]).unwrap();
        assert_eq!(ok.page().as_str(), "http://localhost:7925/desktop.html");
        assert!(host(&["--url=http://localhost:7925"]).is_none());
        assert!(host(&["--state-root=/tmp/x"]).is_none());
    }

    #[test]
    fn a_program_written_again_or_elsewhere_is_another_build() {
        let dir = tempfile::tempdir().unwrap();
        let (a, b) = (dir.path().join("a"), dir.path().join("b"));
        std::fs::write(&a, "1").unwrap();
        std::fs::copy(&a, &b).unwrap();
        let own = Build::of(&a);
        assert_eq!(Build::of(&a), own);
        assert_ne!(Build::of(&b), own);
        let file = std::fs::File::options().write(true).open(&a).unwrap();
        file.set_modified(SystemTime::now() + Duration::from_secs(60))
            .unwrap();
        assert_ne!(Build::of(&a), own);
    }

    #[test]
    fn a_page_from_elsewhere_is_never_shown() {
        for url in [
            "https://example.com",
            "http://192.168.1.5:7925",
            "file:///etc/passwd",
        ] {
            assert!(host(&[&format!("--url={url}"), "--state-root=/tmp/x"]).is_none());
        }
    }
}
