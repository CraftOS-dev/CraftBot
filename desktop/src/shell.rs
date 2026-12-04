//! The main window: the app's own page (install, start, errors) or the UI
//! the running CraftBot serves.
//!
//! The UI is loaded from CraftBot itself, not bundled here, so it is always
//! the version the agent runs, and the backend's origin checks (ws_auth.py)
//! see the loopback origin they already allow. Agent Apps stay what they are
//! in a browser: cross-origin frames on their own loopback ports.
//!
//! What a browser would do and a bare webview does not is added here:
//! links to the web open in the default browser, downloads land in the
//! Downloads folder, files dropped on the window reach the page, and an
//! Agent App asking for the microphone or camera gets a prompt.

use crate::agent::Agent;
use launcher_core::logger;
use std::collections::HashSet;
use std::sync::Mutex;
use tauri::ipc::CapabilityBuilder;
use tauri::webview::{DownloadEvent, NewWindowResponse, PageLoadEvent};
use tauri::{AppHandle, Manager, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder, Window};
use tauri_plugin_notification::NotificationExt;
use tauri_plugin_opener::OpenerExt;

pub const MAIN: &str = "main";

/// The app's own page, as the webview addresses it.
fn page_url() -> Url {
    let raw = if cfg!(windows) {
        "http://tauri.localhost/index.html"
    } else {
        "tauri://localhost/index.html"
    };
    Url::parse(raw).expect("valid page URL")
}

/// Origins already granted the notification capability.
static GRANTED: Mutex<Option<HashSet<String>>> = Mutex::new(None);

pub fn create(app: &AppHandle, hidden: bool) -> tauri::Result<WebviewWindow> {
    let for_navigation = app.clone();
    let for_new_window = app.clone();
    let for_downloads = app.clone();
    let window = WebviewWindowBuilder::new(app, MAIN, WebviewUrl::App("index.html".into()))
        .title("CraftBot")
        .inner_size(1280.0, 820.0)
        .min_inner_size(880.0, 600.0)
        .center()
        .visible(!hidden)
        .background_color(tauri::window::Color(0x19, 0x19, 0x19, 0xff))
        // Otherwise the webview swallows dropped files, and the chat's own
        // drop zone (attachments) never sees them.
        .disable_drag_drop_handler()
        .on_navigation(move |url| {
            if url.scheme() == "mailto" {
                open_outside(&for_navigation, url);
            }
            allow_navigation(url)
        })
        .on_new_window(move |url, _features| {
            open_outside(&for_new_window, &url);
            NewWindowResponse::Deny
        })
        .on_page_load(|window, payload| {
            #[cfg(debug_assertions)]
            if payload.event() == PageLoadEvent::Finished {
                debug_eval(&window);
            }
            if payload.event() == PageLoadEvent::Started && leaves_craftbot(payload.url()) {
                // A link that took the whole window to another site: show
                // it in the browser and bring CraftBot back.
                let app = window.app_handle();
                open_outside(app, payload.url());
                let url = app.state::<Agent>().ui_url();
                if let Ok(url) = Url::parse(&url) {
                    let _ = window.navigate(url);
                }
            }
        })
        .on_download(move |_webview, event| downloaded(&for_downloads, event))
        .on_permission_request(crate::permissions::decide)
        .build()?;
    #[cfg(target_os = "linux")]
    crate::permissions::enable_media(&window);
    #[cfg(all(debug_assertions, target_os = "linux"))]
    crate::permissions::snapshots(window.clone());
    Ok(window)
}

/// Bring the window to the front.
pub fn show(app: &AppHandle) {
    app.state::<Agent>().window_shown();
    #[cfg(target_os = "macos")]
    full_screen::cancel_hide();
    if let Some(w) = app.get_webview_window(MAIN) {
        let _ = w.unminimize();
        let _ = w.show();
        let _ = w.set_focus();
    }
}

/// Put the window away; the tray brings it back.
pub fn hide(window: &Window) {
    #[cfg(target_os = "macos")]
    if window.is_fullscreen().unwrap_or(false) {
        full_screen::leave_then_hide(window);
        return;
    }
    let _ = window.hide();
}

