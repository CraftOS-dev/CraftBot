//! The one window: where it is, when it takes clicks and the keyboard, and
//! what the page may ask of it.
//!
//! The window is always the same size, with the mascot's feet at one point
//! in it, so nothing jumps when a bubble or the menu opens. Everything that
//! is not drawn lets clicks through: the page says which parts it draws, and
//! a thread compares them with the cursor.

use crate::motion::Hand;
use crate::place::{Area, Place};
use crate::{snip as screen, system, Host};
use base64::Engine;
use launcher_core::logger;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::HashSet;
use std::path::PathBuf;
use std::sync::{Mutex, MutexGuard};
use std::time::{Duration, Instant};
use tauri::ipc::CapabilityBuilder;
use tauri::plugin::TauriPlugin;
use tauri::webview::NewWindowResponse;
use tauri::{
    AppHandle, LogicalSize, Manager, Monitor, PhysicalPosition, Url, WebviewUrl, WebviewWindow,
    WebviewWindowBuilder, Wry,
};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, ShortcutState};
use tauri_plugin_opener::OpenerExt;

const LABEL: &str = "mascot";
/// Room for the largest bubble above or below the mascot and for the menu.
const SIZE: (f64, f64) = (960.0, 1200.0);
/// The point between the mascot's feet, in the window.
const FEET: (f64, f64) = (480.0, 640.0);

const COMMANDS: [&str; 10] = [
    "loaded", "ready", "shapes", "grab", "release", "keyboard", "options", "idle", "snip", "leave",
];

/// A part of the window that is drawn, in the page's pixels.
#[derive(Debug, Clone, Copy, PartialEq, Deserialize)]
pub struct Shape {
    x: f64,
    y: f64,
    width: f64,
    height: f64,
}

impl Shape {
    fn contains(&self, x: f64, y: f64) -> bool {
        x >= self.x && x < self.x + self.width && y >= self.y && y < self.y + self.height
    }
}

/// Where the mascot stands, for the page: the free part of the screen
/// around its feet, in the page's pixels.
#[derive(Debug, Clone, Copy, PartialEq, Serialize)]
pub struct Stand {
    left: f64,
    top: f64,
    right: f64,
    bottom: f64,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Options {
    /// The mascot's size in the page's pixels.
    size: f64,
    hide_in_full_screen: bool,
    /// Not in screen recordings and shared screens.
    private: bool,
    /// Opens the box to ask, from any program; empty: none.
    shortcut: String,
}

struct Inner {
    host: Host,
    place: Place,
    size: f64,
    hide_in_full_screen: bool,
    shortcut: String,
    shapes: Vec<Shape>,
    /// The window's top left corner on the screen, and pixels per page pixel.
    origin: (f64, f64),
    scale: f64,
    /// The hand that drags it.
    hand: Option<Hand>,
    keyboard: bool,
    /// The window the user worked in last.
    worked_in: Option<system::Focus>,
    /// The user marks a part of the screen.
    snipping: bool,
    /// The page runs, and may still wait for CraftBot's first answer.
    loaded: bool,
    /// It has that answer; until then nothing is shown.
    ready: bool,
    asked: Instant,
    away: bool,
    /// The origins that may already use this window.
    granted: HashSet<String>,
}

pub struct Mascot(Mutex<Inner>);

impl Mascot {
    pub fn new(host: Host) -> Self {
        let place = Place::load(&place_file(&host));
        Self(Mutex::new(Inner {
            host,
            place,
            size: 96.0,
            hide_in_full_screen: true,
            shortcut: String::new(),
            shapes: Vec::new(),
            origin: (0.0, 0.0),
            scale: 1.0,
            hand: None,
            keyboard: false,
            worked_in: None,
            snipping: false,
            loaded: false,
            ready: false,
            asked: Instant::now(),
            away: false,
            granted: HashSet::new(),
        }))
    }

    fn lock(&self) -> MutexGuard<'_, Inner> {
        self.0.lock().unwrap_or_else(|e| e.into_inner())
    }

    pub fn host(&self) -> Host {
        self.lock().host.clone()
    }
}

fn place_file(host: &Host) -> PathBuf {
    host.state_root.join("mascot.json")
}

fn window(app: &AppHandle) -> Option<WebviewWindow> {
    app.get_webview_window(LABEL)
}

