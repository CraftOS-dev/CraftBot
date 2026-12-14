//! Camera, microphone and screen requests from the page, in practice from
//! Agent Apps (Audio Notes and the like).
//!
//! WebView2 (Windows) and WKWebView (macOS) ask the user themselves, as a
//! browser would. WebKitGTK (Linux) leaves the decision to the app and
//! refuses silently without one, so on Linux the app asks.

use tauri::webview::{PermissionKind, PermissionResponse};
use tauri::{Runtime, Webview};

pub fn decide<R: Runtime>(webview: Webview<R>, kind: PermissionKind) -> PermissionResponse {
    let what = match kind {
        PermissionKind::Microphone => "your microphone",
        PermissionKind::Camera => "your camera",
        PermissionKind::DisplayCapture => "your screen",
        _ => return PermissionResponse::Default,
    };
    ask(&webview, what)
}

#[cfg(not(target_os = "linux"))]
fn ask<R: Runtime>(_webview: &Webview<R>, _what: &str) -> PermissionResponse {
    PermissionResponse::Default
}

/// A modal question on the window. The request arrives on the GTK thread,
/// which a modal dialog's own loop keeps running while it waits.
#[cfg(target_os = "linux")]
fn ask<R: Runtime>(webview: &Webview<R>, what: &str) -> PermissionResponse {
    use gtk::prelude::*;
    let parent = webview.window().gtk_window().ok();
    let dialog = gtk::MessageDialog::new(
        parent.as_ref(),
        gtk::DialogFlags::MODAL | gtk::DialogFlags::DESTROY_WITH_PARENT,
        gtk::MessageType::Question,
        gtk::ButtonsType::None,
        &format!("Allow access to {what}?"),
    );
    dialog.set_secondary_text(Some(&format!("An Agent App is asking to use {what}.")));
    dialog.add_button("Don't Allow", gtk::ResponseType::Reject);
    dialog.add_button("Allow", gtk::ResponseType::Accept);
    dialog.set_default_response(gtk::ResponseType::Reject);
    let answer = dialog.run();
    dialog.close();
    launcher_core::logger::log(&format!("access to {what}: {answer:?}"));
    if answer == gtk::ResponseType::Accept {
        PermissionResponse::Allow
    } else {
        PermissionResponse::Deny
    }
}

/// WebKitGTK ships with getUserMedia and WebRTC turned off.
#[cfg(target_os = "linux")]
pub fn enable_media<R: Runtime>(window: &tauri::WebviewWindow<R>) {
    let _ = window.with_webview(|webview| {
        use webkit2gtk::{SettingsExt, WebViewExt};
        if let Some(settings) = webview.inner().settings() {
            settings.set_enable_media_stream(true);
            settings.set_enable_mediasource(true);
            settings.set_enable_webrtc(true);
        }
    });
}

/// Debug builds only: with CRAFTBOT_DESKTOP_SNAPSHOT_DIR set, save what the
/// webview shows every few seconds (snap-NNN.ppm). WebKit renders these
/// itself, so they work on a locked or powered-off screen, where a
/// screenshot cannot.
#[cfg(all(debug_assertions, target_os = "linux"))]
pub fn snapshots<R: Runtime>(window: tauri::WebviewWindow<R>) {
    let Some(dir) = std::env::var_os("CRAFTBOT_DESKTOP_SNAPSHOT_DIR").map(std::path::PathBuf::from)
    else {
        return;
    };
    let _ = std::fs::create_dir_all(&dir);
    std::thread::spawn(move || {
        let mut n = 0u32;
        loop {
            n += 1;
            std::thread::sleep(std::time::Duration::from_secs(3));
            let path = dir.join(format!("snap-{n:03}.ppm"));
            let _ = window.with_webview(move |webview| {
                use webkit2gtk::{SnapshotOptions, SnapshotRegion, WebViewExt};
                webview.inner().snapshot(
                    SnapshotRegion::Visible,
                    SnapshotOptions::NONE,
                    None::<&webkit2gtk::gio::Cancellable>,
                    move |result| {
                        if let Ok(surface) = result {
                            let _ = write_ppm(&surface, &path);
                        }
                    },
                );
            });
        }
    });
}

#[cfg(all(debug_assertions, target_os = "linux"))]
fn write_ppm(surface: &gtk::cairo::Surface, path: &std::path::Path) -> Result<(), String> {
    use gtk::cairo::{Context, Format, ImageSurface};
    let (x0, y0, x1, y1) = Context::new(surface)
        .and_then(|cr| cr.clip_extents())
        .map_err(|e| e.to_string())?;
    let (w, h) = ((x1 - x0) as i32, (y1 - y0) as i32);
    let mut image = ImageSurface::create(Format::ARgb32, w, h).map_err(|e| e.to_string())?;
    {
        let cr = Context::new(&image).map_err(|e| e.to_string())?;
        cr.set_source_surface(surface, 0.0, 0.0)
            .map_err(|e| e.to_string())?;
        cr.paint().map_err(|e| e.to_string())?;
    }
    let stride = image.stride() as usize;
    let data = image.data().map_err(|e| e.to_string())?;
    let mut out = format!("P6\n{w} {h}\n255\n").into_bytes();
    for row in 0..h as usize {
        for col in 0..w as usize {
            let px = &data[row * stride + col * 4..row * stride + col * 4 + 4];
            out.extend_from_slice(&[px[2], px[1], px[0]]); // BGRA -> RGB
        }
    }
    std::fs::write(path, out).map_err(|e| e.to_string())
}
