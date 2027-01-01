//! What the operating system knows and the webview does not: where the
//! cursor is, which window the user works in, whether that one fills the
//! screen, and how long the user has not touched keyboard and mouse.
//!
//! Nothing here reads keys, window contents or titles.

#[cfg(windows)]
mod imp {
    use windows_sys::Win32::Foundation::{HWND, POINT, RECT};
    use windows_sys::Win32::Graphics::Gdi::{
        GetMonitorInfoW, MonitorFromPoint, MONITORINFO, MONITOR_DEFAULTTONEAREST,
    };
    use windows_sys::Win32::System::SystemInformation::GetTickCount;
    use windows_sys::Win32::UI::Input::KeyboardAndMouse::{GetLastInputInfo, LASTINPUTINFO};
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        GetClassNameW, GetCursorPos, GetForegroundWindow, GetWindowLongW, GetWindowRect,
        GetWindowThreadProcessId, IsWindow, IsWindowVisible, IsZoomed, SetForegroundWindow,
        SetLayeredWindowAttributes, SetWindowLongW, SetWindowPos, ShowWindow, GWL_EXSTYLE,
        GWL_STYLE, HWND_TOPMOST, LWA_ALPHA, SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE, SW_HIDE,
        SW_SHOWNOACTIVATE, WS_CAPTION, WS_EX_APPWINDOW, WS_EX_LAYERED, WS_EX_NOACTIVATE,
        WS_EX_TOOLWINDOW, WS_EX_TRANSPARENT,
    };

    // The window's own properties are set here and not through tauri: tao
    // calls ShowWindow(SW_SHOW) after every change of one, and that takes
    // the keyboard from the window the user types in.

    fn handle(window: &tauri::WebviewWindow) -> Option<HWND> {
        window.hwnd().ok().map(|h| h.0 as HWND)
    }

    fn set(window: HWND, style: u32, on: bool) {
        // SAFETY: `window` is our own live window.
        unsafe {
            let now = GetWindowLongW(window, GWL_EXSTYLE) as u32;
            let new = if on { now | style } else { now & !style };
            if new != now {
                SetWindowLongW(window, GWL_EXSTYLE, new as i32);
            }
        }
    }

    /// Not in the taskbar or Alt+Tab, never active, clicks go through.
    pub fn prepare(window: &tauri::WebviewWindow) {
        let Some(window) = handle(window) else { return };
        set(window, WS_EX_APPWINDOW, false);
        set(
            window,
            WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW,
            true,
        );
        // SAFETY: as above; 255 is fully opaque (the page's own alpha counts).
        unsafe { SetLayeredWindowAttributes(window, 0, 255, LWA_ALPHA) };
    }

    /// Whether clicks go through the window to what is under it.
    pub fn click_through(window: &tauri::WebviewWindow, on: bool) {
        if let Some(window) = handle(window) {
            set(window, WS_EX_TRANSPARENT, on);
        }
    }

    pub fn appear(window: &tauri::WebviewWindow, on: bool) {
        let Some(window) = handle(window) else { return };
        // SAFETY: our own live window.
        unsafe {
            ShowWindow(window, if on { SW_SHOWNOACTIVATE } else { SW_HIDE });
        }
        if on {
            stay_on_top(window);
        }
    }

    fn stay_on_top(window: HWND) {
        // SAFETY: our own live window.
        unsafe {
            SetWindowPos(
                window,
                HWND_TOPMOST,
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            );
        }
    }

    /// Whether the window may have the keyboard; `true` takes it.
    pub fn keyboard(window: &tauri::WebviewWindow, on: bool) {
        if let Some(handle) = handle(window) {
            set(handle, WS_EX_NOACTIVATE, !on);
            if on {
                // SAFETY: our own live window, after a click in it.
                unsafe { SetForegroundWindow(handle) };
                let _ = window.set_focus();
            }
        }
    }

    pub type Focus = isize;

    pub fn cursor(_: &tauri::AppHandle) -> Option<(f64, f64)> {
        let mut p = POINT { x: 0, y: 0 };
        // SAFETY: `p` is a valid POINT for the call to fill in.
        (unsafe { GetCursorPos(&mut p) } != 0).then_some((p.x as f64, p.y as f64))
    }

    pub fn has_keyboard(_: &tauri::WebviewWindow) -> bool {
        focus().is_none()
    }

    /// The window the user works in; None while it is one of ours.
    pub fn focus() -> Option<Focus> {
        // SAFETY: plain queries; the handle is only used while it is valid.
        unsafe {
            let window = GetForegroundWindow();
            let mut pid = 0;
            GetWindowThreadProcessId(window, &mut pid);
            (!window.is_null() && pid != std::process::id()).then_some(window as isize)
        }
    }

    /// Give the keyboard back to that window.
    pub fn give_back(focus: Focus) {
        let window = focus as HWND;
        // SAFETY: a stale handle is refused by IsWindow; the rest are queries.
        unsafe {
            if IsWindow(window) != 0 && IsWindowVisible(window) != 0 {
                SetForegroundWindow(window);
            }
        }
    }

    /// Whether the window the user works in fills the screen the point is
    /// on: a film, a game, a presentation. A maximized window does not: it
    /// has a title bar.
    pub fn full_screen(x: f64, y: f64) -> bool {
        let Some(window) = focus() else { return false };
        let window = window as HWND;
        // SAFETY: every pointer is to a local of the type the call expects.
        unsafe {
            let mut name = [0u16; 64];
            let len = GetClassNameW(window, name.as_mut_ptr(), name.len() as i32);
            let class = String::from_utf16_lossy(&name[..len.max(0) as usize]);
            if matches!(
                class.as_str(),
                "Progman" | "WorkerW" | "Shell_TrayWnd" | "XamlExplorerHostIslandWindow"
            ) || class.starts_with("Windows.UI.")
            {
                return false; // The desktop, the taskbar, Alt+Tab, Start.
            }
            let titled = GetWindowLongW(window, GWL_STYLE) as u32 & WS_CAPTION == WS_CAPTION;
            if titled && IsZoomed(window) != 0 {
                return false;
            }
            let monitor = MonitorFromPoint(
                POINT {
                    x: x as i32,
                    y: y as i32,
                },
                MONITOR_DEFAULTTONEAREST,
            );
            let mut info: MONITORINFO = std::mem::zeroed();
            info.cbSize = std::mem::size_of::<MONITORINFO>() as u32;
            let mut rect: RECT = std::mem::zeroed();
            if GetMonitorInfoW(monitor, &mut info) == 0 || GetWindowRect(window, &mut rect) == 0 {
                return false;
            }
            let screen = info.rcMonitor;
            rect.left <= screen.left
                && rect.top <= screen.top
                && rect.right >= screen.right
                && rect.bottom >= screen.bottom
        }
    }

    pub fn idle_ms() -> Option<u64> {
        let mut info = LASTINPUTINFO {
            cbSize: std::mem::size_of::<LASTINPUTINFO>() as u32,
            dwTime: 0,
        };
        // SAFETY: `info` is a valid LASTINPUTINFO with its size set.
        unsafe {
            (GetLastInputInfo(&mut info) != 0)
                .then(|| GetTickCount().wrapping_sub(info.dwTime) as u64)
        }
    }
}

