//! "Show it a part of the screen": the system's own tool marks the part and
//! this program hands the picture to the page. Nothing is taken without
//! that: there is no other way in here to see the screen.

/// A PNG, or None when the user marked nothing or there is no such tool.
pub fn take() -> Option<Vec<u8>> {
    imp::take()
}

#[cfg(windows)]
mod imp {
    use std::time::{Duration, Instant};
    use windows_sys::Win32::System::DataExchange::GetClipboardSequenceNumber;

    const LIMIT: Duration = Duration::from_secs(90);

    /// The Snipping Tool puts the marked part on the clipboard, as with
    /// Win+Shift+S.
    pub fn take() -> Option<Vec<u8>> {
        // SAFETY: a plain query.
        let before = unsafe { GetClipboardSequenceNumber() };
        std::process::Command::new("explorer.exe")
            .arg("ms-screenclip:")
            .spawn()
            .ok()?;
        let started = Instant::now();
        while started.elapsed() < LIMIT {
            std::thread::sleep(Duration::from_millis(200));
            // SAFETY: a plain query.
            if unsafe { GetClipboardSequenceNumber() } == before {
                continue;
            }
            // The tool writes several formats; the last one may be a moment away.
            std::thread::sleep(Duration::from_millis(150));
            let image = arboard::Clipboard::new().ok()?.get_image().ok()?;
            return png(&image.bytes, image.width as u32, image.height as u32);
        }
        None
    }

    fn png(rgba: &[u8], width: u32, height: u32) -> Option<Vec<u8>> {
        let mut out = Vec::new();
        let mut encoder = png::Encoder::new(&mut out, width, height);
        encoder.set_color(png::ColorType::Rgba);
        encoder.set_depth(png::BitDepth::Eight);
        encoder.write_header().ok()?.write_image_data(rgba).ok()?;
        Some(out)
    }

    #[cfg(test)]
    mod tests {
        #[test]
        fn a_picture_becomes_a_png() {
            let png = super::png(&[255u8; 2 * 2 * 4], 2, 2).unwrap();
            assert_eq!(&png[..8], b"\x89PNG\r\n\x1a\n");
        }
    }
}

#[cfg(unix)]
mod imp {
    use std::process::Command;

    pub fn take() -> Option<Vec<u8>> {
        let file = std::env::temp_dir().join(format!("craftbot-part-{}.png", std::process::id()));
        let _ = std::fs::remove_file(&file);
        let tools: &[(&str, &[&str])] = if cfg!(target_os = "macos") {
            &[("screencapture", &["-i", "-x"])]
        } else {
            &[
                ("gnome-screenshot", &["-a", "-f"]),
                ("spectacle", &["-r", "-b", "-n", "-o"]),
                ("scrot", &["-s"]),
            ]
        };
        for (tool, args) in tools {
            if Command::new(tool).args(*args).arg(&file).status().is_ok() {
                break;
            }
        }
        let picture = std::fs::read(&file).ok();
        let _ = std::fs::remove_file(&file);
        picture.filter(|p| !p.is_empty())
    }
}