/// A full-screen window has a Space of its own, and macOS does not remove
/// the Space when the window is hidden: the screen just goes black. So the
/// window leaves full screen first and is hidden once AppKit says it has
/// (the animation takes about a second). Showing it again in that time
/// keeps it on screen.
#[cfg(target_os = "macos")]
mod full_screen {
    use block2::RcBlock;
    use launcher_core::logger;
    use objc2::rc::Retained;
    use objc2::runtime::{AnyObject, NSObjectProtocol, ProtocolObject};
    use objc2_app_kit::NSWindowDidExitFullScreenNotification;
    use objc2_foundation::{NSNotification, NSNotificationCenter};
    use std::cell::RefCell;
    use std::ptr::NonNull;
    use std::rc::Rc;
    use std::sync::atomic::{AtomicBool, Ordering};
    use tauri::Window;

    /// A close is waiting for the window to leave full screen.
    static PENDING: AtomicBool = AtomicBool::new(false);

    pub fn cancel_hide() {
        PENDING.store(false, Ordering::SeqCst);
    }

    pub fn leave_then_hide(window: &Window) {
        if PENDING.swap(true, Ordering::SeqCst) {
            return; // Already leaving: a second click changes nothing.
        }
        let observer = match hide_on_exit(window) {
            Ok(observer) => observer,
            Err(e) => {
                logger::log(&format!("could not watch full screen: {e}"));
                PENDING.store(false, Ordering::SeqCst);
                let _ = window.set_fullscreen(false);
                return;
            }
        };
        if let Err(e) = window.set_fullscreen(false) {
            logger::log(&format!("could not leave full screen: {e}"));
            PENDING.store(false, Ordering::SeqCst);
            remove(&observer);
            let _ = window.hide();
        }
    }

    type Observer = Rc<RefCell<Option<Retained<ProtocolObject<dyn NSObjectProtocol>>>>>;

    /// Hide the window when it next leaves full screen, once.
    fn hide_on_exit(window: &Window) -> tauri::Result<Observer> {
        let ns_window = window.ns_window()? as *const AnyObject;
        let observer: Observer = Rc::default();
        let block = {
            let observer = observer.clone();
            let window = window.clone();
            RcBlock::new(move |_: NonNull<NSNotification>| {
                remove(&observer);
                if PENDING.swap(false, Ordering::SeqCst) {
                    let _ = window.hide();
                }
            })
        };
        // SAFETY: `ns_window` is this window's live NSWindow. With no queue
        // the block runs on the thread that posts the notification, and
        // AppKit posts window notifications on the main thread, the one
        // Tauri runs this event handler on.
        let token = unsafe {
            NSNotificationCenter::defaultCenter().addObserverForName_object_queue_usingBlock(
                Some(NSWindowDidExitFullScreenNotification),
                Some(&*ns_window),
                None,
                &block,
            )
        };
        *observer.borrow_mut() = Some(token);
        Ok(observer)
    }

    fn remove(observer: &Observer) {
        if let Some(token) = observer.borrow_mut().take() {
            let token: &AnyObject = token.as_ref();
            // SAFETY: `token` is what addObserverForName returned.
            unsafe { NSNotificationCenter::defaultCenter().removeObserver(token) };
        }
    }
}

/// Show CraftBot's UI.
pub fn show_ui(app: &AppHandle, url: &str) {
    let Ok(parsed) = Url::parse(url) else {
        logger::log(&format!("ui.json holds an unusable URL: {url}"));
        return;
    };
    grant_notifications(app, &parsed);
    if let Some(w) = app.get_webview_window(MAIN) {
        logger::log(&format!("showing the UI at {url}"));
        let _ = w.navigate(parsed);
    }
}

/// Show the app's own page.
pub fn show_page(app: &AppHandle) {
    if let Some(w) = app.get_webview_window(MAIN) {
        logger::log("showing the app page");
        let _ = w.navigate(page_url());
    }
}

/// The UI may raise notifications (the notification plugin makes the
/// standard Notification API native) and nothing else: no other command and
/// no other origin, Agent Apps included, can reach the app.
fn grant_notifications(app: &AppHandle, url: &Url) {
    let origin = url.origin().ascii_serialization();
    let mut granted = GRANTED.lock().unwrap_or_else(|e| e.into_inner());
    let set = granted.get_or_insert_with(HashSet::new);
    if set.contains(&origin) {
        return;
    }
    let id = format!("craftbot-ui-{}", set.len());
    let capability = CapabilityBuilder::new(id)
        .remote(format!("{origin}/*"))
        .window(MAIN)
        .permission("notification:default");
    match app.add_capability(capability) {
        Ok(()) => {
            set.insert(origin);
        }
        Err(e) => logger::log(&format!("could not allow notifications for {origin}: {e}")),
    }
}