/// Tell the page something.
fn tell(window: &WebviewWindow, message: Value) {
    let _ = window.eval(format!("window.craftbotDesktop?.({message})"));
}

pub fn create(app: &AppHandle) -> tauri::Result<()> {
    let (for_navigation, for_new_window) = (app.clone(), app.clone());
    let window = WebviewWindowBuilder::new(app, LABEL, WebviewUrl::App("index.html".into()))
        .title("CraftBot")
        .inner_size(SIZE.0, SIZE.1)
        .transparent(true)
        .decorations(false)
        .shadow(false)
        .resizable(false)
        .maximizable(false)
        .minimizable(false)
        .always_on_top(true)
        .skip_taskbar(true)
        .visible_on_all_workspaces(true)
        .focusable(false)
        .focused(false)
        .visible(false)
        .accept_first_mouse(true)
        // The page takes files dropped on the mascot.
        .disable_drag_drop_handler()
        .on_navigation(move |url| {
            let ours = url.scheme() == "tauri"
                || url.host_str() == Some("tauri.localhost")
                || url.origin() == for_navigation.state::<Mascot>().host().url.origin()
                || url.scheme() == "about";
            if !ours {
                open_outside(&for_navigation, url);
            }
            ours
        })
        .on_new_window(move |url, _| {
            open_outside(&for_new_window, &url);
            NewWindowResponse::Deny
        })
        .build()?;
    system::prepare(&window);
    Ok(())
}

/// Show this CraftBot's mascot (again: after a restart its page may be new).
pub fn show(app: &AppHandle, host: Host) {
    let page = host.page();
    grant(app, &host.url);
    {
        let state = app.state::<Mascot>();
        let mut m = state.lock();
        if m.host.state_root != host.state_root {
            m.place = Place::load(&place_file(&host));
        }
        m.host = host;
        m.loaded = false;
        m.ready = false;
        m.asked = Instant::now();
        m.shapes.clear();
        m.hand = None;
    }
    if let Some(w) = window(app) {
        if let Err(e) = w.navigate(page) {
            logger::log(&format!("mascot: could not open the page: {e}"));
        }
    }
}

/// CraftBot's page may use this window, and no other page may.
fn grant(app: &AppHandle, url: &Url) {
    let origin = url.origin().ascii_serialization();
    if !app.state::<Mascot>().lock().granted.insert(origin.clone()) {
        return;
    }
    let id = format!("mascot-{}", url.port().unwrap_or(80));
    let mut capability = CapabilityBuilder::new(id)
        .remote(format!("{origin}/*"))
        .local(false)
        .window(LABEL);
    for command in COMMANDS {
        capability = capability.permission(format!("allow-{command}"));
    }
    if let Err(e) = app.add_capability(capability) {
        logger::log(&format!("mascot: could not allow {origin}: {e}"));
    }
}

fn open_outside(app: &AppHandle, url: &Url) {
    if matches!(url.scheme(), "http" | "https" | "mailto") {
        let _ = app.opener().open_url(url.as_str(), None::<&str>);
    }
}

// ── Where it stands ─────────────────────────────────────────────────

fn area(monitor: &Monitor) -> Area {
    let a = monitor.work_area();
    Area {
        left: a.position.x as f64,
        top: a.position.y as f64,
        width: a.size.width as f64,
        height: a.size.height as f64,
    }
}

/// Put the window where the mascot's place is on the screens of now.
fn stand(app: &AppHandle) -> Option<Stand> {
    let window = window(app)?;
    let monitors = window.available_monitors().ok()?;
    let main = window.primary_monitor().ok().flatten();
    let state = app.state::<Mascot>();
    let mut m = state.lock();
    let monitor = monitors
        .iter()
        .find(|s| s.name().is_some() && s.name() == m.place.screen.as_ref())
        .or(main.as_ref())
        .or(monitors.first())?;
    let (area, scale) = (area(monitor), monitor.scale_factor());
    let (x, y) = m.place.point(area, m.size * scale);
    let origin = (x - FEET.0 * scale, y - FEET.1 * scale);
    let stand = Stand {
        left: (area.left - x) / scale,
        top: (area.top - y) / scale,
        right: (area.right() - x) / scale,
        bottom: (area.bottom() - y) / scale,
    };
    let rescaled = m.scale != scale;
    m.origin = origin;
    m.scale = scale;
    drop(m);
    let _ = window.set_position(PhysicalPosition::new(origin.0.round(), origin.1.round()));
    if rescaled {
        // Moving to a screen with another scale resizes the window, from the
        // size it had: set it, then the position again.
        let _ = window.set_size(LogicalSize::new(SIZE.0, SIZE.1));
        let _ = window.set_position(PhysicalPosition::new(origin.0.round(), origin.1.round()));
    }
    Some(stand)
}