#[cfg(target_os = "macos")]
mod imp {
    pub type Focus = ();

    pub fn prepare(window: &tauri::WebviewWindow) {
        click_through(window, true);
    }

    pub fn click_through(window: &tauri::WebviewWindow, on: bool) {
        let _ = window.set_ignore_cursor_events(on);
    }

    pub fn appear(window: &tauri::WebviewWindow, on: bool) {
        let _ = if on { window.show() } else { window.hide() };
    }

    pub fn keyboard(window: &tauri::WebviewWindow, on: bool) {
        let _ = window.set_focusable(on);
        if on {
            let _ = window.set_focus();
        }
    }

    pub fn cursor(app: &tauri::AppHandle) -> Option<(f64, f64)> {
        app.cursor_position().ok().map(|p| (p.x, p.y))
    }

    pub fn has_keyboard(window: &tauri::WebviewWindow) -> bool {
        window.is_focused().unwrap_or(false)
    }

    pub fn focus() -> Option<Focus> {
        None
    }

    pub fn give_back(_: Focus) {}

    /// macOS gives a full-screen app a Space of its own, and the mascot is
    /// not on it.
    pub fn full_screen(_: f64, _: f64) -> bool {
        false
    }

    pub fn idle_ms() -> Option<u64> {
        #[link(name = "ApplicationServices", kind = "framework")]
        extern "C" {
            fn CGEventSourceSecondsSinceLastEventType(state: i32, event: u32) -> f64;
        }
        const COMBINED_SESSION: i32 = 0;
        const ANY_INPUT: u32 = u32::MAX;
        // SAFETY: a plain query with documented constants.
        let seconds =
            unsafe { CGEventSourceSecondsSinceLastEventType(COMBINED_SESSION, ANY_INPUT) };
        (seconds >= 0.0).then_some((seconds * 1000.0) as u64)
    }
}

#[cfg(all(unix, not(target_os = "macos")))]
mod imp {
    pub type Focus = ();

    pub fn prepare(window: &tauri::WebviewWindow) {
        click_through(window, true);
    }

    pub fn click_through(window: &tauri::WebviewWindow, on: bool) {
        let _ = window.set_ignore_cursor_events(on);
    }

    pub fn appear(window: &tauri::WebviewWindow, on: bool) {
        let _ = if on { window.show() } else { window.hide() };
    }

    pub fn keyboard(window: &tauri::WebviewWindow, on: bool) {
        let _ = window.set_focusable(on);
        if on {
            let _ = window.set_focus();
        }
    }

    pub fn cursor(app: &tauri::AppHandle) -> Option<(f64, f64)> {
        app.cursor_position().ok().map(|p| (p.x, p.y))
    }

    pub fn has_keyboard(window: &tauri::WebviewWindow) -> bool {
        window.is_focused().unwrap_or(false)
    }

    pub fn focus() -> Option<Focus> {
        None
    }

    pub fn give_back(_: Focus) {}

    pub fn full_screen(_: f64, _: f64) -> bool {
        false
    }

    /// Not known: the mascot then speaks without waiting for a pause.
    pub fn idle_ms() -> Option<u64> {
        None
    }
}

pub use imp::*;