/// Every navigation, in any frame. WebKitGTK asks for frames too, so web
/// pages are allowed here (an Agent App may frame one); a page that takes
/// over the whole window is caught in `on_page_load` instead.
fn allow_navigation(url: &Url) -> bool {
    matches!(
        url.scheme(),
        "http" | "https" | "tauri" | "about" | "blob" | "data"
    )
}

/// Loopback addresses are CraftBot (the UI, Agent Apps) and the app's own
/// page; anything else is the web.
fn is_craftbot(url: &Url) -> bool {
    match url.scheme() {
        "tauri" | "about" | "blob" | "data" => true,
        "http" | "https" => matches!(
            url.host_str(),
            Some("localhost" | "127.0.0.1" | "[::1]" | "::1" | "tauri.localhost")
        ),
        _ => false,
    }
}

fn leaves_craftbot(url: &Url) -> bool {
    !is_craftbot(url)
}

/// Web pages, mail links and the like go to the program the system picks.
fn open_outside(app: &AppHandle, url: &Url) {
    let allowed = matches!(url.scheme(), "http" | "https" | "mailto");
    if !allowed {
        logger::log(&format!("not opening {} outside the app", url.scheme()));
        return;
    }
    logger::log(&format!("opening {} outside the app", short(url.as_str())));
    if let Err(e) = app.opener().open_url(url.as_str(), None::<&str>) {
        logger::log(&format!("could not open {url}: {e}"));
    }
}

/// Debug builds only: run the script in CRAFTBOT_DESKTOP_EVAL_FILE on every
/// page the window finishes loading. How the app is exercised end to end
/// without a person at the screen.
#[cfg(debug_assertions)]
fn debug_eval(window: &WebviewWindow) {
    let Some(path) = std::env::var_os("CRAFTBOT_DESKTOP_EVAL_FILE") else {
        return;
    };
    match std::fs::read_to_string(&path) {
        Ok(js) => {
            let _ = window.eval(js);
        }
        Err(e) => logger::log(&format!("eval file: {e}")),
    }
}

/// Downloads go to the Downloads folder under the name the page gave
/// (numbered rather than overwriting), as in a browser.
fn downloaded(app: &AppHandle, event: DownloadEvent<'_>) -> bool {
    match event {
        DownloadEvent::Requested { url, destination } => {
            logger::log(&format!(
                "download {} -> {}",
                short(url.as_str()),
                destination.display()
            ));
            true
        }
        DownloadEvent::Finished { path, success, .. } => {
            if success {
                if let Some(name) = path.as_ref().and_then(|p| p.file_name()) {
                    let _ = app
                        .notification()
                        .builder()
                        .title("Downloaded")
                        .body(name.to_string_lossy())
                        .show();
                }
            } else {
                logger::log("a download failed");
            }
            true
        }
        _ => true,
    }
}

/// A URL for the log: a blob or data URL can be long and say nothing.
fn short(url: &str) -> String {
    url.chars().take(120).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn u(s: &str) -> Url {
        Url::parse(s).unwrap()
    }

    #[test]
    fn loopback_is_craftbot_and_the_web_is_not() {
        assert!(is_craftbot(&u("http://localhost:7925/session/1")));
        assert!(is_craftbot(&u("http://127.0.0.1:7931/")));
        assert!(is_craftbot(&u("http://[::1]:7925/")));
        assert!(is_craftbot(&u("tauri://localhost/index.html")));
        assert!(is_craftbot(&u("http://tauri.localhost/index.html")));
        assert!(is_craftbot(&u("about:blank")));
        assert!(!is_craftbot(&u("https://github.com/CraftOS-dev/CraftBot")));
        assert!(!is_craftbot(&u("http://localhost.example.com/")));
    }

    #[test]
    fn local_files_and_odd_schemes_are_not_navigated_to() {
        assert!(allow_navigation(&u("https://example.com/")));
        assert!(allow_navigation(&u("http://localhost:7925/")));
        assert!(!allow_navigation(&u("file:///etc/passwd")));
        assert!(!allow_navigation(&u("mailto:someone@example.com")));
    }
}