// ── What the page asks ──────────────────────────────────────────────

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Ready {
    feet: (f64, f64),
    size: (f64, f64),
    /// The user is in full screen; the page hears of every change after this.
    away: bool,
}

/// The page's first word, before CraftBot has answered it.
#[tauri::command]
pub fn loaded(app: AppHandle) {
    app.state::<Mascot>().lock().loaded = true;
}

#[tauri::command]
pub fn ready(app: AppHandle) -> Ready {
    let state = app.state::<Mascot>();
    let mut m = state.lock();
    m.ready = true;
    Ready {
        feet: FEET,
        size: SIZE,
        away: m.away,
    }
}

/// The parts the page draws. The first ones show the window.
#[tauri::command]
pub fn shapes(app: AppHandle, shapes: Vec<Shape>) {
    let state = app.state::<Mascot>();
    let first = {
        let mut m = state.lock();
        let first = m.shapes.is_empty() && !shapes.is_empty() && !m.away;
        m.shapes = shapes;
        first
    };
    if first {
        if let Some(w) = window(&app) {
            system::appear(&w, true);
        }
    }
}

#[tauri::command]
pub fn options(app: AppHandle, options: Options) -> Value {
    let (state, window) = (app.state::<Mascot>(), window(&app));
    let old = {
        let mut m = state.lock();
        m.size = options.size.clamp(32.0, 320.0);
        m.hide_in_full_screen = options.hide_in_full_screen;
        std::mem::replace(&mut m.shortcut, options.shortcut.clone())
    };
    if let Some(w) = &window {
        let _ = w.set_content_protected(options.private);
    }
    if old != options.shortcut {
        let _ = app.global_shortcut().unregister_all();
    }
    let shortcut = options.shortcut.is_empty()
        || app
            .global_shortcut()
            .is_registered(options.shortcut.as_str())
        || app
            .global_shortcut()
            .register(options.shortcut.as_str())
            .is_ok();
    json!({ "stand": stand(&app), "shortcut": shortcut })
}

pub fn shortcut_plugin() -> TauriPlugin<Wry> {
    tauri_plugin_global_shortcut::Builder::new()
        .with_handler(|app, _, event| {
            if event.state() == ShortcutState::Pressed {
                if let Some(w) = window(app) {
                    tell(&w, json!({ "ask": true }));
                }
            }
        })
        .build()
}

/// The user drags the mascot: the window follows the cursor until `release`.
/// `hold`, a point of the mascot from between its feet, comes under it.
#[tauri::command]
pub fn grab(app: AppHandle, hold: (f64, f64)) {
    let Some((x, y)) = system::cursor(&app) else {
        return;
    };
    let state = app.state::<Mascot>();
    let mut m = state.lock();
    let from = ((x - m.origin.0) / m.scale, (y - m.origin.1) / m.scale);
    m.hand = Some(Hand::new(from, (FEET.0 + hold.0, FEET.1 + hold.1), (x, y)));
}

/// The user lets it go; the page hears `landed`. False: it was not dragged.
#[tauri::command]
pub fn release(app: AppHandle) -> bool {
    let state = app.state::<Mascot>();
    let mut m = state.lock();
    m.hand.as_mut().map(|hand| hand.let_go = true).is_some()
}

/// Where it was let go is its place now, whole on the nearest screen. Done by
/// the thread that moved it there: its last move is not still to come.
fn put_down(app: &AppHandle, window: &WebviewWindow) {
    let monitors = window.available_monitors().unwrap_or_default();
    {
        let state = app.state::<Mascot>();
        let mut m = state.lock();
        m.hand = None;
        let (x, y) = (m.origin.0 + FEET.0 * m.scale, m.origin.1 + FEET.1 * m.scale);
        // The screen its middle is on, else the nearest one.
        let middle = y - m.size * m.scale / 2.0;
        if let Some(monitor) = monitors.iter().min_by(|a, b| {
            let d = |s: &Monitor| area(s).distance(x, middle);
            d(a).total_cmp(&d(b))
        }) {
            let scale = monitor.scale_factor();
            m.place = Place::at(
                monitor.name().cloned(),
                area(monitor),
                m.size * scale,
                scale,
                x,
                y,
            );
            if let Err(e) = m.place.save(&place_file(&m.host)) {
                logger::log(&format!("mascot: could not keep its place: {e}"));
            }
        }
    }
    tell(window, json!({ "landed": stand(app) }));
}

/// Take the keyboard for a text box the user clicked in or asked for, or give
/// it back to the window the user worked in.
#[tauri::command]
pub fn keyboard(app: AppHandle, on: bool) {
    let Some(w) = window(&app) else { return };
    // Asked before the lock is taken: it may wait for the main thread.
    let here = system::has_keyboard(&w);
    let back = {
        let state = app.state::<Mascot>();
        let mut m = state.lock();
        // Taken before, but the user works in another window now: again.
        if m.keyboard == on && (here || !on) {
            return;
        }
        m.keyboard = on;
        if on {
            if let Some(focus) = system::focus() {
                m.worked_in = Some(focus);
            }
        }
        m.worked_in
    };
    system::keyboard(&w, on);
    if !on && system::focus().is_none() {
        if let Some(focus) = back {
            system::give_back(focus);
        }
    }
}

/// How long the user has not touched keyboard and mouse; null: not known.
#[tauri::command]
pub fn idle() -> Option<u64> {
    system::idle_ms()
}

/// A part of the screen the user marks, as a base64 PNG.
#[tauri::command]
pub async fn snip(app: AppHandle) -> Option<String> {
    app.state::<Mascot>().lock().snipping = true;
    let png = tauri::async_runtime::spawn_blocking(screen::take).await;
    app.state::<Mascot>().lock().snipping = false;
    png.ok()
        .flatten()
        .map(|png| base64::engine::general_purpose::STANDARD.encode(png))
}

/// The user turned the mascot off.
#[tauri::command]
pub fn leave(app: AppHandle) {
    app.exit(0);
}

// ── The cursor, the screens and full screen ─────────────────────────

/// While it is dragged, the window is moved this often.
const MOVE_EVERY: Duration = Duration::from_millis(8);
/// And the page hears how fast it moves this often.
const TELL_SPEED_EVERY: Duration = Duration::from_millis(16);
/// The page hears of the cursor at most this often.
const TELL_EVERY: Duration = Duration::from_millis(33);
/// How often the screens and the window in front are looked at.
const LOOK_EVERY: Duration = Duration::from_millis(700);
/// A page that did not come (CraftBot still starting) is asked for again.
const ASK_AGAIN: Duration = Duration::from_secs(8);

/// Not one that runs: it comes once CraftBot answers it, and would only start
/// over.
fn asks_again(loaded: bool, waited: Duration) -> bool {
    !loaded && waited > ASK_AGAIN
}

pub fn watch(app: AppHandle) {
    std::thread::spawn(move || {
        let (mut takes_clicks, mut near) = (false, false);
        let mut last = (f64::NAN, f64::NAN);
        let (mut told, mut looked) = (Instant::now(), Instant::now());
        let mut screens = String::new();
        let (mut moved, mut told_speed) = (Instant::now(), Instant::now());
        loop {
            let Some(window) = window(&app) else { return };
            let state = app.state::<Mascot>();
            if looked.elapsed() > LOOK_EVERY {
                looked = Instant::now();
                look(&app, &window, &mut screens);
            }
            let cursor = system::cursor(&app);
            let mut m = state.lock();
            // The message box stays open while the user works in other windows:
            // the last one of them gets the keyboard back.
            if m.keyboard && !m.snipping {
                m.worked_in = system::focus().or(m.worked_in);
            }
            let (Some((x, y)), true, false) = (cursor, m.ready, m.away) else {
                drop(m);
                std::thread::sleep(Duration::from_millis(250));
                continue;
            };
            let dt = moved.elapsed();
            moved = Instant::now();
            if let Some(hand) = &mut m.hand {
                if hand.let_go {
                    drop(m);
                    put_down(&app, &window);
                    continue;
                }
                let ((dx, dy), speed) = (hand.moved((x, y), dt), hand.speed);
                let (scale, before) = (m.scale, m.origin);
                m.origin = (x - dx * scale, y - dy * scale);
                let origin = m.origin;
                // Released first: these wait for the main thread, where a
                // command of the page may be waiting for the lock.
                drop(m);
                if origin != before {
                    let _ = window
                        .set_position(PhysicalPosition::new(origin.0.round(), origin.1.round()));
                    if let Ok(scale) = window.scale_factor() {
                        state.lock().scale = scale;
                    }
                }
                if told_speed.elapsed() >= TELL_SPEED_EVERY {
                    told_speed = Instant::now();
                    let (vx, vy) = ((speed.0 / scale).round(), (speed.1 / scale).round());
                    tell(&window, json!({ "moved": { "x": vx, "y": vy } }));
                }
                std::thread::sleep(MOVE_EVERY);
                continue;
            }
            let at = ((x - m.origin.0) / m.scale, (y - m.origin.1) / m.scale);
            let inside = m.shapes.iter().any(|s| s.contains(at.0, at.1));
            let close = (0.0..SIZE.0).contains(&at.0) && (0.0..SIZE.1).contains(&at.1);
            drop(m);
            if inside != takes_clicks {
                takes_clicks = inside;
                system::click_through(&window, !inside);
            }
            if close && at != last && told.elapsed() >= TELL_EVERY {
                (last, told, near) = (at, Instant::now(), true);
                tell(
                    &window,
                    json!({ "cursor": { "x": at.0, "y": at.1, "inside": inside } }),
                );
            } else if near && !close {
                near = false;
                tell(&window, json!({ "cursor": null }));
            }
            std::thread::sleep(Duration::from_millis(if close { 16 } else { 60 }));
        }
    });
}

fn look(app: &AppHandle, window: &WebviewWindow, screens: &mut String) {
    let state = app.state::<Mascot>();
    let (feet, hide, away, loaded, ready, waited, dragged) = {
        let m = state.lock();
        (
            (
                m.origin.0 + FEET.0 * m.scale,
                m.origin.1 + (FEET.1 - 8.0) * m.scale,
            ),
            m.hide_in_full_screen,
            m.away,
            m.loaded,
            m.ready,
            m.asked.elapsed(),
            m.hand.is_some(),
        )
    };
    if !ready {
        if asks_again(loaded, waited) {
            let host = state.host();
            show(app, host);
        }
        return;
    }
    let now = hide && system::full_screen(feet.0, feet.1);
    if now != away {
        let drawn = {
            let mut m = state.lock();
            m.away = now;
            !m.shapes.is_empty()
        };
        system::appear(window, !now && drawn);
        tell(window, json!({ "away": now }));
    }
    // Another resolution, a moved taskbar, a screen that came or went.
    let Ok(monitors) = window.available_monitors() else {
        return;
    };
    let seen: String = monitors
        .iter()
        .map(|s| format!("{:?}{:?}{}", s.name(), s.work_area(), s.scale_factor()))
        .collect();
    if !screens.is_empty() && *screens != seen && !dragged {
        if let Some(stand) = stand(app) {
            tell(window, json!({ "stand": stand }));
        }
    }
    *screens = seen;
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn every_command_has_its_permission() {
        let build = include_str!("../build.rs");
        for command in COMMANDS {
            assert!(build.contains(&format!("\"{command}\"")));
        }
    }

    #[test]
    fn only_a_page_that_did_not_come_is_asked_for_again() {
        let (soon, late) = (Duration::from_secs(3), Duration::from_secs(30));
        assert!(asks_again(false, late) && !asks_again(false, soon));
        assert!(!asks_again(true, late));
    }

    #[test]
    fn a_shape_ends_at_its_edge() {
        let s = Shape {
            x: 10.0,
            y: 10.0,
            width: 5.0,
            height: 5.0,
        };
        assert!(s.contains(10.0, 14.9) && !s.contains(15.0, 12.0) && !s.contains(12.0, 9.9));
    }
}
